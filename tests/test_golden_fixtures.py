"""Golden fixture comparison test runner.

Scans local HTML fixtures in tests/fixtures/ and asserts findings match
the ground-truth definitions in tests/golden/*.json.
Failures display a readable, formatted diff.
"""

from __future__ import annotations

import difflib
import http.server
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from a11y_audit import safety
from a11y_audit.config import load_config
from a11y_audit.scan import run_scan

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()
GOLDEN_DIR = (Path(__file__).parent / "golden").resolve()


def _expected_findings(golden_file: Path) -> list[dict[str, Any]]:
    """Preserve historical detections while applying the specified R02/S04 policy.

    These two fixtures have no HIGH/CRITICAL journey. Their old severities used
    the previous blanket critical-flow factor; the frozen historical JSON stays
    unchanged. Rule, criterion, outcome and every other severity remain exact.
    """
    changes = {
        "carousel_arrows.json": {("button-name", "4.1.2"): ("HIGH", "MEDIUM")},
        "contrast_gold_link.json": {("color-contrast", "1.4.3"): ("MEDIUM", "LOW")},
    }.get(golden_file.name, {})
    expected = json.loads(golden_file.read_text(encoding="utf-8"))
    matched = set()
    for finding in expected:
        key = (finding["rule_id"], finding["criterion"])
        if key in changes:
            previous, current = changes[key]
            assert finding["severity"] == previous
            finding["severity"] = current
            matched.add(key)
    assert matched == set(changes)
    return expected


class FixtureHttpHandler(http.server.SimpleHTTPRequestHandler):
    """Serve static HTML and PDF files from tests/fixtures/."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy HTTP server logs during test runs."""


