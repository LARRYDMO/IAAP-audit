"""Tests for accessible report rendering and wording safeguards."""

import re
import sqlite3

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import (
    add_check_result,
    add_evidence,
    add_finding,
    create_page,
    create_scan,
)
from a11y_audit.report.builder import render_report_html


def _report_db(tmp_path):
    """Create a scan with one failed and one inconclusive result."""
    conn: sqlite3.Connection = init_db(tmp_path / "report.db")
    scan_id = create_scan(
        conn,
        ["https://example.test"],
        {"target_criteria": ["1.1.1", "2.4.4"]},
        str(tmp_path),
    )
    page_id = create_page(conn, scan_id, "https://example.test")
    failed = add_check_result(
        conn, page_id, "image-alt", "FAIL", 1.0, '{"help":"Images need alternate text"}', "1.1.1"
    )
    finding_id = add_finding(
        conn,
        "fingerprint",
        "Images need alternate text",
        check_result_id=failed,
        severity="HIGH",
        description="An image is missing an accessible text alternative.",
        recommendation="Add meaningful alternative text.",
        wcag_criterion="1.1.1",
        public_id="A11Y-2026-000001",
    )
    add_evidence(
        conn,
        "screenshot",
        finding_id=finding_id,
        page_id=page_id,
        file_path="evidence/image.png",
    )
    add_check_result(conn, page_id, "custom-context", "INCONCLUSIVE", None, None, "2.4.4")
    return conn, scan_id


def test_rendered_report_contains_required_sections_and_no_banned_words(tmp_path):
    """The report has structure and never uses prohibited claims."""
    conn, scan_id = _report_db(tmp_path)
    rendered = render_report_html(conn, scan_id)
    text = re.sub(r"<[^>]+>", " ", rendered)
    assert "Executive summary" in text
    assert "Automated coverage disclosure" in text
    assert "INCONCLUSIVE items" in text
    assert not re.search(r"\b(compliant|certified)\b", text, re.IGNORECASE)
    assert 'alt="Evidence screenshot' in rendered
    assert "<h1" in rendered and "<h2" in rendered
    conn.close()
