"""Readable low-density pages and failed render inspections remain distinct."""

from unittest.mock import Mock

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.crawler.render_quality import RenderQualityState, assess_render_quality


@pytest.mark.parametrize(
    "content", ["<h1>Done</h1><p>Saved.</p>", "<button>Show documents</button>"]
)
def test_readable_short_page_is_not_blank_or_partial(content):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(f"<!doctype html><html lang=en><body>{content}</body></html>")
            assessment = assess_render_quality(page)
            assert assessment.text_length_outside_iframes > 0
            assert assessment.state == RenderQualityState.OK
        finally:
            browser.close()


def test_failed_dom_and_pixel_inspection_do_not_invent_a_blank_page():
    page = Mock()
    page.evaluate.side_effect = RuntimeError("Closed page")
    page.screenshot.side_effect = RuntimeError("Closed page")
    assessment = assess_render_quality(page)
    assert assessment.state == RenderQualityState.PARTIAL
    assert any("unavailable" in reason.lower() for reason in assessment.reasons)
