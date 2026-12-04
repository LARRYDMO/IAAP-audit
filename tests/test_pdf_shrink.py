"""Tests verifying PDF report page count reduction and deduplication."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pypdf
import pytest

from a11y_audit.coverage.checklist import build_checklist
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _finding_data, build_report


def test_build_checklist_groups_by_criterion_and_uses_page_count():
    """Manual checklist must use page counts instead of repeating all URLs per row."""
    pages = [{"url": f"https://example.com/page-{i}"} for i in range(50)]
    matrix = [
        {
            "criterion": "1.2.1",
            "title": "Audio-only and Video-only",
            "status": "TESTED_PARTIAL",
            "evidence_ids": [1, 2],
            "evidence_paths": [],
            "manual_steps": ["Check media transcript"],
        },
        {
            "criterion": "1.2.2",
            "title": "Captions (Prerecorded)",
            "status": "NEEDS_MANUAL_REVIEW",
            "evidence_ids": [],
            "evidence_paths": [],
            "manual_steps": ["Verify synchronized captions"],
        },
    ]

    checklist = build_checklist(matrix, pages)
    assert len(checklist) == 2
    for item in checklist:
        # Must not repeat the comma-separated list of 50 URLs in the item
        assert "page-49" not in str(item.get("url") or item.get("page_scope"))
        assert item.get("page_count") == 50
        assert "50 page(s)" in str(item.get("scope") or item.get("page_scope") or item.get("url"))


def test_inconclusive_items_grouped_by_criterion_and_rule():
    """Inconclusive items in _finding_data should group across pages with page_count."""
    conn = init_db(":memory:")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        ('["https://example.com"]', "{}", "."),
    )
    scan_id = cur.lastrowid

    # Create 10 pages with the identical inconclusive check
    for i in range(10):
        cur.execute(
            "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
            (scan_id, f"https://example.com/p{i}"),
        )
        pid = cur.lastrowid
        cur.execute(
            """INSERT INTO check_results
               (page_id, rule_id, result, criterion, detail)
               VALUES (?, ?, ?, ?, ?)""",
            (pid, "multiple-ways", "INCONCLUSIVE", "2.4.5", '{"help": "Check site navigation"}'),
        )
    conn.commit()

    findings, inconclusive, fps, m_revs = _finding_data(conn, scan_id)
    # 10 pages with the same inconclusive check should be consolidated into 1 review task
    assert len(inconclusive) == 1
    assert inconclusive[0]["page_count"] == 10
    assert inconclusive[0]["rule_id"] == "multiple-ways"


def test_scan_53_pdf_has_fewer_than_150_pages(tmp_path: Path):
    """Verify that building the PDF for 50-page Scan 53 results in under 150 pages."""
    db_path = Path("data/a11y_audit.db")
    if not db_path.exists():
        pytest.skip("data/a11y_audit.db not found")

    # Work on a coherent SQLite snapshot, including committed WAL contents.
    # Migration, scope updates and report-side writes must never touch history.
    isolated_db = tmp_path / "scan53-isolated.db"
    with (
        closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(isolated_db)) as snapshot,
    ):
        source.backup(snapshot)
    with closing(init_db(isolated_db)) as conn:
        # Check that scan 53 exists
        row = conn.execute("SELECT id FROM scans WHERE id = 53").fetchone()
        if not row:
            pytest.skip("Scan 53 not found in data/a11y_audit.db")

        output_pdf = tmp_path / "shrunk_scan_53.pdf"
        build_report(conn, 53, output_pdf)

        assert output_pdf.exists()
        reader = pypdf.PdfReader(str(output_pdf))
        page_count = len(reader.pages)
        print(f"\n[PDF SHRINK VERIFICATION] Page count: {page_count} (target: < 150)")
        assert page_count < 150, f"Expected < 150 pages, but got {page_count}"
