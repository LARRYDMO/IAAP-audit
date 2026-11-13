"""A unique selector and unchanged URL alone do not establish target continuity."""

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.decision.lifecycle import has_unique_live_target
from a11y_audit.evidence.packet import build_evidence_packet


@pytest.mark.parametrize(
    "selector", ["button:nth-child(2)", "a:first-child", '[data-a11y-contrast-index="0"]']
)
def test_positional_selector_cannot_automatically_verify_a_source_repair(selector):
    assert not has_unique_live_target(
        {
            "selector": selector,
            "selector_match_count": 1,
            "validation_scope": "live_page",
        },
        selector,
    )


def test_replaced_unique_target_during_capture_does_not_publish_pixels():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content(
                '<button id="target" style="margin:60px;width:120px;height:40px">Original</button>'
            )
            original = page.screenshot
            changed = False

            def replace_then_capture(*args, **kwargs):
                nonlocal changed
                if not changed:
                    page.locator("#target").evaluate(
                        "el => {const other=el.cloneNode(true); "
                        "other.textContent='Unrelated'; el.replaceWith(other)}"
                    )
                    changed = True
                return original(*args, **kwargs)

            page.screenshot = replace_then_capture
            packet = build_evidence_packet(page, "fixture", "4.1.2", "button-name", "#target")
            assert changed
            assert packet.screenshot_crop_b64 is None
            assert packet.screenshot_capture["reason_code"] == "target_state_changed"
        finally:
            browser.close()


def test_input_capture_preserves_markup_and_qualified_pixels():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content('<main><input id="target" aria-label="Newsletter email"></main>')
            packet = build_evidence_packet(page, "fixture", "4.1.2", "input-name", "#target")
            assert packet.computed.accessible_name == "Newsletter email"
            assert packet.screenshot_crop_b64
            assert packet.screenshot_capture["status"] == "captured"
            assert page.locator("#target").get_attribute("style") is None
        finally:
            browser.close()


def test_real_label_change_during_capture_still_rejects_the_packet():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.set_content('<button id="target" aria-label="Original">Action</button>')
            screenshot = page.screenshot

            def mutate_then_capture(*args, **kwargs):
                page.locator("#target").evaluate("el => el.setAttribute('aria-label','Changed')")
                return screenshot(*args, **kwargs)

            page.screenshot = mutate_then_capture
            packet = build_evidence_packet(page, "fixture", "4.1.2", "button-name", "#target")
            assert packet.screenshot_crop_b64 is None
            assert packet.screenshot_capture["reason_code"] == "target_state_changed"
        finally:
            browser.close()
