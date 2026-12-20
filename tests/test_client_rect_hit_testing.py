"""Wrapped inline targets retain own pixels without accepting gaps or real overlays."""

import base64
import io
from copy import deepcopy

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from a11y_audit.checks.contrast import qualify_contrast_target
from a11y_audit.evidence.capture import assess_target_capture
from a11y_audit.evidence.packet import capture_padded_screenshot_b64
from a11y_audit.remediation import colors
from a11y_audit.remediation.templates import generate_rule_fix, validate_rule_fix_in_playwright

MARKUP = '''<!doctype html><html lang="en"><title>Own wrapped target</title>
<body style="margin:40px"><div style="width:72px;font:700 13px/16px Arial;
background:#A9B8BF;color:#41545D"><b id="target">More City Parks</b></div></body></html>'''


@pytest.fixture
def page():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        surface = browser.new_page(viewport={"width": 800, "height": 600})
        surface.route("**/*", lambda route: route.abort())
        surface.set_content(MARKUP)
        yield surface
        browser.close()


def test_wrapped_target_owns_crop_and_qualified_colour_proposal(page, tmp_path):
    target = page.locator("#target")
    original = target.evaluate("el => el.outerHTML")
    fragments = target.evaluate("el => [...el.getClientRects()].map(r => r.toJSON())")
    assert len(fragments) == 2
    assessment = assess_target_capture(target)
    assert assessment["usable"] is True
    assert assessment["samples"] == 18 and assessment["blocked_samples"] == 0
    assert assessment["geometry"] == "client_rects" and assessment["client_rect_count"] == 2
    metadata = {}
    encoded = capture_padded_screenshot_b64(page, "#target", padding=0, capture_metadata=metadata)
    assert encoded and metadata["usable"] is True and metadata["status"] == "captured"
    assert metadata["samples"] == 18 and metadata["blocked_samples"] == 0
    data = base64.b64decode(encoded, validate=True)
    (tmp_path / "own-wrapped-target.png").write_bytes(data)
    page.screenshot(path=str(tmp_path / "own-context.png"))
    with Image.open(io.BytesIO(data)) as image:
        rgb = image.convert("RGB")
        assert 68 <= rgb.width <= 70 and 35 <= rgb.height <= 36
        pixels = list(rgb.getdata())
        assert pixels.count((169, 184, 191)) > 200
        assert pixels.count((65, 84, 93)) > 10
    detail = qualify_contrast_target(page, "#target")
    assert detail["fix_eligible"] is True
    assert detail["selector"] == "#target" and detail["html"] == original
    assert detail["hit_test"]["sampled"] == 18 and detail["hit_test"]["blocked"] == 0
    for rule, required in (("color-contrast", 4.5), ("color-contrast-enhanced", 7.0)):
        proposal = colors.contrast_color_proposal(rule, "#target", detail)
        assert proposal and proposal["selector"] == "#target"
        assert proposal["required_ratio"] == required
        assert colors.contrast_ratio(proposal["proposed_foreground"], "#A9B8BF") >= required
        assert proposal["source_applied"] is False
    assert target.evaluate("el => el.outerHTML") == original


@pytest.mark.parametrize("fragment", [0, 1])
def test_real_overlay_on_either_fragment_remains_unusable(page, fragment):
    page.locator("#target").evaluate('''(el, index) => {
      const r = el.getClientRects()[index], cover = document.createElement('div');
      cover.style.cssText = `position:fixed;z-index:9999;left:${r.left}px;top:${r.top}px;`
        + `width:${r.width}px;height:${r.height}px;background:black`;
      document.body.append(cover);
    }''', fragment)
    assessment = assess_target_capture(page.locator("#target"))
    assert assessment["usable"] is False and assessment["blocked_samples"] > 0
    assert assessment["samples"] == 18
    detail = qualify_contrast_target(page, "#target")
    assert detail["fix_eligible"] is False
    assert colors.contrast_color_proposal("color-contrast", "#target", detail) is None


