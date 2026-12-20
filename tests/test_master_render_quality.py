"""Readable low-density pages and failed render inspections remain distinct."""

from io import BytesIO
from unittest.mock import Mock, call

import pytest
from PIL import Image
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

@pytest.mark.parametrize("failure", [TimeoutError("missed frame"), b"broken PNG"])
def test_render_inspection_recovers_one_lost_frame(failure: Exception | bytes) -> None:
    """A valid second frame can establish the short page was inspected."""
    frame = BytesIO()
    with Image.new("RGB", (32, 32), "white") as image:
        image.save(frame, format="PNG")
    page = Mock()
    page.evaluate.return_value = {"textLength": 10}
    page.screenshot.side_effect = [failure, frame.getvalue()]
    assessment = assess_render_quality(page)
    assert assessment.state == RenderQualityState.OK
    assert assessment.pixels_inspected
    assert page.screenshot.call_args_list == [call(timeout=5_000)] * 2


def test_render_inspection_never_promotes_two_missing_frames() -> None:
    """Readable text cannot replace an unsuccessful pixel inspection."""
    page = Mock()
    page.evaluate.return_value = {"textLength": 10}
    page.screenshot.side_effect = [b"bad", TimeoutError("unavailable")]
    assessment = assess_render_quality(page)
    assert assessment.state == RenderQualityState.PARTIAL
    assert not assessment.pixels_inspected
    assert page.screenshot.call_count == 2


def test_valid_blank_frame_is_not_retried() -> None:
    """A real observation is final even if a later frame might look different."""
    frame = BytesIO()
    with Image.new("RGB", (32, 32), "white") as image:
        image.save(frame, format="PNG")
    page = Mock()
    page.evaluate.return_value = {"textLength": 0}
    page.screenshot.return_value = frame.getvalue()
    assert assess_render_quality(page).state == RenderQualityState.BLANK
    page.screenshot.assert_called_once_with(timeout=5_000)
