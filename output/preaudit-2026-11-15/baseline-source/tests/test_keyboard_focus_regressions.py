"""Local rendered focus and obstruction regressions without application actions."""

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks.keyboard import (
    _FOCUS_BASELINE_SCRIPT,
    FOCUSABLE_SCRIPT,
    _focus_state,
    check_keyboard,
)


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 800, "height": 600}, service_workers="block")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    yield page
    context.close()


def focus_fixture(page, css="", body='<button id="target">Open menu</button>'):
    page.set_content('<style>button{outline:none;box-shadow:none;transition:none}'
                     f'{css}</style>{body}')
    page.evaluate(FOCUSABLE_SCRIPT)
    page.evaluate(_FOCUS_BASELINE_SCRIPT)
    page.keyboard.press("Tab")
    return _focus_state(page)


@pytest.mark.parametrize("css", [
    "button:focus{outline:4px solid transparent}",
    "button:focus{outline:4px solid rgba(0,0,255,0)}",
    "button:focus{outline:4px solid color(srgb 0 0 1 / 0)}",
    "button:focus{box-shadow:0 0 0 4px rgba(255,0,0,0)}",
    "button:focus{background:rgba(255,0,0,0)}button{background:transparent}",
])
def test_transparent_computed_changes_are_not_visible_indicators(page, css):
    state = focus_fixture(page, css)
    assert not state["visible"]
    assert state["focus_assessment"] == "missing"


@pytest.mark.parametrize("css", [
    "button:focus-visible{outline:3px solid blue}",
    "button:focus-visible{box-shadow:0 0 0 3px blue}",
    "button:focus-visible{border:3px solid blue}",
])
def test_nontransparent_painted_cues_are_observed(page, css):
    state = focus_fixture(page, css)
    assert state["visible"]
    assert state["focus_assessment"] == "visible"
    assert state["focus_comparisons"]


@pytest.mark.parametrize(("css", "body", "relation"), [
    (".group:focus-within{outline:3px solid blue}",
     '<div class="group"><button id="target">Open</button></div>', "ancestor"),
    ("button:focus span{outline:3px solid blue}",
     '<button id="target"><span>Open</span></button>', "descendant"),
    (".group:focus-within .indicator{outline:3px solid blue}",
     '<div class="group"><button id="target">Open</button>'
     '<span class="indicator">Selected</span></div>', "sibling_context"),
])
def test_focus_within_context_cues_are_observed(page, css, body, relation):
    state = focus_fixture(page, css, body)
    assert state["visible"]
    assert any(c["relation"] == relation and c["cue"] for c in state["focus_comparisons"])


def test_focus_pseudo_element_indicator_is_observed(page):
    state = focus_fixture(page, 'button{position:relative}button:focus::after{content:"";'
                          'position:absolute;inset:-5px;outline:2px solid blue}')
    assert state["visible"]
    assert any(c["pseudo"] == "after" and c["cue"] for c in state["focus_comparisons"])


def test_inspection_never_blurs_or_refocuses_application_control(page):
    page.set_content('<button id="target">Open</button>'
                     '<script>window.focusEvents=0;window.blurEvents=0;'
                     'target.onfocus=()=>focusEvents++;target.onblur=()=>blurEvents++;</script>')
    page.locator("#target").focus()
    state = _focus_state(page)
    assert state["focus_assessment"] == "uncertain"
    assert page.evaluate("window.focusEvents") == 1
    assert page.evaluate("window.blurEvents") == 0


def test_animated_focus_state_is_explicitly_uncertain(page):
    state = focus_fixture(page, 'button{transition:outline-color .2s}'
                          'button:focus{outline:3px solid blue}')
    assert state["focus_assessment"] == "uncertain"


def overlay_fixture(page, width, extra=""):
    return focus_fixture(
        page,
        'button{position:fixed;left:100px;top:100px;width:200px;height:50px}'
        f'#cover{{position:fixed;left:100px;top:100px;width:{width}px;height:50px;'
        f'background:#fff;z-index:10;{extra}}}',
        '<button id="target">Open menu</button><div id="cover"></div>',
    )


def test_99_percent_overlay_is_partial_and_not_entire_obstruction(page):
    state = overlay_fixture(page, 198)
    assert not state["obscured"]
    assert state["overlayInfo"]["obscuration_type"] == "partially_obscured"
    assert state["overlayInfo"]["overlap_percent"] == 99


def test_entire_opaque_rectangular_overlay_is_obstruction(page):
    state = overlay_fixture(page, 200)
    assert state["obscured"]
    assert state["overlayInfo"]["obscuration_type"] == "fully_obscured"


@pytest.mark.parametrize("extra", [
    "opacity:.5", "background:rgba(255,255,255,.5)", "border-radius:20px",
    "pointer-events:none",
])
def test_unsupported_full_overlay_appearance_is_review_not_failure(page, extra):
    state = overlay_fixture(page, 200, extra)
    assert not state["obscured"]
    assert state["obscuration_uncertain"]


def test_repeated_hrefs_and_names_keep_exact_unique_focus_selectors(page):
    page.set_content('<a href="#same">One</a><a href="#same">Two</a>'
                     '<input name="same"><input name="same">')
    controls = page.evaluate(FOCUSABLE_SCRIPT)
    assert len(controls) == 4
    assert all(page.locator(control["selector"]).count() == 1 for control in controls)
    assert len({control["selector"] for control in controls}) == 4


