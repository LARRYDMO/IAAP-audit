"""Scan294 regressions: complete capture accounting and evidenced contrast advice."""

import base64
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from a11y_audit.db.models import init_db
from a11y_audit.evidence.inventory import (
    CAPTURE_STATES,
    image_inventory_summary,
    record_page_image_inventory,
)
from a11y_audit.remediation.colors import contrast_ratio, parse_color
from a11y_audit.remediation.templates import generate_rule_fix


def test_all_image_items_have_one_outcome_and_failed_attempts_survive(tmp_path: Path) -> None:
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans(id,urls) VALUES(1,'https://example.com')")
    conn.execute("INSERT INTO pages(id,scan_id,url) VALUES(1,1,'https://example.com')")
    image = Image.new("RGB", (20, 20), "white")
    image.putpixel((2, 2), (0, 0, 0))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    crop = base64.b64encode(buffer.getvalue()).decode()
    for index, pixels, reason in (
        (0, True, None),
        (1, False, "blank crop"),
        (2, False, "capture timed out"),
    ):
        conn.execute(
            "INSERT INTO check_results(page_id,rule_id,result,detail) VALUES(1,?,?,?)",
            (
                "images-of-text",
                "NEEDS_REVIEW",
                json.dumps(
                    {
                        "stable_locator": f"#image{index}",
                        "pixels_captured": pixels,
                        "capture_failure_reason": reason,
                        "screenshot_crop_b64": crop if pixels else None,
                    }
                ),
            ),
        )

    class Page:
        url = "https://example.com"

        def evaluate(self, script: str) -> list[dict]:
            return [
                {
                    "selector": f"#image{i}",
                    "source": "https://example.com/a.png",
                    "hidden": i == 3,
                    "image_type": "css-background" if i == 4 else "img",
                }
                for i in range(6)
            ]

    record_page_image_inventory(Page(), conn, 1, 1, tmp_path)
    result = image_inventory_summary(conn, 1)
    assert result is not None
    assert result["total"] == 6
    assert result["status_counts"] == dict.fromkeys(CAPTURE_STATES, 1)
    assert sum(result["status_counts"].values()) == result["total"]
    assert result["items"][1]["attempts"][0]["failure_reason"] == "blank crop"
    assert (tmp_path / result["items"][0]["screenshot_location"]).is_file()
    record_page_image_inventory(Page(), conn, 1, 1, tmp_path)
    assert image_inventory_summary(conn, 1)["total"] == 6


@pytest.mark.parametrize("colour", ["#zzzzzz", "rgba(0,0,0,0.5)", "#ffffff80", "rgb(999,0,0)"])
def test_unknown_or_translucent_colours_are_not_assumed_opaque(colour: str) -> None:
    assert parse_color(colour) is None


def test_contrast_uses_unrounded_luminance_for_threshold_decisions() -> None:
    assert contrast_ratio("#777777", "white") == pytest.approx(4.478089453577214)


def test_contrast_fix_has_configurable_margin_and_never_invents_background() -> None:
    import re

    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.contrast import qualify_contrast_target

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            snippet = '<p id="text" style="color:#777;background:white">Text</p>'
            page.set_content(snippet)
            detail = qualify_contrast_target(page, "#text")
            detail["contrast_safety_margin"] = 0.75
            fix = generate_rule_fix("color-contrast", "#text", snippet, detail)
            colour = re.search(r"color:\s*(#[0-9A-Fa-f]{6})", fix.after_code)
            assert colour is not None
            assert contrast_ratio(colour.group(1), "white") >= 5.25
        finally:
            browser.close()
    unknown = generate_rule_fix("color-contrast", "#text", '<p id="text">Text</p>', {})
    assert unknown.after_code == ""
    assert "measurement" in unknown.recommended_change
