"""Local HTTP browser-to-export benchmark with failures, redirects and disclosures.

The loopback safety exception is confined to this engineering harness. Production
authorization and SSRF checks are unchanged. The server binds only to loopback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit


def _canonical_page_id(value: Any) -> int | None:
    """Accept positive integer IDs and their canonical ASCII decimal export form."""
    if type(value) is int:
        return value if value > 0 else None
    if (type(value) is str and value.isascii() and value.isdecimal()
            and not value.startswith("0")):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _execution_partition_checks(
    exported: dict[str, Any], scan_id: int, root_url: str,
) -> dict[str, bool]:
    """Require honest per-fixture coverage, including the intended short pages."""
    pages = exported.get("pages", [])
    records = exported.get("page_execution", [])
    summary = exported.get("page_execution_summary", {})
    expected_lengths = {"/": 63, "/destination": 43, "/dynamic": 30}
    expected_paths = {*expected_lengths, "/failed"}
    coverage_keys = {
        "fully_audited": "FULL", "partially_audited": "PARTIAL", "failed": "FAILED",
        "skipped": "SKIPPED", "unknown": "UNKNOWN", "not_attempted": "NOT_ATTEMPTED",
    }
    expected_counts = {key: 0 for key in coverage_keys}
    expected_counts.update(partially_audited=3, failed=1)
    observed = Counter(record.get("coverage") for record in records)
    page_ids = [_canonical_page_id(page.get("id")) for page in pages]
    record_ids = [_canonical_page_id(record.get("page_id")) for record in records]
    checks = {
        "exact_four_page_record_identities": len(pages) == len(records) == 4
        and None not in page_ids + record_ids
        and len(set(page_ids)) == 4 and Counter(record_ids) == Counter(page_ids),
        "exact_four_fixture_paths": Counter(
            urlsplit(record.get("requested_url", "")).path for record in records
        ) == Counter({path: 1 for path in expected_paths}),
        "coverage_partition_matches_actual_records": all(
            summary.get(key) == observed[state] == expected_counts[key]
            for key, state in coverage_keys.items()
        ) and sum(summary.get(key, -1) for key in coverage_keys) == len(pages),
        "navigation_denominators_measured": summary.get("page_records") == 4
        and summary.get("attempted") == summary.get("loaded") == 4
        and summary.get("loaded_unknown") == 0,
    }
    origin = urlsplit(root_url)
    required = {"deterministic_pipeline", "image_inventory", "finding_enrichment"}
    for record in records:
        location = urlsplit(record.get("requested_url", ""))
        path = location.path
        checks[f"{path}:own_fixture_navigation"] = (
            location.scheme == origin.scheme and location.netloc == origin.netloc
            and record.get("scan_id") == scan_id and record.get("audit_mode") == "deterministic"
            and record.get("navigation_attempted") is True and record.get("loaded") is True
        )
        if path in expected_lengths:
            length = expected_lengths[path]
            completed = record.get("completed_stages", [])
            checks[f"{path}:short_content_disclosed_as_partial"] = (
                record.get("status") == "completed" and record.get("http_status") == 200
                and record.get("page_state") == record.get("coverage") == "PARTIAL"
                and record.get("render_quality") == "OK" and record.get("main_present") is True
                and record.get("main_text_length") == length < 200
                and record.get("state_reason") == (
                    f"Rendered main/body text has {length} characters; threshold 200"
                )
            )
            checks[f"{path}:configured_stages_completed_without_failure"] = (
                set(record.get("required_stages", [])) == required
                and required | {"navigation", "render_quality", "run_axe"} <= set(completed)
                and len(completed) == len(set(completed))
                and record.get("failed_stages") == record.get("skipped_stages") == {}
            )
        elif path == "/failed":
            checks["/failed:intentional_503_failure_retained"] = (
                record.get("status") == "error" and record.get("http_status") == 503
                and record.get("page_state") == record.get("coverage") == "FAILED"
                and record.get("render_quality") == "BLOCKED_ERROR"
                and record.get("state_reason") == "HTTP 503; page content could not be evaluated"
                and record.get("required_stages") == ["navigation"]
                and record.get("completed_stages") == []
                and record.get("failed_stages") == {"navigation": "Server error (503)"}
                and record.get("skipped_stages") == {}
            )
        else:
            checks[f"{path}:unexpected_fixture"] = False
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path("src"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=["baseline", "current"], required=True)
    parser.add_argument("--port", type=int, default=51479)
    args = parser.parse_args()
    source = args.source_root.resolve()
    sys.path.insert(0, str(source))
    from pypdf import PdfReader

    import a11y_audit
    from a11y_audit import safety
    from a11y_audit.ai.call_wrapper import AICallWrapper
    from a11y_audit.ai.ollama_client import OllamaClient
    from a11y_audit.config import AppConfig
    from a11y_audit.scan import run_scan

    if source not in Path(a11y_audit.__file__).resolve().parents:
        raise RuntimeError("Source isolation failed")
    args.output.mkdir(parents=True, exist_ok=False)
    root_url = f"http://localhost:{args.port}/"

    def document(title: str, content: str) -> bytes:
        return (
            f'<!doctype html><html lang="en"><head><title>{title}</title></head>'
            f"<body><main><h1>{title}</h1>{content}</main></body></html>"
        ).encode()

    pages = {
        "/": document(
            "Pipeline fixture",
            '<input id="newsletter" aria-label="Email address for newsletter" type="email">'
            '<button id="unnamed" style="width:80px;height:32px"></button>'
            '<a href="/dynamic">Dynamic</a><a href="/redirect">Redirect</a>'
            '<a href="/failed">Failed page</a><a href="/failed.pdf">Failed PDF</a>'
            '<a href="/broken.pdf">Broken PDF</a>',
        ),
        "/dynamic": document(
            "Dynamic fixture",
            '<button type="button" aria-controls="panel" aria-expanded="false" '
            "onclick=\"document.getElementById('panel').innerHTML='<a href=/revealed>Read</a>'\">"
            'Show documents</button><div id="panel"></div>',
        ),
        "/destination": document("Redirect destination", "<p>Recorded destination.</p>"),
        "/revealed": document("Revealed destination", "<p>Dynamic route.</p>"),
    }
    events = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            path = urlsplit(self.path).path
            status = 200
            mime = "text/html"
            body = pages.get(path, b"missing")
            if path == "/redirect":
                status = 302
            elif path in {"/failed", "/failed.pdf"}:
                status = 503
            elif path == "/broken.pdf":
                mime, body = "application/pdf", b"%PDF-invalid-fixture"
            elif path not in pages:
                status = 404
            events.append({"path": self.path, "status": status})
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/destination?variant=a")
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    original_resolver = safety.resolve_and_check_host
    safety.resolve_and_check_host = lambda host: host == "localhost"
    provider_calls = []

    def forbidden(*args, **kwargs):
        provider_calls.append("unexpected_provider_call")
        raise AssertionError("Deterministic benchmark contacted an AI provider")

    original_ask = AICallWrapper.ask
    original_content = OllamaClient.request_content
    AICallWrapper.ask = forbidden
    OllamaClient.request_content = forbidden
    config = AppConfig(
        database_path=str(args.output / "pipeline.db"),
        page_delay_seconds=0,
        max_pages_per_site=4,
        max_depth=1,
        max_pages_per_cluster=3,
        page_timeout_ms=5000,
    )
    report = args.output / "report.pdf"
    started = perf_counter()
    try:
        result = run_scan(
            [root_url],
            config,
            authorized={"localhost"},
            output_dir=args.output / "raw",
            report_path=report,
            mode="deterministic",
            exclude_test_urls=False,
        )
    finally:
        AICallWrapper.ask = original_ask
        OllamaClient.request_content = original_content
        safety.resolve_and_check_host = original_resolver
        server.shutdown()
        server.server_close()
        thread.join()
    exported = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    stages = exported.get("document_stage_counts", {})
    captures = exported.get("screenshot_accounting", {})
    execution = exported.get("page_execution_summary", {})
    pdf = PdfReader(report)
    execution_checks = _execution_partition_checks(exported, result.scan_id, root_url)
    assertions = {
        "zero_provider_calls": not provider_calls and result.timings["ai_call_count"] == 0,
        "failed_fetch_not_audit": stages.get("failed_fetch") == 1,
        "failed_parse_not_audit": stages.get("parse_failed") == 1
        and stages.get("checks_completed") == 0,
        "failure_recorded": any(
            item.get("state") == "FAILED"
            for item in exported.get("crawl_ledger", {}).get("items", [])
        ),
        "redirect_recorded": any(item["status"] == 302 for item in events),
        "dynamic_link_recorded": any(
            "/revealed" in item.get("url", "")
            for item in exported.get("crawl_ledger", {}).get("items", [])
        ),
        "capture_accounting_reconciles": captures.get("reconciles") is True,
        "execution_partition_measured": all(execution_checks.values()),
        "all_exports_exist": all(
            report.with_suffix(ext).is_file() for ext in (".pdf", ".html", ".json", ".jira.csv")
        ),
        "pdf_has_pages": len(pdf.pages) > 0,
        "unmatched_finding_retained_outside_journeys": any(
            finding.get('selector') == '#unnamed' and finding.get('in_scope') is False
            for finding in exported.get('findings', [])
        ),
    }
    payload = {
        "schema_version": 1,
        "phase": args.phase,
        "source_path": str(a11y_audit.__file__),
        "input_url": root_url,
        "fixture_hash": hashlib.sha256(
            json.dumps(
                {key: value.decode() for key, value in pages.items()}, sort_keys=True
            ).encode()
        ).hexdigest(),
        "shared_config": {
            key: getattr(config, key)
            for key in (
                "page_delay_seconds",
                "max_pages_per_site",
                "max_depth",
                "max_pages_per_cluster",
                "page_timeout_ms",
                "axe_incomplete_cap_per_rule",
                "skip_link_max_focusables",
            )
        },
        "effective_config": config.model_dump(exclude={"database_path"}),
        "runtime_seconds": round(perf_counter() - started, 3),
        "scan_timings": result.timings,
        "page_execution_summary": execution,
        "page_execution_validation": execution_checks,
        "document_stage_counts": stages,
        "screenshot_summary": {k: v for k, v in captures.items() if k != "records"},
        "root_cause_count": len(exported.get("findings", [])),
        "occurrences": exported.get("summary", {}).get("total_occurrences"),
        "provider_calls": provider_calls,
        "http_events": events,
        "pdf_pages": len(pdf.pages),
        "assertions": assertions,
        "limitations": [
            "Synthetic HTTP fixture; independent human adjudication absent.",
            "Failure counts and execution are separate from detection accuracy.",
            "The before/current engine versions intentionally differ.",
        ],
    }
    (args.output / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        json.dumps({k: payload[k] for k in ("phase", "runtime_seconds", "pdf_pages", "assertions")})
    )
    return int(args.phase == "current" and not all(assertions.values()))


if __name__ == "__main__":
    raise SystemExit(main())