@pytest.fixture(scope="module")
def fixture_server():
    """Start a thread-backed HTTP server serving tests/fixtures/."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


def _normalize_findings(rows: list[sqlite3.Row | dict[str, Any]]) -> list[dict[str, Any]]:
    """Normalize and sort finding records for deterministic comparison."""
    findings = []
    seen = set()
    for row in rows:
        r = dict(row)
        rule_id = str(r.get("rule_id") or "").strip()
        criterion = str(r.get("wcag_criterion") or "").strip()
        outcome = str(r.get("outcome") or r.get("result") or "FAIL").strip().upper()
        if outcome in {"NEEDS_REVIEW", "REVIEW"}:
            outcome = "REVIEW"
        severity = str(r.get("severity") or "").strip().upper()

        # Deduplicate identical (rule_id, criterion, outcome, severity)
        key = (rule_id, criterion, outcome, severity)
        if key in seen:
            continue
        seen.add(key)

        findings.append(
            {
                "rule_id": rule_id,
                "criterion": criterion,
                "outcome": outcome,
                "severity": severity,
            }
        )

    return sorted(findings, key=lambda x: (x["rule_id"], x["criterion"], x["severity"]))


def format_findings_diff(actual: list[dict[str, Any]], expected: list[dict[str, Any]]) -> str:
    """Format a human-readable diff between expected and actual findings."""
    actual_json = json.dumps(actual, indent=2, sort_keys=True).splitlines(keepends=True)
    expected_json = json.dumps(expected, indent=2, sort_keys=True).splitlines(keepends=True)

    diff = difflib.unified_diff(
        expected_json,
        actual_json,
        fromfile="expected_golden.json",
        tofile="actual_scan_findings.json",
        lineterm="",
    )

    actual_keys = {(f["rule_id"], f["criterion"]) for f in actual}
    expected_keys = {(f["rule_id"], f["criterion"]) for f in expected}

    missing = expected_keys - actual_keys
    unexpected = actual_keys - expected_keys

    summary = ["\n--- FINDINGS DIFF SUMMARY ---"]
    if missing:
        summary.append(f"  Missing expected findings: {sorted(missing)}")
    if unexpected:
        summary.append(f"  Unexpected findings found: {sorted(unexpected)}")
    summary.append("\n--- UNIFIED DIFF ---")
    summary.extend(diff)
    return "\n".join(summary)


def run_fixture_scan(
    urls: list[str],
    db_path: Path,
    out_dir: Path,
) -> list[dict[str, Any]]:
    """Execute run_scan on fixture URLs and extract normalized findings."""
    cfg = load_config()
    cfg.max_pages_per_site = len(urls) + 2
    cfg.database_path = str(db_path)

    run_scan(
        urls,
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_dir),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT f.rule_id, f.wcag_criterion, f.severity,
                   COALESCE(cr.result, scr.result, 'FAIL') AS outcome
            FROM findings f
            LEFT JOIN check_results cr ON f.check_result_id = cr.id
            LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
            WHERE f.quality_gate_passed = 1
              AND f.status NOT IN ('LIKELY_FALSE_POSITIVE', 'RESOLVED')
            """
        ).fetchall()
        return _normalize_findings(rows)
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit scanning localhost test server during fixture tests."""
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


# --- Individual Fixture Tests with Readable Diffs ---


def test_fixture_blank_pdf_viewer(fixture_server: int, tmp_path: Path) -> None:
    """blank_pdf_viewer.html should not produce false positive defects."""
    url = f"http://127.0.0.1:{fixture_server}/blank_pdf_viewer.html"
    golden_file = GOLDEN_DIR / "blank_pdf_viewer.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_carousel_arrows(fixture_server: int, tmp_path: Path) -> None:
    """carousel_arrows.html should fail button-name without reporting keyboard trap."""
    url = f"http://127.0.0.1:{fixture_server}/carousel_arrows.html"
    golden_file = GOLDEN_DIR / "carousel_arrows.json"
    expected = _expected_findings(golden_file)

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_true_keyboard_trap(fixture_server: int, tmp_path: Path) -> None:
    """true_keyboard_trap.html must detect genuine keyboard trap."""
    url = f"http://127.0.0.1:{fixture_server}/true_keyboard_trap.html"
    golden_file = GOLDEN_DIR / "true_keyboard_trap.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_lang_mismatch_tiny_text(fixture_server: int, tmp_path: Path) -> None:
    """lang_mismatch_tiny_text.html should not fail 3.1.1 on predominantly English body."""
    url = f"http://127.0.0.1:{fixture_server}/lang_mismatch_tiny_text.html"
    golden_file = GOLDEN_DIR / "lang_mismatch_tiny_text.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_lang_real_mismatch(fixture_server: int, tmp_path: Path) -> None:
    """lang_real_mismatch.html should flag page-language failure on full German text."""
    url = f"http://127.0.0.1:{fixture_server}/lang_real_mismatch.html"
    golden_file = GOLDEN_DIR / "lang_real_mismatch.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_contrast_gold_link(fixture_server: int, tmp_path: Path) -> None:
    """contrast_gold_link.html must flag color-contrast for gold link and grey label."""
    url = f"http://127.0.0.1:{fixture_server}/contrast_gold_link.html"
    golden_file = GOLDEN_DIR / "contrast_gold_link.json"
    expected = _expected_findings(golden_file)

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_duplicate_titles(fixture_server: int, tmp_path: Path) -> None:
    """duplicate_titles/dup*.html must detect unique-page-title defect across pages."""
    urls = [f"http://127.0.0.1:{fixture_server}/duplicate_titles/dup{i}.html" for i in (1, 2, 3)]
    golden_file = GOLDEN_DIR / "duplicate_titles.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan(urls, tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))


def test_fixture_iframe_no_focus_style(fixture_server: int, tmp_path: Path) -> None:
    """iframe_no_focus_style.html must flag focus-visible failure."""
    url = f"http://127.0.0.1:{fixture_server}/iframe_no_focus_style.html"
    golden_file = GOLDEN_DIR / "iframe_no_focus_style.json"
    expected = json.loads(golden_file.read_text(encoding="utf-8"))

    actual = run_fixture_scan([url], tmp_path / "scan.db", tmp_path / "out")
    if actual != expected:
        pytest.fail(format_findings_diff(actual, expected))
