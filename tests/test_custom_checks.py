"""Browser tests for custom deterministic checks."""

import sqlite3
from pathlib import Path

import pytest

from a11y_audit.checks.contrast import check_contextual_contrast
from a11y_audit.checks.keyboard import check_keyboard
from a11y_audit.checks.rules import EMITTED_RULE_IDS
from a11y_audit.checks.target_size import check_target_size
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


def test_custom_check_outputs_use_the_shared_rule_registry(
    chromium_page, tmp_path: Path
):
    """Every exercised custom check result must use a registered rule ID."""
    fixture = Path(__file__).parent / "fixtures" / "custom_good_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    assert {item["rule_id"] for item in results} <= EMITTED_RULE_IDS


def test_bad_fixture_reports_custom_defects(chromium_page, tmp_path: Path):
    """The defective fixture triggers target-size and contextual checks."""
    fixture = Path(__file__).parent / "fixtures" / "custom_bad_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    failed_rules = {item["rule_id"] for item in results if item["result"] == "FAIL"}
    inconclusive_rules = {
        item["rule_id"] for item in results if item["result"] == "INCONCLUSIVE"
    }
    assert "target-size" in failed_rules
    assert "contextual-contrast" in inconclusive_rules


def test_good_fixture_has_no_failures(chromium_page, tmp_path: Path):
    """The known-good fixture does not produce false-positive failures."""
    fixture = Path(__file__).parent / "fixtures" / "custom_good_page.html"
    results = _run_checks(chromium_page, fixture, tmp_path)
    assert not [item for item in results if item["result"] == "FAIL"]
