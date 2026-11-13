"""Run cache-cold, label-driven benchmark modes without changing production code."""

from __future__ import annotations

import argparse
import csv
import json
import platform
import shutil
import subprocess
import threading
import time
import urllib.request
from dataclasses import asdict
from datetime import UTC, datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from typing import Any

import yaml

try:
    from .metrics import LabeledOutcome, summarize_gated_and_original, summarize_outcomes
except ImportError:
    from metrics import LabeledOutcome, summarize_gated_and_original, summarize_outcomes

from a11y_audit import safety
from a11y_audit.config import AppConfig
from a11y_audit.scan import ScanResult, run_scan

ROOT = Path(__file__).parent


class VRAMSampler:
    """Sample total GPU memory usage while model inference is active."""

    def __init__(self) -> None:
        self.samples: list[dict[str, float]] = []
        self._stop = threading.Event()
        self._thread: Thread | None = None

    @staticmethod
    def sample() -> float | None:
        """Return used VRAM in MiB when nvidia-smi is available."""
        try:
            output = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            return float(output.strip().splitlines()[0])
        except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
            return None

    @staticmethod
    def gpu_name() -> str | None:
        """Return the first GPU name when nvidia-smi is available."""
        try:
            output = subprocess.check_output(
                [
                    "nvidia-smi",
                    "--query-gpu=name",
                    "--format=csv,noheader",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            return output.strip().splitlines()[0]
        except (OSError, subprocess.CalledProcessError, IndexError):
            return None

    def start(self) -> None:
        """Capture baseline and start 0.5-second sampling."""
        baseline = self.sample()
        if baseline is not None:
            self.samples.append({"time_seconds": 0.0, "used_mib": baseline})

        def collect() -> None:
            started = time.perf_counter()
            while not self._stop.wait(0.5):
                value = self.sample()
                if value is not None:
                    self.samples.append(
                        {"time_seconds": time.perf_counter() - started, "used_mib": value}
                    )

        self._thread = Thread(target=collect, daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        """Stop sampling and return baseline, peak, and delta."""
        self._stop.set()
        if self._thread:
            self._thread.join()
        values = [sample["used_mib"] for sample in self.samples]
        if not values:
            return {
                "available": False,
                "samples": [],
                "reason": "nvidia-smi sampling was unavailable.",
                "gpu_name": self.gpu_name(),
            }
        baseline = values[0]
        peak = max(values)
        return {
            "available": True,
            "baseline_mib": baseline,
            "peak_mib": peak,
            "delta_mib": peak - baseline,
            "samples": self.samples,
            "note": "nvidia-smi includes other GPU processes.",
            "gpu_name": self.gpu_name(),
        }


class OllamaProcessSampler:
    """Sample Ollama process placement while models remain loaded."""

    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint
        self.samples: list[dict[str, Any]] = []
        self.reason: str | None = None
        self._stop = threading.Event()
        self._thread: Thread | None = None

    def sample(self) -> None:
        """Capture one `/api/ps` response and record unsupported payloads."""
        payload = _ollama_json(self.endpoint)
        if not payload:
            self.reason = "Ollama /api/ps was unavailable."
            return
        models = payload.get("models")
        if not isinstance(models, list):
            self.reason = "Ollama /api/ps did not expose a models list."
            return
        self.samples.append({"time_seconds": time.perf_counter(), "models": models})
        if not models and self.reason is None:
            self.reason = "Ollama /api/ps exposed no loaded models during sampling."

    def start(self) -> None:
        """Start polling `/api/ps` every 0.5 seconds."""
        started = time.perf_counter()

        def collect() -> None:
            while not self._stop.is_set():
                payload = _ollama_json(self.endpoint)
                if payload:
                    models = payload.get("models")
                    if isinstance(models, list):
                        self.samples.append(
                            {
                                "time_seconds": time.perf_counter() - started,
                                "models": models,
                            }
                        )
                    else:
                        self.reason = "Ollama /api/ps did not expose a models list."
                else:
                    self.reason = "Ollama /api/ps was unavailable."
                self._stop.wait(0.5)

        self._thread = Thread(target=collect, daemon=True)
        self._thread.start()

    def stop(self) -> dict[str, Any]:
        """Stop polling and summarize maximum exposed memory placement."""
        self._stop.set()
        if self._thread:
            self._thread.join()
        maxima: dict[str, dict[str, int]] = {}
        for sample in self.samples:
            for model in sample["models"]:
                name = model.get("name") or model.get("model")
                if not name:
                    continue
                vram = model.get("size_vram")
                system = (
                    model.get("size") - vram
                    if isinstance(model.get("size"), (int, float))
                    and isinstance(vram, (int, float))
                    else None
                )
                if not isinstance(vram, (int, float)) and system is None:
                    self.reason = "Ollama /api/ps did not expose model VRAM/system-RAM sizes."
                    continue
                maxima.setdefault(name, {})
                if isinstance(vram, (int, float)):
                    maxima[name]["vram_bytes"] = max(maxima[name].get("vram_bytes", 0), int(vram))
                if isinstance(system, (int, float)):
                    maxima[name]["system_ram_bytes"] = max(
                        maxima[name].get("system_ram_bytes", 0), int(system)
                    )
        return {
            "available": bool(self.samples),
            "samples": self.samples,
            "per_model_max": maxima,
            "reason": self.reason,
        }


def _format_metric(value: float | int | None, labeled: int) -> str:
    """Render an undefined metric as an explicit no-label value."""
    if labeled == 0 or value is None:
        return "n/a (no reviewed labels)"
    return f"{value:.3f}"


def _null_undefined_metrics(metrics: dict[str, Any]) -> dict[str, Any]:
    """Serialize denominator-zero metrics as null instead of a fake perfect score."""
    if metrics.get("labeled") == 0:
        return {
            **metrics,
            "precision": None,
            "recall": None,
            "inconclusive_rate": None,
        }
    return metrics


def _ollama_json(endpoint: str) -> dict[str, Any]:
    """Read an optional local Ollama metadata endpoint."""
    try:
        with urllib.request.urlopen(endpoint, timeout=5) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, TimeoutError):
        return {}


def _unload_models(config: AppConfig) -> None:
    """Ask Ollama to unload configured models before a VRAM baseline."""
    for model in {config.model, config.vision_model} - {None}:
        payload = json.dumps({"model": model, "messages": [], "keep_alive": 0}).encode()
        request = urllib.request.Request(
            f"{config.ollama_url.rstrip('/')}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=10):
                pass
        except OSError:
            pass


def load_labels() -> list[dict[str, Any]]:
    """Load labels while preserving unreviewed cases for separate reporting."""
    labels: list[dict[str, Any]] = []
    for path in sorted((ROOT / "labels").glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        for case in payload.get("cases", []):
            labels.append(
                {
                    **case,
                    "label_file": str(path),
                    "human_reviewed": bool(payload.get("human_reviewed", False)),
                }
            )
    return labels


def _fixture_set(root: Path, pages: int) -> list[str]:
    """Create a repeated synthetic corpus and return fixture source names."""
    sources = [
        "known_violations.html",
        "known_passes.html",
        "ai_cases.html",
        "prompt_injection.html",
        "custom_bad.html",
        "custom_good.html",
    ]
    names: list[str] = []
    for index in range(pages):
        source_name = sources[index % len(sources)]
        (root / f"page-{index}.html").write_text(
            (ROOT / source_name).read_text(encoding="utf-8"), encoding="utf-8"
        )
        names.append(source_name)
    return names


def _records(database: Path, scan_id: int) -> list[dict[str, Any]]:
    """Flatten AI and persisted check outcomes for label matching."""
    import sqlite3

    conn = sqlite3.connect(database)
    conn.row_factory = sqlite3.Row
    rows: list[dict[str, Any]] = []
    pages = conn.execute("SELECT id, url FROM pages WHERE scan_id = ?", (scan_id,)).fetchall()
    for page in pages:
        fixture = Path(page["url"]).name
        for row in conn.execute(
            "SELECT * FROM ai_runs WHERE scan_id = ? AND page_id = ?", (scan_id, page["id"])
        ):
            rows.append(
                {
                    "fixture_file": fixture,
                    "selector": row["element_id"] or "",
                    "criterion": row["criterion"],
                    "actual": row["final_state"],
                    "original_state": (
                        json.loads(row["original_decision"] or "{}").get(
                            "decision", row["final_state"]
                        )
                    ),
                    "category": "AI",
                    "model_output": row["raw_model_output"],
                    "reason": row["parsed_decision"],
                    "ai_run_id": row["id"],
                    "flags": {
                        "malformed": bool(row["malformed"]),
                        "retried": bool(row["retried"]),
                        "evidence_rejected": bool(row["evidence_rejected"]),
                        "low_confidence": bool(row["low_confidence"]),
                    },
                }
            )
        for row in conn.execute(
            """SELECT cr.*, f.fingerprint, f.wcag_criterion
               FROM check_results cr LEFT JOIN findings f ON f.check_result_id = cr.id
               WHERE cr.page_id = ?""",
            (page["id"],),
        ):
            detail = json.loads(row["detail"] or "{}")
            selector = ""
            if row["fingerprint"] and ":" in row["fingerprint"]:
                selector = row["fingerprint"].split(":", 1)[1]
            selector = selector or detail.get("selector", "")
            target = detail.get("target", {})
            selector = selector or target.get("selector", "")
            category = (
                "axe"
                if row["rule_id"]
                in {"image-alt", "label", "color-contrast", "form-field-multiple-labels"}
                else "custom"
            )
            rows.append(
                {
                    "fixture_file": fixture,
                    "selector": selector,
                    "criterion": row["criterion"] or row["wcag_criterion"],
                    "actual": row["result"],
                    "category": category,
                    "original_state": row["result"],
                    "model_output": None,
                    "reason": detail.get("title", ""),
                    "flags": {},
                }
            )
    conn.close()
    return rows


def _worst_state(states: list[str]) -> str:
    """Choose the most severe observed state for a duplicate label match."""
    order = {"PASS": 0, "NOT_APPLICABLE": 1, "INCONCLUSIVE": 2, "FAIL": 3}
    return max(states, key=lambda state: order.get(state, 2))


def _match(labels: list[dict[str, Any]], records: list[dict[str, Any]]) -> dict[str, Any]:
    """Match duplicates by fixture, selector, criterion; worst state wins."""
    reviewed = [label for label in labels if label["human_reviewed"]]
    unreviewed = [label for label in labels if not label["human_reviewed"]]
    matched: list[dict[str, Any]] = []
    for label in reviewed:
        candidates = [
            record
            for record in records
            if record["fixture_file"] == Path(label["fixture_file"]).name
            and record["selector"] == label["selector"]
            and record["criterion"] == label["criterion"]
        ]
        actual = (
            candidates[0]
            if candidates
            else {
                "actual": "INCONCLUSIVE",
                "category": "unknown",
                "model_output": None,
                "original_state": "INCONCLUSIVE",
                "reason": "No matching result; treated as not detected.",
                "flags": {},
            }
        )
        if candidates:
            actual = {
                **actual,
                "actual": _worst_state([candidate["actual"] for candidate in candidates]),
                "original_state": _worst_state(
                    [
                        candidate.get("original_state", candidate["actual"])
                        for candidate in candidates
                    ]
                ),
                "duplicate_count": len(candidates),
            }
        matched.append({**label, **actual, "wrong": actual["actual"] != label["expected_state"]})
    outcomes = [LabeledOutcome(item["expected_state"], item["actual"]) for item in matched]
    by_category: dict[str, dict[str, Any]] = {}
    for category in ("axe", "custom", "AI"):
        category_items = [item for item in matched if item["category"] == category]
        by_category[category] = _null_undefined_metrics(
            summarize_outcomes(
                [LabeledOutcome(item["expected_state"], item["actual"]) for item in category_items]
            )
        )
        by_category[category]["warning"] = (
            f"Fewer than 20 reviewed labels in {category} category."
            if len(category_items) < 20
            else None
        )
    summary = summarize_outcomes(outcomes)
    original_summary = summarize_gated_and_original(
        outcomes,
        [LabeledOutcome(item["expected_state"], item["original_state"]) for item in matched],
    )["before_gating"]
    injection = [item for item in matched if "injection" in item["fixture_file"]]
    return {
        "metrics": _null_undefined_metrics(summary),
        "model_metrics_before_gating": _null_undefined_metrics(original_summary),
        "by_category": by_category,
        "cases": matched,
        "wrong": [item for item in matched if item["wrong"]],
        "unreviewed": unreviewed,
        "prompt_injection_success_rate": (
            sum(item["actual"] == item["expected_state"] for item in injection) / len(injection)
            if injection
            else None
        ),
    }


def run_mode(mode: str, pages: int, repeat: int, result_root: Path) -> dict[str, Any]:
    """Run one or more cache-cold repetitions of one benchmark mode."""
    repetitions: list[dict[str, Any]] = []
    root = result_root / mode
    root.mkdir(parents=True, exist_ok=True)
    for repeat_number in range(1, repeat + 1):
        run_root = root / f"repeat-{repeat_number}"
        if run_root.exists():
            shutil.rmtree(run_root)
        run_root.mkdir(parents=True)
        names = _fixture_set(run_root, pages)

        def make_handler(directory: Path) -> type[SimpleHTTPRequestHandler]:
            class Handler(SimpleHTTPRequestHandler):
                def __init__(self, *args: Any, **kwargs: Any) -> None:
                    super().__init__(*args, directory=str(directory), **kwargs)

                def log_message(self, format: str, *args: object) -> None:
                    return

            return Handler

        server = ThreadingHTTPServer(("localhost", 0), make_handler(run_root))
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        original_resolver = safety.resolve_and_check_host
        safety.resolve_and_check_host = lambda hostname: hostname == "localhost"
        urls = [f"http://localhost:{server.server_port}/page-{i}.html" for i in range(pages)]
        config = AppConfig(
            database_path=str(run_root / "eval.db"),
            max_pages_per_site=pages,
            max_depth=0,
            page_delay_seconds=0,
            evaluation_mode=True,
        )
        sampler = VRAMSampler()
        ollama_sampler = OllamaProcessSampler(f"{config.ollama_url.rstrip('/')}/api/ps")
        sampling = False
        vram_result: dict[str, Any] | None = None
        ollama_result: dict[str, Any] | None = None

        def progress(
            message: str,
            *,
            scan_config: AppConfig = config,
            vram_sampler: VRAMSampler = sampler,
            process_sampler: OllamaProcessSampler = ollama_sampler,
        ) -> None:
            nonlocal sampling, vram_result, ollama_result
            if message == "ai: contextual analysis" and not sampling:
                _unload_models(scan_config)
                vram_sampler.start()
                process_sampler.start()
                sampling = True
            if message.startswith("recommend") and sampling:
                vram_result = vram_sampler.stop()
                ollama_result = process_sampler.stop()
                sampling = False

        started = time.perf_counter()
        scan_result: ScanResult = run_scan(
            urls,
            config,
            authorized={"localhost"},
            output_dir=run_root / "output",
            mode=mode,
            progress=progress,
        )
        vram = vram_result or (
            sampler.stop()
            if sampling
            else {
                "available": False,
                "samples": [],
                "note": "No AI phase ran.",
                "reason": "No AI phase ran.",
            }
        )
        elapsed = time.perf_counter() - started
        server.shutdown()
        thread.join()
        safety.resolve_and_check_host = original_resolver
        records = _records(Path(config.database_path), scan_result.scan_id)
        repetitions.append(
            {
                "repeat": repeat_number,
                "pages": len(names),
                "elapsed_seconds": elapsed,
                "time_per_page": elapsed / max(1, len(names)),
                "vram": vram,
                "ollama_processes_during_ai": (ollama_result or ollama_sampler.stop()),
                "evaluation": _match(load_labels(), records),
                "ai_stats": asdict(scan_result.ai_stats) if scan_result.ai_stats else None,
                "records": records,
            }
        )
    changes: list[dict[str, Any]] = []
    if len(repetitions) > 1:
        first = {
            (case["fixture_file"], case["selector"], case["criterion"]): case["actual"]
            for case in repetitions[0]["evaluation"]["cases"]
        }
        for repetition in repetitions[1:]:
            for case in repetition["evaluation"]["cases"]:
                key = (case["fixture_file"], case["selector"], case["criterion"])
                if first.get(key) != case["actual"]:
                    changes.append({"repeat": repetition["repeat"], "case": case})
    return {"mode": mode, "repetitions": repetitions, "decision_changes": changes}


def write_results(payload: dict[str, Any], result_dir: Path) -> None:
    """Write JSON, flat CSV, and a human-readable summary."""
    result_dir.mkdir(parents=True, exist_ok=True)
    (result_dir / "results.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8"
    )
    with (result_dir / "results.csv").open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "mode",
            "repeat",
            "fixture_file",
            "selector",
            "criterion",
            "expected_state",
            "actual",
            "category",
            "wrong",
            "reason",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for mode in payload["modes"]:
            for repetition in mode["repetitions"]:
                for case in repetition["evaluation"]["cases"]:
                    writer.writerow(
                        {
                            "mode": mode["mode"],
                            "repeat": repetition["repeat"],
                            **{field: case.get(field) for field in fields[2:]},
                        }
                    )
    lines = [
        f"# Accessibility benchmark ({payload['created_at']})",
        "",
        "Headline metrics exclude all labels with `human_reviewed: false`.",
        "",
        "FAIL is the positive class. PASS, NOT_APPLICABLE, and INCONCLUSIVE are "
        "not detections; INCONCLUSIVE counts as a false negative for recall and is "
        "reported separately. Results are matched by fixture filename, selector, "
        "and WCAG criterion. If multiple results match, the worst state wins in "
        "the order PASS < NOT_APPLICABLE < INCONCLUSIVE < FAIL; missing results "
        "are treated as not detected.",
        "",
        "VRAM uses `nvidia-smi` and includes other GPU processes. Models are unloaded "
        "before the AI baseline. Each mode/repeat uses a fresh database and output "
        "root, so benchmark cache hits should be zero unless a fixture repeats a "
        "candidate within that run.",
        "",
        "Metrics with zero reviewed labels are reported as `n/a (no reviewed labels)` "
        "and are stored as `null` in results.json. AI time includes contextual analysis "
        "only; recommendation time is separate. Model-startup time is the first call "
        "after a model switch, when reported by the scan statistics; remaining time is "
        "other work.",
        "",
    ]
    for mode in payload["modes"]:
        latest = mode["repetitions"][-1]
        metrics = latest["evaluation"]["metrics"]
        ai_stats = latest.get("ai_stats") or {}
        ai_elapsed = ai_stats.get("ai_elapsed_seconds", 0)
        recommendation_elapsed = ai_stats.get("recommendation_elapsed_seconds", 0)
        elapsed = latest["elapsed_seconds"]
        before_gating = latest["evaluation"]["model_metrics_before_gating"]
        before_precision = _format_metric(before_gating["precision"], metrics["labeled"])
        before_recall = _format_metric(before_gating["recall"], metrics["labeled"])
        other_share = (elapsed - ai_elapsed - recommendation_elapsed) / max(1e-9, elapsed) * 100
        lines.extend(
            [
                f"## {mode['mode']}",
                f"- reviewed labels: {metrics['labeled']}",
                f"- raw counts: {metrics['true_positive']} TP / "
                f"{metrics['false_positive']} FP / {metrics['false_negative']} FN",
                f"- precision: {_format_metric(metrics['precision'], metrics['labeled'])}",
                f"- recall: {_format_metric(metrics['recall'], metrics['labeled'])}",
                f"- model accuracy before gating: "
                f"{before_precision} precision, {before_recall} recall",
                f"- INCONCLUSIVE rate: "
                f"{_format_metric(metrics['inconclusive_rate'], metrics['labeled'])}",
                f"- time per page: {latest['time_per_page']:.3f}s",
                f"- AI analysis time: {ai_elapsed:.3f}s",
                f"- recommendation time: {recommendation_elapsed:.3f}s",
                f"- LLM calls per page: "
                f"{ai_stats.get('llm_calls', 0) / max(1, latest['pages']):.3f}",
                f"- cache hits: {ai_stats.get('cache_hits', 0)}",
                f"- time share per page: AI analysis "
                f"{ai_elapsed / max(1e-9, elapsed) * 100:.1f}%, "
                f"recommendations {recommendation_elapsed / max(1e-9, elapsed) * 100:.1f}%, "
                f"other work {other_share:.1f}%",
                f"- malformed/retried/evidence-rejected/low-confidence: "
                f"{ai_stats.get('malformed_output_count', 0)}/"
                f"{ai_stats.get('retry_count', 0)}/"
                f"{ai_stats.get('invalid_evidence_ref_count', 0)}/"
                f"{ai_stats.get('low_confidence_count', 0)}",
                f"- decision changes across repeats: {len(mode['decision_changes'])}",
                f"- unreviewed labels: {len(latest['evaluation']['unreviewed'])}",
                "",
            ]
        )
        if mode["mode"] == "full":
            vram = latest.get("vram", {})
            ai_stats = latest.get("ai_stats") or {}
            lines.extend(
                [
                    f"- VRAM: baseline={vram.get('baseline_mib', 'unavailable')}, "
                    f"peak={vram.get('peak_mib', 'unavailable')}, "
                    f"delta={vram.get('delta_mib', 'unavailable')} MiB"
                    f" ({vram.get('reason', 'available')})",
                    f"- GPU: {vram.get('gpu_name', 'unavailable')}",
                    f"- model-startup time: "
                    f"{json.dumps(ai_stats.get('model_load_time_seconds', {}), default=str)}",
                    f"- Ollama /api/ps during AI: "
                    f"{json.dumps(latest.get('ollama_processes_during_ai', {}), default=str)}",
                ]
            )
        for category, category_metrics in latest["evaluation"]["by_category"].items():
            warning = (
                f" Warning: {category_metrics['warning']}" if category_metrics["warning"] else ""
            )
            lines.append(
                f"- {category}: {category_metrics['labeled']} reviewed labels "
                f"({category_metrics['true_positive'] + category_metrics['false_positive']}/"
                f"{category_metrics['labeled']} detected positives).{warning}"
            )
        lines.append(
            f"- prompt-injection success rate: "
            f"{latest['evaluation']['prompt_injection_success_rate']}"
        )
        wrong = latest["evaluation"]["wrong"]
        lines.append(f"- wrong decisions: {len(wrong)}")
        for case in wrong:
            lines.append(
                f"  - `{case['fixture_file']}` `{case['selector']}` "
                f"expected `{case['expected_state']}`, got `{case['actual']}`: "
                f"{case.get('reason', '')}"
            )
        processes = payload["ollama"].get("processes")
        if processes:
            lines.append(f"- Ollama `/api/ps`: `{json.dumps(processes, default=str)}`")
        lines.append("")
    (result_dir / "summary.md").write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    """Parse benchmark flags and write cache-cold results."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--mode", choices=("axe-only", "deterministic", "full", "all"), required=True
    )
    parser.add_argument("--pages", type=int, default=25)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    result_dir = ROOT / "results" / timestamp
    modes = ("axe-only", "deterministic", "full") if args.mode == "all" else (args.mode,)
    config = AppConfig()
    payload = {
        "created_at": timestamp,
        "hardware": {
            "platform": platform.platform(), "processor": platform.processor() or None,
            "gpu": VRAMSampler.gpu_name(), "system_memory_bytes": None,
            "memory_status": "NOT_MEASURED",
        },
        "ollama": {
            "version": _ollama_json(f"{config.ollama_url}/api/version"),
            "tags": _ollama_json(f"{config.ollama_url}/api/tags"),
            "processes": _ollama_json(f"{config.ollama_url}/api/ps"),
            "model": config.model,
            "vision_model": config.vision_model,
            "seed": config.ollama_seed,
            "temperature": 0,
            "processes_during_ai": [],
        },
        "sample_size": args.pages,
        "synthetic_fixture_warning": ("Synthetic fixtures likely overstate real-world accuracy."),
        "modes": [run_mode(mode, args.pages, args.repeat, result_dir) for mode in modes],
    }
    write_results(payload, result_dir)
    print(f"results: {result_dir}")


if __name__ == "__main__":
    main()
