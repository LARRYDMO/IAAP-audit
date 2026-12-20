"""Rendered local fixtures for text contrast uncertainty and exact thresholds."""

import pytest
from PIL import Image
from playwright.sync_api import Page, sync_playwright

from a11y_audit.checks.contrast import (
    CONTEXT_SCRIPT,
    _background_measurement,
    check_contextual_contrast,
)
from a11y_audit.checks.semantic import check_color_alone
from a11y_audit.remediation.colors import contrast_ratio, relative_luminance


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    yield page
    context.close()


@pytest.mark.parametrize("ancestor_style", [
    "opacity:.2", "filter:opacity(.2)", "mix-blend-mode:multiply",
])
def test_outer_compositing_prevents_false_pass_with_opaque_inner_background(page, ancestor_style):
    page.set_content(f'<body style="background:white"><div style="{ancestor_style}">'
                     '<p id="target" style="color:black;background:white">Text to measure</p>'
                     '</div></body>')
    results = check_contextual_contrast(page)
    target = [r for r in results if r.get("selector") == "#target"]
    assert len(target) == 1
    assert target[0]["result"] == "NEEDS_REVIEW"
    assert target[0]["detail"]["contrast_ratio"] is None
    assert target[0]["detail"]["candidate"]["measurement_limitation"]


def test_low_contrast_direct_text_is_retained_alongside_good_descendant_text(page):
    page.set_content('<p id="target" style="color:#aaa;background:#fff">Dim direct words '
                     '<span style="color:#000">Good descendant words</span></p>')
    failures = [r for r in check_contextual_contrast(page) if r["result"] == "NEEDS_REVIEW"]
    assert failures
    assert any("Dim direct words" in r["detail"]["candidate"]["text"] for r in failures)


@pytest.mark.parametrize("body", [
    '<button disabled style="color:#aaa;background:white">Inactive control</button>',
    '<fieldset disabled><button style="color:#aaa;background:white">Inactive control</button>'
    '</fieldset>',
])
def test_natively_disabled_components_are_exempt_from_text_contrast_failure(page, body):
    page.set_content(body)
    assert not any(r["result"] == "FAIL" for r in check_contextual_contrast(page))


@pytest.mark.parametrize(("font_size", "weight", "color", "expected", "threshold"), [
    ("16px", "400", "#777", "NEEDS_REVIEW", 4.5),
    ("16px", "400", "#767676", "PASS", 4.5),
    ("24px", "400", "#888", "PASS", 3),
    ("23.9px", "400", "#888", "NEEDS_REVIEW", 4.5),
    ("18.6667px", "700", "#888", "PASS", 3),
    ("18.5px", "700", "#888", "NEEDS_REVIEW", 4.5),
    ("18.6667px", "600", "#888", "NEEDS_REVIEW", 4.5),
])
def test_measured_thresholds_do_not_round_4_478_up_to_pass(
    page, font_size, weight, color, expected, threshold,
):
    page.set_content(f'<p id="target" style="color:{color};background:#fff;'
                     f'font-size:{font_size};font-weight:{weight}">Text to measure</p>')
    results = check_contextual_contrast(page)
    if expected == "PASS":
        assert all(r["result"] == "PASS" for r in results)
    else:
        target = next(r for r in results if r.get("selector") == "#target")
        assert target["result"] == "NEEDS_REVIEW"
        assert target["detail"]["required_ratio"] == threshold
        assert target["detail"]["contrast_ratio"] < threshold
        if color == "#777":
            assert 4.47 < target["detail"]["contrast_ratio"] < 4.49