def test_missing_focus_indicator_has_bounded_before_after_evidence_without_activating(page):
    page.set_content('<style>button{outline:none!important;box-shadow:none!important}</style>'
                     '<form onsubmit="window.submitted=true;return false">'
                     '<button id="target">Submit</button></form>'
                     '<a href="https://must-not-navigate.invalid">Navigation</a>')
    results = check_keyboard(page)
    focus = next(r for r in results if r["rule_id"] == "focus-visible" and r["result"] == "FAIL")
    assert focus["selector"] == "#target"
    assert focus["detail"]["focus_state_screenshot_b64"]
    assert focus["detail"]["unfocused_state_screenshot_b64"]
    assert focus["detail"]["pixel_focus_comparison"]["available"]
    assert focus["detail"]["screenshot_comparison_limit"] == 3
    assert "AAA advisory" in focus["detail"]["aaa_focus_appearance"]
    assert page.url == "about:blank"
    assert not page.evaluate("Boolean(window.submitted)")


def test_nontransparent_outline_matching_background_cannot_get_false_pass(page):
    page.set_content('<style>body{background:white}button{outline:none;box-shadow:none}'
                     'button:focus{outline:4px solid white}</style>'
                     '<button id="target">Open menu</button>')
    focus = [r for r in check_keyboard(page) if r["rule_id"] == "focus-visible"]
    assert len(focus) == 1
    assert focus[0]["result"] == "NEEDS_REVIEW"
    assert focus[0]["detail"]["pixel_focus_comparison"]["available"]
    assert not focus[0]["detail"]["pixel_focus_comparison"]["changed_pixels"]


def test_unavailable_focus_screenshots_require_review(page, monkeypatch):
    import a11y_audit.checks.keyboard as keyboard

    page.set_content('<style>button{outline:none;box-shadow:none}</style>'
                     '<button>Open menu</button>')
    monkeypatch.setattr(keyboard, "_capture_focus_frame", lambda _page: None)
    focus = [r for r in check_keyboard(page) if r["rule_id"] == "focus-visible"]
    assert len(focus) == 1
    assert focus[0]["result"] == "NEEDS_REVIEW"


def test_focus_screenshot_sampling_limit_is_disclosed_and_not_generalized_to_unvisited_states(page):
    page.set_content('<style>button:focus{outline:3px solid blue}</style>'
                     + ''.join(f'<button id="b{i}">Open {i}</button>' for i in range(5)))
    focus = [r for r in check_keyboard(page) if r["rule_id"] == "focus-visible"]
    assert len(focus) == 1
    assert focus[0]["result"] == "NEEDS_REVIEW"
    assert focus[0]["detail"]["screenshot_comparison_limit"] == 3
    assert set(focus[0]["detail"]["elements"]) == {"#b3", "#b4"}


def test_partial_coverage_is_informational_in_aa_result(page):
    overlay_fixture(page, 198)
    result = next(r for r in check_keyboard(page) if r["rule_id"] == "focus-not-obscured")
    assert result["result"] == "PASS"
    assert result["detail"]["partial_overlays"]


def test_empty_page_cannot_get_focus_visibility_or_obstruction_pass(page):
    page.set_content("<p>No controls</p>")
    results = check_keyboard(page)
    relevant = [r for r in results if r["rule_id"] in {"focus-visible", "focus-not-obscured"}]
    assert len(relevant) == 2
    assert all(r["result"] == "NOT_APPLICABLE" for r in relevant)


def test_empty_frame_surface_gets_baseline_and_ignores_previous_outline_disappearing(page):
    page.set_content('<style>body{margin:0}.bar{height:58px;background:#111}'
                     'button{margin:12px 20px;height:34px;outline:none}'
                     'button:focus{outline:2px solid white;outline-offset:2px}'
                     'iframe{display:block;width:100%;height:400px;border:0}</style>'
                     '<div class="bar"><button>Back</button></div>'
                     '<iframe title="Empty document surface" srcdoc=""></iframe>')
    focusables = page.evaluate(FOCUSABLE_SCRIPT)
    assert [item["tag"] for item in focusables] == ["button", "iframe"]
    results = check_keyboard(page)
    failures = [r for r in results if r["rule_id"] == "focus-visible" and r["result"] == "FAIL"]
    assert len(failures) == 1
    assert page.locator(failures[0]["selector"]).evaluate("el => el.tagName") == "IFRAME"
    detail = failures[0]["detail"]
    assert detail["frame_focus_scope"] == "frame_surface"
    assert detail["pixel_focus_comparison"]["available"]
    assert detail["pixel_focus_comparison"]["excluded_previous_focus_bounds"]
    assert detail["pixel_focus_comparison"]["changed_pixels"] == 0


def test_focus_inside_populated_frame_does_not_blame_its_outer_boundary(page):
    page.set_content('<button>Before</button><iframe title="Child controls" '
                     'srcdoc="<button style=\'outline:3px solid blue\'>Inside</button>"></iframe>')
    results = check_keyboard(page)
    frame_results = [r for r in results if r["rule_id"] == "focus-visible"
                     and r.get("selector") and
                     page.locator(r["selector"]).evaluate("el => el.tagName") == "IFRAME"]
    assert frame_results
    assert all(r["result"] == "NEEDS_REVIEW" for r in frame_results)
