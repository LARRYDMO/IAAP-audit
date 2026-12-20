"""Tests for reference baseline audit register integration."""

from __future__ import annotations

import json
import sqlite3
from html import unescape
from pathlib import Path

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.report import builder as report_builder
from a11y_audit.report.builder import _load_reference_audit, _report_context, render_report_html


@pytest.fixture
def test_db(tmp_path: Path) -> sqlite3.Connection:
    """Create a temporary SQLite database initialized with schema."""
    db_file = tmp_path / "test_ref_audit.db"
    conn = init_db(db_file)
    conn.row_factory = sqlite3.Row
    return conn


def _require_neo_group_reference_artifact() -> None:
    """Keep historical client assertions conditional on their actual local register."""
    data_dir = Path(report_builder.__file__).resolve().parents[3] / "data"
    if not data_dir.exists():
        data_dir = Path("data")
    for path in sorted(data_dir.glob("reference_audit_*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        domains = {
            domain.lower().strip().removeprefix("www.")
            for domain in data.get("target_domains", [])
        }
        if domains & {"neo.group", "neo-group.in"}:
            return
    pytest.skip(
        "Optional Neo Group reference register is unavailable: "
        "no matching data/reference_audit_*.json artifact"
    )


def test_load_reference_audit_neo_group() -> None:
    """Verify that _load_reference_audit correctly loads neo_group baseline."""
    _require_neo_group_reference_artifact()
    ref = _load_reference_audit(["https://www.neo.group/", "https://neo-group.in/about"])
    assert ref is not None
    assert ref["target_name"] == "Neo Group Website"
    assert ref["summary"]["total"] == 17
    assert ref["summary"]["fixed"] == 11
    assert ref["summary"]["partially_fixed"] == 3
    assert ref["summary"]["not_fixed"] == 1
    assert ref["summary"]["not_verified"] == 2
    assert len(ref["issues"]) == 17
    assert len(ref["key_outstanding_observations"]) == 6


def test_load_reference_audit_unmatched_domain() -> None:
    """Verify that unrelated domains return None without errors."""
    ref = _load_reference_audit(["https://example.com/"])
    assert ref is None


def test_reference_audit_rendered_in_html(test_db: sqlite3.Connection) -> None:
    """Verify that reference audit section is rendered in HTML when domain matches."""
    _require_neo_group_reference_artifact()
    conn = test_db
    conn.execute(
        """
        INSERT INTO scans (id, status, urls, created_at)
        VALUES (1, 'COMPLETED', 'https://www.neo.group/', '2026-10-31 00:00:00')
        """
    )
    conn.execute(
        """
        INSERT INTO pages (id, scan_id, url, status)
        VALUES (1, 1, 'https://www.neo.group/', 200)
        """
    )
    conn.commit()

    context = _report_context(conn, 1, findings=[], inconclusive=[])
    assert context["reference_audit"] is not None
    assert context["reference_audit"]["summary"]["total"] == 17

    html = render_report_html(conn, 1)
    assert "Consolidated Issue Register and Verification Observations" in html
    assert "NVDA screen reader with Google Chrome" in html
    assert "Detailed Baseline Issue Register (17 Issues)" in html
    assert "There is no mechanism is available to pause stop autoplaying content" in html
    assert "Expand collapse state of primary navigation menu" in html
    # Retain source facts without coupling the readable view to numbered legacy headings.
    decoded = unescape(html)
    baseline = context["reference_audit"]
    for key in ("executive_summary", "audit_scope_and_environment", "reporting_notes"):
        if baseline.get(key):
            assert baseline[key] in decoded
    for issue in baseline["issues"]:
        if issue.get("notes"):
            assert issue["notes"] in decoded
        if issue.get("current_code"):
            assert issue["current_code"] in decoded
    assert "historical observations imported from a supplied register" in html


def test_temporary_synthetic_reference_register_loads_and_renders(
    test_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Test reference integration independently of optional historical client data."""
    reference = {
        "target_name": "Temporary synthetic reference register",
        "target_domains": ["synthetic.example.test"],
        "testing_environment": "Synthetic unit test; no client evaluation",
        "summary": {
            "total": 1, "fixed": 0, "partially_fixed": 0, "not_fixed": 0, "not_verified": 1,
        },
        "issues": [{
            "issue_number": "SYNTHETIC-1",
            "title": "Synthetic control name example",
            "wcag_criterion": "4.1.2",
            "status": "Not Verified",
            "url": "https://synthetic.example.test/example",
            "description": "A test-only example of a control with no name.",
            "recommendation": "Give the synthetic control an accessible name.",
            "verification_observation": "Not evaluated against a real website.",
        }],
    }
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "reference_audit_synthetic.json").write_text(
        json.dumps(reference), encoding="utf-8"
    )
    environment = report_builder._template_environment()
    monkeypatch.setattr(
        report_builder, "__file__", str(tmp_path / "src/a11y_audit/report/builder.py")
    )
    monkeypatch.setattr(report_builder, "_template_environment", lambda: environment)
    loaded = _load_reference_audit(["https://synthetic.example.test/example"])
    assert loaded is not None
    assert loaded["target_name"] == reference["target_name"]
    assert loaded["issues"][0]["wcag_title"] == "Name, Role, Value"
    assert _load_reference_audit(["https://unrelated.example.test/"]) is None

    test_db.execute(
        "INSERT INTO scans (id, status, urls) VALUES (1, 'completed', ?)",
        (json.dumps(["https://synthetic.example.test/example"]),),
    )
    test_db.execute(
        "INSERT INTO pages (scan_id, url, status) VALUES (1, ?, 'completed')",
        ("https://synthetic.example.test/example",),
    )
    test_db.commit()
    rendered = render_report_html(test_db, 1)
    assert "Temporary synthetic reference register" in rendered
    assert "Synthetic control name example" in rendered
    assert "Not evaluated against a real website." in rendered


def test_autoplay_video_without_pause_controls_fails_222() -> None:
    """Verify that autoplaying video without pause controls fails WCAG 2.2.2."""
    from unittest.mock import MagicMock

    from a11y_audit.checks.extended import check_media_and_timing

    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "hasMedia": True,
        "videoMissingCaptions": False,
        "audioAutoplays": False,
        "hasRefresh": False,
        "refreshSec": None,
        "hasMarquee": False,
        "autoplayVideoWithoutControls": True,
        "autoplayVideoCount": 2,
        "videoSnippet": "<video autoplay loop></video>",
    }
    results = check_media_and_timing(mock_page, conn=None, page_id=1)
    p_results = [r for r in results if r["rule_id"] == "pause-stop-hide"]
    assert len(p_results) == 1
    assert p_results[0]["result"] == "FAIL"
    assert p_results[0]["criterion"] == "2.2.2"
    assert "Autoplaying moving video lacks mechanism" in p_results[0]["detail"]["title"]
