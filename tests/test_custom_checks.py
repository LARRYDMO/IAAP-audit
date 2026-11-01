"""Browser tests for custom deterministic checks."""

import sqlite3
from pathlib import Path

import pytest

from a11y_audit.checks.contrast import check_contextual_contrast
from a11y_audit.checks.keyboard import check_keyboard
from a11y_audit.checks.rules import EMITTED_RULE_IDS
from a11y_audit.checks.target_size import check_target_size
from a11y_audit.checks.wcag22 import (
    check_accessible_authentication,
    check_dragging_movements,
    check_redundant_entry,
)
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan


@pytest.fixture()
def chromium_page():
    """Provide a Chromium page, skipping when unavailable."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Chromium is not installed: {exc}")
        page = browser.new_page(viewport={"width": 800, "height": 600})
        yield page
        browser.close()


def _run_checks(chromium_page, fixture: Path, tmp_path: Path):
    conn: sqlite3.Connection = init_db(tmp_path / "checks.db")
    scan_id = create_scan(conn, [fixture.as_uri()], {}, str(tmp_path / "output"))
    page_id = create_page(conn, scan_id, fixture.as_uri())
    chromium_page.goto(fixture.as_uri(), wait_until="networkidle")
    results = (
        check_target_size(chromium_page, conn, page_id),
        check_keyboard(chromium_page, conn, page_id),
        check_contextual_contrast(chromium_page, conn, page_id),
    )
    conn.close()
    return [item for group in results for item in group]


def test_custom_check_outputs_use_the_shared_rule_registry(chromium_page, tmp_path: Path):
    """Every exercised custom check result must use a registered rule ID."""
    fixture = Path(__file__).parent / "fixtures" / "custom_good_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    assert {item["rule_id"] for item in results} <= EMITTED_RULE_IDS


def test_bad_fixture_reports_custom_defects(chromium_page, tmp_path: Path):
    """The defective fixture triggers target-size and contextual checks."""
    fixture = Path(__file__).parent / "fixtures" / "custom_bad_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    failed_rules = {item["rule_id"] for item in results if item["result"] == "FAIL"}
    inconclusive_rules = {item["rule_id"] for item in results if item["result"] == "INCONCLUSIVE"}
    assert "target-size" in failed_rules
    assert "contextual-contrast" in inconclusive_rules


def test_good_fixture_has_no_failures(chromium_page, tmp_path: Path):
    """The known-good fixture does not produce false-positive failures."""
    fixture = Path(__file__).parent / "fixtures" / "custom_good_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    assert not [item for item in results if item["result"] == "FAIL"]


def test_wcag22_checks_detect_issues(chromium_page, tmp_path: Path):
    """WCAG 2.2 checks properly identify auth paste-blocking and dragging."""
    test_html = """<!doctype html>
    <html><body>
      <form>
        <input type="password" id="pwd" onpaste="return false;">
        <input type="email" id="email" name="email">
        <input type="email" id="confirm_email" name="confirm_email">
      </form>
      <div id="drag-item" draggable="true">Drag me</div>
    </body></html>"""
    test_file = tmp_path / "wcag22_test.html"
    test_file.write_text(test_html, encoding="utf-8")
    conn: sqlite3.Connection = init_db(tmp_path / "wcag_checks.db")
    scan_id = create_scan(conn, [test_file.as_uri()], {}, str(tmp_path / "wcag_output"))
    page_id = create_page(conn, scan_id, test_file.as_uri())
    chromium_page.goto(test_file.as_uri(), wait_until="networkidle")
    results = (
        check_accessible_authentication(chromium_page, conn, page_id),
        check_dragging_movements(chromium_page, conn, page_id),
        check_redundant_entry(chromium_page, conn, page_id),
    )
    conn.close()
    flat_results = [item for group in results for item in group]
    results_by_rule = {item["rule_id"]: item["result"] for item in flat_results}
    assert results_by_rule["accessible-authentication"] == "FAIL"
    assert results_by_rule["dragging-movements"] == "INCONCLUSIVE"
    assert results_by_rule["redundant-entry"] == "INCONCLUSIVE"