def test_translucent_foreground_requires_rendered_measurement(page):
    page.set_content('<p id="target" style="color:rgba(0,0,0,.5);background:#fff">'
                     'Translucent text</p>')
    target = next(r for r in check_contextual_contrast(page) if r.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["contrast_ratio"] is None


def test_transparent_inner_background_can_use_confirmed_opaque_ancestor(page):
    page.set_content('<div style="background:white"><p id="target" '
                     'style="color:black;background:transparent">Black on white</p></div>')
    assert all(r["result"] == "PASS" for r in check_contextual_contrast(page))


def test_no_known_opaque_background_does_not_invent_white(page):
    page.set_content('<p id="target" style="color:#777;background:transparent">Unknown canvas</p>')
    target = next(r for r in check_contextual_contrast(page) if r.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["contrast_ratio"] is None


def test_gradient_background_is_review_without_fabricated_ratio(page):
    page.set_content('<p id="target" style="color:white;'
                     'background:linear-gradient(black,white)">Text over gradient</p>')
    target = next(r for r in check_contextual_contrast(page) if r.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["contrast_ratio"] is None


def test_opaque_inner_background_hides_outer_gradient_for_text_contrast(page):
    page.set_content('<div style="background:linear-gradient(black,white)">'
                     '<p id="target" style="color:black;background:white">Black on white</p></div>')
    assert all(r["result"] == "PASS" for r in check_contextual_contrast(page))


def test_exact_rgb_counts_and_contrast_extremes_across_tile_boundaries() -> None:
    """Include repeated pixels and preserve both sides of the glyph threshold."""
    foreground = (100, 100, 100)
    original = [(164, 36, 100), (35, 100, 100), (100, 165, 100), (0, 0, 0), (255, 255, 255)]
    pixels = [original[i % len(original)] for i in range(257 * 259)]
    rgb = Image.new("RGB", (257, 259))
    rgb.putdata(pixels)
    result = _background_measurement(rgb, foreground)
    expected = [p for p in pixels if max(abs(p[i] - foreground[i]) for i in range(3)) > 64]
    assert result["sample_count"] == len(expected)
    colors = set(expected)
    ratios = [contrast_ratio(foreground, c) for c in colors]
    assert result["min"] == min(map(relative_luminance, colors))
    assert result["max"] == max(map(relative_luminance, colors))
    assert result["best_case_ratio"] == max(ratios)
    assert result["worst_case_ratio"] == min(ratios)
    masked = Image.new("RGB", (512, 4), color=(164, 36, 100))
    assert _background_measurement(masked, foreground)["status"] == "unavailable"


def test_media_snapshot_keeps_last_visible_overlay_and_excludes_own_child(page: Page) -> None:
    """Keep the same positioned media attribution for nested and overlapping backgrounds."""
    page.set_content(
        "<style>body{margin:0}canvas,video,picture{position:absolute;inset:0;"
        "width:300px;height:40px}</style>"
        '<section><canvas></canvas><p id="target">Visible text</p></section>'
        '<video></video><picture hidden></picture>'
        '<p id="second" style="margin-top:100px;position:relative">Text<canvas></canvas></p>'
    )
    results = {c["selector"]: c for c in page.evaluate(CONTEXT_SCRIPT)}
    assert results["#target"]["background_kind"] == "IMAGE"
    assert results["#target"]["backgroundImage"] == "video"
    assert results["#second"]["background_kind"] != "IMAGE"


def test_interaction_probes_only_run_for_qualifying_links(
    page: Page, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Transient cues only affect links which already have 3:1 text contrast."""
    calls: list[str] = []

    def probe(_page: Page, selector: str) -> dict[str, bool]:
        calls.append(selector)
        return {"hoverHasNonColorCue": True, "focusHasNonColorCue": False}

    monkeypatch.setattr("a11y_audit.checks.semantic.inspect_link_interaction_cues", probe)
    page.set_content(
        '<style>p{color:#000}a{color:#000;text-decoration:none}</style>'
        '<p>See <a id="same" href="#">same</a>, '
        '<a id="low" href="#" style="color:#111">low</a> and '
        '<a id="high" href="#" style="color:#999">high</a></p>'
    )
    rows = check_color_alone(page)
    assert calls == ["#high"]
    assert {row["selector"]: row["result"] for row in rows} == {
        "#same": "FAIL", "#low": "FAIL", "#high": "NEEDS_REVIEW",
    }
