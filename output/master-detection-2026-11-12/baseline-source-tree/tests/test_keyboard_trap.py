"""Deterministic keyboard trap detector tests (WCAG 2.2 SC 2.1.2).

Verifies:
1. carousel_arrows.html produces no 2.1.2 finding.
2. true_keyboard_trap.html produces a FAIL for 2.1.2 with focus_trace attached.
3. modal_dialog_escape.html produces PASS for 2.1.2 when Escape is pressed.
4. Focus trace captures all required metadata (step, key, path, tag, name, bounding_box,
   inside_iframe, document_url).
5. Remediation text contains generic guidance without fictitious functions.
"""

from __future__ import annotations

import http.server
import json
import sqlite3
import threading
from pathlib import Path

import pytest

from a11y_audit import safety
from a11y_audit.remediation.framework_detect import FrameworkDetection
from a11y_audit.remediation.suggest import suggest_finding
from tests.test_golden_fixtures import FixtureHttpHandler, run_fixture_scan

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()


@pytest.fixture(scope="module")
def fixture_server():
    """Start local HTTP server serving fixtures."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit scanning localhost test server during fixture tests."""
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


def test_carousel_arrows_produces_no_keyboard_trap_finding(
    fixture_server: int, tmp_path: Path
) -> None:
    """carousel_arrows.html must produce NO 2.1.2 finding."""
    url = f"http://127.0.0.1:{fixture_server}/carousel_arrows.html"
    db_path = tmp_path / "scan_carousel.db"
    out_dir = tmp_path / "out_carousel"

    findings = run_fixture_scan([url], db_path, out_dir)

    # 1. No finding for criterion 2.1.2 or rule keyboard-trap
    trap_findings = [
        f for f in findings if f.get("criterion") == "2.1.2" or f.get("rule_id") == "keyboard-trap"
    ]
    assert trap_findings == [], f"Expected no 2.1.2 findings, got {trap_findings}"

    # 2. In database check_results, 2.1.2 outcome is PASS
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT result, detail FROM check_results WHERE criterion = '2.1.2'"
        ).fetchone()
        assert row is not None, "Expected check_result for 2.1.2"
        assert row[0] == "PASS"
        detail = json.loads(row[1])
        assert "focus_trace" in detail
        assert len(detail["focus_trace"]) > 0
    finally:
        conn.close()


def test_true_keyboard_trap_produces_fail_with_focus_trace(
    fixture_server: int, tmp_path: Path
) -> None:
    """true_keyboard_trap.html must detect keyboard trap and attach focus_trace evidence."""
    url = f"http://127.0.0.1:{fixture_server}/true_keyboard_trap.html"
    db_path = tmp_path / "scan_trap.db"
    out_dir = tmp_path / "out_trap"

    findings = run_fixture_scan([url], db_path, out_dir)

    # 1. Must produce a finding for 2.1.2 keyboard-trap with outcome FAIL
    trap_findings = [
        f for f in findings if f.get("criterion") == "2.1.2" and f.get("rule_id") == "keyboard-trap"
    ]
    assert len(trap_findings) == 1, f"Expected 1 keyboard-trap finding, got {trap_findings}"
    assert trap_findings[0]["outcome"] == "FAIL"

    # 2. Database checks: finding exists and has focus_trace in evidence
    conn = sqlite3.connect(db_path)
    try:
        f_row = conn.execute(
            "SELECT f.id, cr.detail FROM findings f "
            "JOIN check_results cr ON cr.id = f.check_result_id "
            "WHERE f.rule_id = 'keyboard-trap'"
        ).fetchone()
        assert f_row is not None
        f_id, f_detail_str = f_row
        f_detail = json.loads(f_detail_str)
        assert "focus_trace" in f_detail
        trace = f_detail["focus_trace"]
        assert len(trace) >= 3

        # Verify trace step schema
        first_step = trace[0]
        assert "step" in first_step
        assert "key" in first_step
        assert "path" in first_step
        assert "tag" in first_step
        assert "name" in first_step
        assert "bounding_box" in first_step
        assert "inside_iframe" in first_step
        assert "document_url" in first_step

        # Evidence table check
        ev_rows = conn.execute(
            "SELECT evidence_type, content FROM evidence WHERE finding_id = ?", (f_id,)
        ).fetchall()
        types = [r[0] for r in ev_rows]
        assert "focus_trace" in types, f"Expected focus_trace evidence type, got {types}"

        # Check evidence content is valid JSON matching trace
        trace_ev = next(r[1] for r in ev_rows if r[0] == "focus_trace")
        ev_data = json.loads(trace_ev)
        assert isinstance(ev_data, list)
        assert len(ev_data) == len(trace)
    finally:
        conn.close()


def test_modal_dialog_with_escape_produces_pass(fixture_server: int, tmp_path: Path) -> None:
    """modal_dialog_escape.html with Escape handling produces PASS and no finding."""
    url = f"http://127.0.0.1:{fixture_server}/modal_dialog_escape.html"
    db_path = tmp_path / "scan_modal.db"
    out_dir = tmp_path / "out_modal"

    findings = run_fixture_scan([url], db_path, out_dir)

    # 1. No finding for criterion 2.1.2
    trap_findings = [f for f in findings if f.get("criterion") == "2.1.2"]
    assert trap_findings == [], (
        f"Expected no 2.1.2 finding for modal with Escape, got {trap_findings}"
    )

    # 2. Database check_results has 2.1.2 as PASS
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT result, detail FROM check_results WHERE criterion = '2.1.2'"
        ).fetchone()
        assert row is not None
        assert row[0] == "PASS"
        detail = json.loads(row[1])
        # Escape key should have been recorded in focus_trace
        keys = [s.get("key") for s in detail.get("focus_trace", [])]
        assert "Escape" in keys or detail.get("can_leave") is True
    finally:
        conn.close()


def test_remediation_generic_guidance_no_close_overlay() -> None:
    """Remediation text for keyboard-trap must provide generic guidance and no closeOverlay()."""
    finding = {
        "rule_id": "keyboard-trap",
        "wcag_criterion": "2.1.2",
        "selector": "#trap-input",
        "detail": json.dumps({"title": "Keyboard trap detected"}),
    }
    suggestion = suggest_finding(finding, FrameworkDetection("vanilla", 1.0, {}), client=None)
    rec = suggestion.recommendation
    assert rec is not None
    # Must not contain fictitious closeOverlay or similar methods
    combined_text = f"{rec.recommended_change} {rec.after_code} {rec.implementation_instructions}"
    assert "closeOverlay" not in combined_text
    assert "closeOverlay()" not in combined_text
    assert "dismissModal()" not in combined_text
    assert "Escape" in combined_text
    assert "Tab" in combined_text
