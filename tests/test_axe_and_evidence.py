"""End-to-end deterministic audit and evidence tests."""

import sqlite3
from pathlib import Path

import pytest

from a11y_audit.checks.axe_runner import audit_page
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan


@pytest.fixture()
def chromium_page():
    """Provide a Chromium page, skipping when the browser is not installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Chromium is not installed: {exc}")
        page = browser.new_page()
        yield page
        browser.close()


def test_bad_fixture_produces_axe_findings_and_hashed_evidence(
    chromium_page,
    tmp_path: Path,
):
    """Known fixture defects produce findings linked to on-disk evidence."""
    conn: sqlite3.Connection = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["file:///bad_page.html"], {}, str(tmp_path / "output"))
    page_id = create_page(conn, scan_id, "file:///bad_page.html")
    fixture = Path(__file__).parent / "fixtures" / "bad_page.html"
    chromium_page.goto(fixture.as_uri(), wait_until="networkidle")

    findings = audit_page(chromium_page, conn, page_id, tmp_path / "output", scan_id)

    rule_ids = {finding["rule_id"] for finding in findings}
    assert {"image-alt", "label", "color-contrast"} <= rule_ids
    evidence = conn.execute("SELECT * FROM evidence WHERE page_id = ?", (page_id,)).fetchall()
    assert len(evidence) >= 3
    for row in evidence:
        assert row["file_path"]
        assert Path(row["file_path"]).is_file()
        assert row["sha256"]
    conn.close()