@pytest.mark.parametrize("state", ["hidden", "ambiguous", "clipped"])
def test_hidden_ambiguous_and_clipped_targets_remain_unqualified(page, state):
    if state == "ambiguous":
        page.locator("#target").evaluate("el => el.after(el.cloneNode(true))")
    else:
        page.locator("#target").evaluate("(el, state) => {el.style.cssText = state === 'hidden'"
                                        " ? 'visibility:hidden' : 'position:relative;left:-45px'}",
                                        state)
    assessment = assess_target_capture(page.locator("#target"))
    assert assessment["usable"] is False
    detail = qualify_contrast_target(page, "#target")
    assert detail["fix_eligible"] is False
    assert colors.contrast_color_proposal("color-contrast", "#target", detail) is None


def test_fragment_limit_is_fail_closed_for_real_browser_geometry(page):
    page.locator("#target").evaluate("el => {el.parentElement.style.width='12px';"
                                    " el.textContent='a '.repeat(100)}")
    assert page.locator("#target").evaluate("el => el.getClientRects().length") > 64
    detail = qualify_contrast_target(page, "#target")
    assert detail["fix_eligible"] is False
    assert detail["hit_test"]["sampled"] == 0
    assert "64" in detail["measurement_limitation"]
    assert assess_target_capture(page.locator("#target"))["usable"] is False


def test_wrapped_target_preview_uses_all_fragment_measurements(page):
    detail = qualify_contrast_target(page, "#target")
    source = page.locator("#target").evaluate("el => el.outerHTML")
    fix = generate_rule_fix("color-contrast", "#target", source, detail)
    assert fix.after_code
    result = validate_rule_fix_in_playwright(page, "color-contrast", "#target", source, fix, detail)
    assert result["status"] == "PASS" and result["verified_by_rescan"] is True


@pytest.mark.parametrize(("hit", "complete"), [
    ({"sampled": 9}, True),
    ({"sampled": 9.0}, False),
    ({"sampled": True}, False),
    ({"sampled": 18}, False),
    ({"sampled": 18, "geometry": "client_rects", "client_rect_count": 2,
      "samples_per_rect": 9}, True),
    ({"sampled": 9, "geometry": "client_rects", "client_rect_count": 2,
      "samples_per_rect": 9}, False),
    ({"sampled": 18, "geometry": "client_rects", "client_rect_count": 2.0,
      "samples_per_rect": 9}, False),
    ({"sampled": 9, "geometry": "client_rects", "client_rect_count": True,
      "samples_per_rect": 9}, False),
    ({"sampled": 0, "geometry": "client_rects", "client_rect_count": 0,
      "samples_per_rect": 9}, False),
    ({"sampled": 585, "geometry": "client_rects", "client_rect_count": 65,
      "samples_per_rect": 9}, False),
    ({"sampled": 18, "geometry": "bounding_box", "client_rect_count": 2,
      "samples_per_rect": 9}, False),
    ({"sampled": 18, "geometry": "client_rects", "client_rect_count": 2,
      "samples_per_rect": 3}, False),
    ({"sampled": 18, "geometry": "client_rects", "client_rect_count": 2,
      "samples_per_rect": 9, "limitation": "Invalid geometry"}, False),
])
def test_forged_fragment_counts_cannot_authorize_a_colour_proposal(hit, complete):
    original = deepcopy(hit)
    assert colors.hit_test_samples_complete(hit) is complete
    detail = {"selector": "#own", "selector_match_count": 1, "visible": True,
              "fix_eligible": True, "background_kind": "SOLID", "hit_test": hit,
              "fg_color": "#999999", "bg_color": "#FFFFFF"}
    proposal = colors.contrast_color_proposal("color-contrast", "#own", detail)
    assert (proposal is not None) is complete
    assert hit == original
