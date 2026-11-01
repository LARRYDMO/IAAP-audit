"""Tests for reference baseline audit register integration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _load_reference_audit, _report_context, render_report_html


@pytest.fixture
def test_db(tmp_path: Path) -> sqlite3.Connection:
    """Create a temporary SQLite database initialized with schema."""
    db_file = tmp_path / "test_ref_audit.db"
    conn = init_db(db_file)
    conn.row_factory = sqlite3.Row
    return conn


def test_load_reference_audit_neo_group() -> None:
    """Verify that _load_reference_audit correctly loads neo_group baseline."""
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
    assert "1. Benchmark Executive Summary:" in html
    assert "3. Audit Scope and Environment:" in html
    assert "6. Reporting Notes:" in html
    assert "Notes:" in html
    assert "Current code on the page:" in html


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
