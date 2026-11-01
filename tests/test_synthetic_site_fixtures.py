"""Exercise the same generic checks against unrelated local site shapes."""

from pathlib import Path

import pytest

from a11y_audit.checks.rules import EMITTED_RULE_IDS
from a11y_audit.checks.semantic import check_alt_text_quality, check_link_button_clarity
from a11y_audit.crawler.discovery import normalize_url
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan


@pytest.fixture()
def chromium_page():
    """Launch local Chromium when the optional browser runtime is installed."""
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


def test_generic_checks_run_on_unrelated_synthetic_site_fixtures(
    chromium_page, tmp_path: Path
) -> None:
    """Run common checks on static, responsive, SPA, defect, image, and URL fixtures."""
    fixture_dir = Path(__file__).parent / "fixtures" / "sites"
    fixtures = sorted(fixture_dir.glob("*.html"))
    assert len(fixtures) == 6

    for fixture in fixtures:
        chromium_page.goto(fixture.as_uri(), wait_until="domcontentloaded")
        if fixture.stem == "dynamic_spa":
            chromium_page.wait_for_selector("#app h1")

        conn = init_db(tmp_path / f"{fixture.stem}.db")
        base_url = f"https://{fixture.stem}.fixture.test/"
        scan_id = create_scan(conn, [base_url], {}, str(tmp_path))
        page_id = create_page(conn, scan_id, base_url)
        results = check_alt_text_quality(chromium_page, conn, page_id)
        results.extend(check_link_button_clarity(chromium_page, conn, page_id))
        assert results, f"No checks ran for {fixture.name}"
        assert {item["rule_id"] for item in results} <= EMITTED_RULE_IDS
        stored = conn.execute(
            "SELECT COUNT(*) FROM check_results WHERE page_id = ?", (page_id,)
        ).fetchone()[0]
        assert stored == len(results)
        conn.close()

    assert normalize_url("https://example.test:443/items?page=2#top") == (
        "https://example.test/items?page=2"
    )
