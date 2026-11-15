"""Generate the README benchmark section from an evaluation results.json file."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

START = "<!-- BENCHMARKS:START -->"
END = "<!-- BENCHMARKS:END -->"


def format_metric(value: float | int | None, labeled: int) -> str:
    """Render a metric without turning an undefined denominator into 1.000."""
    if labeled == 0 or value is None:
        return "n/a (no reviewed labels)"
    return f"{value:.3f}"


def render(results: dict) -> str:
    """Render benchmark tables without inventing values for missing runs."""
    lines = [
        START,
        f"Benchmark date: `{results.get('created_at', 'unknown')}`",
        f"Sample size: `{results.get('sample_size', 'unknown')} pages`.",
        "",
        "| Mode | Reviewed labels | Precision | Recall | INCONCLUSIVE rate | "
        "Time/page | LLM calls/page |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for mode in results.get("modes", []):
        latest = mode["repetitions"][-1]
        metrics = latest["evaluation"]["metrics"]
        stats = latest.get("ai_stats") or {}
        lines.append(
            f"| {mode['mode']} | {metrics['labeled']} | "
            f"{format_metric(metrics['precision'], metrics['labeled'])} | "
            f"{format_metric(metrics['recall'], metrics['labeled'])} | "
            f"{format_metric(metrics['inconclusive_rate'], metrics['labeled'])} | "
            f"{latest['time_per_page']:.3f}s | "
            f"{stats.get('llm_calls', 0) / max(1, latest['pages']):.3f} |"
        )
    lines.extend(
        [
            "",
            "FAIL is the positive class. INCONCLUSIVE is treated as not-detected for recall "
            "and is shown separately. Labels with `human_reviewed: false` are excluded from "
            "headline metrics. Synthetic fixtures likely overstate real-world accuracy.",
            END,
        ]
    )
    return "\n".join(lines)


def main() -> None:
    """Replace the marked README section from results.json."""
    parser = argparse.ArgumentParser()
    parser.add_argument("results_json", type=Path)
    parser.add_argument("--readme", type=Path, default=Path("README.md"))
    args = parser.parse_args()
    results = json.loads(args.results_json.read_text(encoding="utf-8"))
    readme = args.readme.read_text(encoding="utf-8")
    before, marker, after = readme.partition(START)
    if not marker:
        raise ValueError(f"README is missing {START}")
    _, _, tail = after.partition(END)
    args.readme.write_text(before + render(results) + tail, encoding="utf-8")


if __name__ == "__main__":
    main()
