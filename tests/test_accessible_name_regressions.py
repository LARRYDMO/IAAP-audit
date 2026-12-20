"""Local browser regressions for shared names and evidence attribution."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import CDPSession, Page, sync_playwright

from a11y_audit.checks.accessible_name import evaluate_with_names
from a11y_audit.checks.extended import check_forms_and_input_assistance
from a11y_audit.checks.semantic import (
    check_alt_text_quality,
    check_color_alone,
    check_label_in_name,
    check_link_button_clarity,
)


@pytest.fixture(scope="module")
def local_browser():
    """Launch the installed local runtime, never an external website."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(local_browser):
    context = local_browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    yield page
    context.close()


def inspect_name(page, html):
    page.set_content(html)
    return evaluate_with_names(page, """() => {
      const el = document.querySelector('#target');
      return {selector: a11ySelector(el), nameInfo: a11yName(el)};
    }""")


@pytest.mark.parametrize(("html", "expected"), [
    ('<input id="target" aria-label="Email address for newsletter">',
     "Email address for newsletter"),
    ('<label for="target">Email address</label><input id="target">', "Email address"),
    ('<label>Email address<input id="target"></label>', "Email address"),
    ('<label for="target">First</label><label for="target">Second</label>'
     '<input id="target">', "First Second"),
    ('<span id="name" hidden>Hidden reference</span>'
     '<button id="target" aria-labelledby="name" aria-label="Lower priority">Visible</button>',
     "Hidden reference"),
    ('<span id="one">First</span><span id="two">Second</span>'
     '<button id="target" aria-labelledby="one two">Ignored</button>', "First Second"),
    ('<button id="target"><img alt="Save"><img alt="document"></button>', "Save document"),
    ('<a id="target" href="#"><svg><title>Search</title></svg></a>', "Search"),
    ('<button id="target"><span style="display:none">Wrong</span>Save</button>', "Save"),
    ('<button id="target"><span style="position:absolute;clip-path:inset(50%)">Save</span>'
     '</button>', "Save"),
    ('<input id="target" type="submit" value="Send message">', "Send message"),
    ('<input id="target" type="reset">', "Reset"),
    ('<input id="target" type="image" alt="Search">', "Search"),
    ('<input id="target" title="Search documents">', "Search documents"),
    ('<input id="target" placeholder="Search documents">', "Search documents"),
    ('<div id="target" role="button"><img alt="Open menu"></div>', "Open menu"),
])
def test_shared_names_confirmed_by_browser(page, html, expected):
    item = inspect_name(page, html)
    assert item["accessibleName"] == expected
    assert item["nameInfo"]["source"] == "browser_ax"


@pytest.mark.parametrize(("reference", "expected_diagnostic", "browser_name"), [
    ("missing", "invalid_name_reference:missing", "Save"),
    ("", "empty_aria_labelledby", "Save"),
    ("name name", "duplicate_name_reference", "Save Save"),
])
def test_bad_idrefs_are_diagnostics_even_with_usable_fallback(
    page, reference, expected_diagnostic, browser_name,
):
    item = inspect_name(page, '<span id="name">Save</span>'
                        f'<button id="target" aria-labelledby="{reference}" aria-label="Save">'
                        '</button>')
    assert item["accessibleName"] == browser_name
    assert expected_diagnostic in item["nameInfo"]["problems"]


def test_empty_valid_reference_does_not_invent_name_from_attribute_presence(page):
    item = inspect_name(page, '<span id="empty"></span>'
                        '<button id="target" aria-labelledby="empty"></button>')
    assert item["accessibleName"] == ""
    results = check_link_button_clarity(page)
    assert any(r["result"] == "FAIL" and r["selector"] == "#target" for r in results)


def test_unresolved_idref_with_fallback_is_reviewed_instead_of_false_pass(page):
    page.set_content('<a id="link" href="#" aria-labelledby="missing" aria-label="Search"></a>')
    results = check_link_button_clarity(page)
    assert len(results) == 1
    assert results[0]["result"] == "NEEDS_REVIEW"
    assert results[0]["detail"]["name_diagnostics"] == ["invalid_name_reference:missing"]


def test_duplicate_ids_and_self_reference_are_kept_as_diagnostics(page):
    item = inspect_name(page, '<span id="name">Save</span><span id="name">Other</span>'
                        '<button id="target" aria-labelledby="target name" '
                        'aria-label="Save"></button>')
    assert "duplicate_reference_id:name" in item["nameInfo"]["problems"]
    assert "self_name_reference" in item["nameInfo"]["problems"]


def test_nested_interactive_controls_are_separate_structure_review(page):
    page.set_content('<a id="outer" href="#">Open <button>Menu</button></a>')
    reviews = [r for r in check_link_button_clarity(page) if r["result"] == "NEEDS_REVIEW"]
    assert len(reviews) == 1
    assert reviews[0]["detail"]["name_category"] == "nested_interactive"


def test_duplicate_preexisting_name_indices_do_not_create_ambiguous_selectors(page):
    page.set_content('<button data-a11y-name-index="0"></button>'
                     '<div><button data-a11y-name-index="0"></button></div>')
    failures = [r for r in check_link_button_clarity(page) if r["result"] == "FAIL"]
    assert len(failures) == 2
    assert failures[0]["selector"] != failures[1]["selector"]
    assert all(page.locator(r["selector"]).count() == 1 for r in failures)


@pytest.mark.parametrize("supports_partial", [True, False])
def test_single_evidence_lookup_reads_fresh_target_and_parent(
    page: Page, monkeypatch: pytest.MonkeyPatch, supports_partial: bool,
) -> None:
    """Small lookups use browser AX names without stale names after label changes."""
    calls: list[str] = []
    original = CDPSession.send

    def observe(session: CDPSession, method: str, params: Any = None) -> Any:
        calls.append(method)
        if method == "Accessibility.getPartialAXTree" and not supports_partial:
            raise RuntimeError("Unsupported CDP method")
        return original(session, method, params)

    monkeypatch.setattr(CDPSession, "send", observe)
    page.set_content('<button aria-label="Play"><img id="icon" alt="Start"></button>')
    expression = """() => {
        const el = document.querySelector('#icon');
        return {nameInfo: a11yName(el), parentNameInfo: a11yName(el.parentElement)};
    }"""
    for name, parent in [("Start", "Play"), ("Stop", "Pause")]:
        page.evaluate("""([name, parent]) => {
            document.querySelector('#icon').alt = name;
            document.querySelector('button').setAttribute('aria-label', parent);
        }""", [name, parent])
        item = evaluate_with_names(page, expression)
        assert (item["accessibleName"], item["parentAccessibleName"]) == (name, parent)
        assert item["nameInfo"]["source"] == item["parentNameInfo"]["source"] == "browser_ax"
    assert "Accessibility.getPartialAXTree" in calls
    assert calls.count("Accessibility.getFullAXTree") == (0 if supports_partial else 2)


def test_dom_fallback_is_explicit_and_keeps_invalid_reference_diagnostics():
    page = MagicMock()
    page.evaluate.return_value = {
        "nameInfo": {"name": "Save", "method": "aria-label", "source": "dom_fallback",
                     "nodeKey": "0", "problems": ["invalid_name_reference:missing"],
                     "fallbackLimitations": "DOM approximation"},
    }
    page.context.new_cdp_session.side_effect = RuntimeError("No CDP")
    item = evaluate_with_names(page, "() => { return {}; }")
    assert item["accessibleName"] == "Save"
    assert item["nameInfo"]["source"] == "dom_fallback"
    assert item["nameInfo"]["problems"] == ["invalid_name_reference:missing"]


@pytest.mark.parametrize("name_attribute", [
    'aria-label="Home"', 'aria-labelledby="home"',
])
def test_named_interactive_parent_prevents_empty_alt_false_failure(page, name_attribute):
    page.set_content(f'<span id="home" hidden>Home</span><a href="#" {name_attribute}>'
                     '<img alt="" width="20" height="20"></a>')
    assert all(r["result"] != "FAIL" for r in check_alt_text_quality(page))
    assert all(r["result"] != "FAIL" for r in check_link_button_clarity(page))


def test_unnamed_interactive_image_records_same_missing_name_root_cause(page):
    page.set_content('<a id="control" href="#"><img alt="" width="20" height="20"></a>')
    images = [r for r in check_alt_text_quality(page) if r["result"] == "FAIL"]
    controls = [r for r in check_link_button_clarity(page) if r["result"] == "FAIL"]
    assert len(images) == len(controls) == 1
    assert images[0]["detail"]["parent_accessible_name"] == ""
    assert images[0]["detail"]["interactive_parent_selector"] == "#control"
    assert images[0]["detail"]["root_cause_mechanism"] == "missing_control_name"
    assert controls[0]["detail"]["root_cause_mechanism"] == "missing_control_name"


def test_form_evidence_targets_actual_unlabelled_control_after_named_newsletter(page):
    page.set_content('<form><input aria-label="Email address for newsletter">'
                     '<div><input data-expected="unlabelled"></div></form>')
    results = check_forms_and_input_assistance(page)
    label_results = [r for r in results if r["criterion"] == "3.3.2"]
    failures = [r for r in label_results if r["result"] == "FAIL"]
    assert len(failures) == 1
    assert page.locator(failures[0]["selector"]).get_attribute("data-expected") == "unlabelled"
    assert 'data-expected="unlabelled"' in failures[0]["detail"]["html"]
    named = [r for r in label_results if r["detail"]["accessible_name"]]
    assert len(named) == 1
    assert named[0]["result"] == "NEEDS_REVIEW"
    assert named[0]["detail"]["accessible_name"] == "Email address for newsletter"


@pytest.mark.parametrize("attribute", [
    'placeholder="Email"', 'title="Email"', 'aria-label="Email"',
])
def test_programmatic_name_alone_does_not_prove_visible_instructions(page, attribute):
    page.set_content(f'<input id="email" {attribute}>')
    labels = [r for r in check_forms_and_input_assistance(page) if r["criterion"] == "3.3.2"]
    assert len(labels) == 1
    assert labels[0]["result"] == "NEEDS_REVIEW"
    assert labels[0]["detail"]["accessible_name"] == "Email"


def test_visible_native_label_pass_is_scoped_and_label_in_name_uses_shared_name(page):
    page.set_content('<label for="email">Email</label>'
                     '<input id="email" aria-label="Newsletter signup">')
    labels = [r for r in check_forms_and_input_assistance(page) if r["criterion"] == "3.3.2"]
    assert labels[0]["result"] == "PASS"
    mismatch = [r for r in check_label_in_name(page) if r["result"] == "FAIL"]
    assert len(mismatch) == 1
    assert mismatch[0]["selector"] == "#email"


@pytest.mark.parametrize("control", [
    '<select id="target" aria-label="Choose service">'
    '<option>Wealth Management</option><option>Family Office</option></select>',
    '<textarea id="target" aria-label="Your message">A current draft value</textarea>',
    '<input id="target" aria-label="Your name" value="Current entered value">',
])
def test_native_value_text_is_not_invented_as_visible_label(page, control):
    item = inspect_name(page, control)
    assert item["nameInfo"]["visibleText"] == ""
    assert item["nameInfo"]["visibleLabel"] == ""
    results = check_label_in_name(page)
    assert [row["result"] for row in results] == ["NOT_APPLICABLE"]
    assert not any("Ensure aria-label includes" in str(row["detail"]) for row in results)


@pytest.mark.parametrize("wrapping", [False, True])
def test_select_visible_label_excludes_every_option_from_2_5_3_advice(page, wrapping):
    select = ('<select id="target" aria-label="Choose one">'
              '<option>Wealth Management</option><option>Family Office</option></select>')
    html = f'<label>Service{select}</label>' if wrapping else (
        f'<label for="target">Service</label>{select}'
    )
    item = inspect_name(page, html)
    assert item["nameInfo"]["visibleLabel"] == "Service"
    failures = [row for row in check_label_in_name(page) if row["result"] == "FAIL"]
    assert len(failures) == 1
    detail = failures[0]["detail"]
    assert detail["visible_label"] == "Service"
    assert "Ensure aria-label includes 'Service'" in detail["reproduction_steps"]
    assert "Wealth Management" not in detail["description"]
    assert "Family Office" not in detail["reproduction_steps"]


def test_labelled_select_compares_label_to_name_not_selected_option(page):
    page.set_content('<label for="target">Service</label>'
                     '<select id="target" aria-label="Choose a service">'
                     '<option>Wealth Management</option><option>Family Office</option></select>')
    assert [row["result"] for row in check_label_in_name(page)] == ["PASS"]


def test_legend_is_recorded_as_instructions_without_inventing_option_labels(page):
    item = inspect_name(page, '<fieldset><legend>Choose service</legend>'
                        '<select id="target" aria-label="Service">'
                        '<option>Wealth Management</option></select></fieldset>')
    assert item["nameInfo"]["visibleInstructions"] == "Choose service"
    assert item["nameInfo"]["visibleLabel"] == ""
    assert item["nameInfo"]["visibleText"] == ""


def test_visually_hidden_name_does_not_prove_visible_form_instructions(page):
    page.set_content('<label for="target" style="position:absolute;clip-path:inset(50%)">'
                     'Email</label><input id="target">')
    labels = [row for row in check_forms_and_input_assistance(page)
              if row["criterion"] == "3.3.2"]
    assert len(labels) == 1
    assert labels[0]["detail"]["accessible_name"] == "Email"
    assert labels[0]["result"] == "NEEDS_REVIEW"
    assert labels[0]["detail"]["visible_label"] == ""


def test_supplemental_hidden_button_text_is_not_required_in_visible_label(page):
    page.set_content('<button aria-label="Save"><span>Save</span>'
                     '<span style="position:absolute;clip-path:inset(50%)">your changes</span>'
                     '</button>')
    assert [row["result"] for row in check_label_in_name(page)] == ["PASS"]


@pytest.mark.parametrize("visible_text", [
    '<span aria-hidden="true">Save</span>',
    '<span style="clip-path:inset(0 round 4px)">Save</span>',
    '<span style="color:transparent"><span style="color:black">Save</span></span>',
])
def test_visible_label_is_preserved_despite_ax_hiding_or_nonempty_paint_clip(page, visible_text):
    page.set_content(f'<button aria-label="Store">{visible_text}</button>')
    failures = [row for row in check_label_in_name(page) if row["result"] == "FAIL"]
    assert len(failures) == 1
    assert failures[0]["detail"]["visible_text"] == "Save"


def test_image_only_named_links_and_repeated_descriptive_links_are_not_missing_names(page):
    page.set_content('<a href="#a"><img alt="Search documents"></a>'
                     '<a href="#b" aria-label="Search documents"><img alt=""></a>')
    results = check_link_button_clarity(page)
    assert not any(r["result"] == "FAIL" for r in results)


def test_native_action_input_names_are_checked_in_collector(page):
    page.set_content('<input id="save" type="button" value="Save document">'
                     '<input type="submit"><input type="reset">'
                     '<input type="image" alt="Search">')
    results = check_link_button_clarity(page)
    assert len(results) == 1
    assert results[0]["result"] == "PASS"
    observations = results[0]["detail"]["name_observations"]
    assert len(observations) == 4
    assert {item["accessible_name"] for item in observations} == {
        "Save document", "Submit", "Reset", "Search",
    }


def test_unnamed_native_input_button_is_correctly_attributed_to_4_1_2(page):
    page.set_content('<input type="submit"><div><input id="missing" type="button" value=""></div>')
    failures = [r for r in check_link_button_clarity(page) if r["result"] == "FAIL"]
    assert len(failures) == 1
    assert failures[0]["rule_id"] == "button-name"
    assert failures[0]["criterion"] == "4.1.2"
    assert failures[0]["selector"] == "#missing"


def test_link_descendant_underline_is_rendered_non_color_cue(page):
    page.set_content('<style>a {text-decoration:none;color:#123456}</style>'
                     '<p>Read the <a href="#"><u>privacy policy</u></a> for details.</p>')
    results = check_color_alone(page)
    assert [r["result"] for r in results] == ["PASS"]


def test_original_neo_link_only_underline_wrapper_is_not_color_alone(page):
    # Exact recorded sentence/markup from the original Neo rendered HTML,
    # before its separately isolated remediation preview.
    page.set_content(
        '<style>p{color:black}a{color:inherit;text-decoration:none}</style>'
        '<p>In case of any queries regarding our services, please write to '
        '<u><a href="mailto:info.transwealth@neowealthpartners.com" '
        'data-a11y-name-index="6" data-a11y-findex="11">'
        'info.transwealth@neowealthpartners.com</a></u> <br><br></p>'
    )
    target = page.locator('a[data-a11y-name-index="6"]')
    original = target.evaluate("el => el.outerHTML")
    assert target.evaluate("el => getComputedStyle(el).textDecorationLine") == "none"
    assert target.evaluate(
        "el => getComputedStyle(el.parentElement).textDecorationLine"
    ) == "underline"
    assert [r["result"] for r in check_color_alone(page)] == ["PASS"]
    assert target.evaluate("el => el.outerHTML") == original


@pytest.mark.parametrize(("markup", "expected"), [
    ('<span style="text-decoration:underline"><span><a id="target" href="#">'
     'privacy policy</a></span></span>', "PASS"),
    ('<a id="target" href="#" style="text-decoration:underline">privacy policy</a>', "PASS"),
    ('<u>Other text <a id="target" href="#">privacy policy</a></u>', "FAIL"),
    ('<u style="text-decoration-color:transparent"><a id="target" href="#">'
     'privacy policy</a></u>', "FAIL"),
    ('<u style="text-decoration-thickness:0px"><a id="target" href="#">'
     'privacy policy</a></u>', "FAIL"),
    ('<u><a id="target" href="#" style="display:inline-block">privacy policy</a></u>', "FAIL"),
    ('<a id="target" href="#" style="text-decoration:underline;'
     'text-decoration-color:transparent">privacy policy</a>', "FAIL"),
    ('<a id="target" href="#"><u style="text-decoration-color:transparent">'
     'privacy policy</u></a>', "FAIL"),
])
def test_link_underline_cue_requires_visible_link_specific_decoration(page, markup, expected):
    page.set_content('<style>p{color:black}a{color:inherit;text-decoration:none}</style>'
                     f'<p>Surrounding text {markup} more text.</p>')
    assert [r["result"] for r in check_color_alone(page)] == [expected]


def test_shared_paragraph_underline_does_not_distinguish_its_link(page):
    page.set_content('<style>p{color:black;text-decoration:underline}'
                     'a{color:inherit;text-decoration:none}</style>'
                     '<p>Surrounding text <a href="#">privacy policy</a> more text.</p>')
    assert [r["result"] for r in check_color_alone(page)] == ["FAIL"]


def test_partial_descendant_underline_does_not_overclaim_entire_link_distinction(page):
    page.set_content('<style>a {text-decoration:none;color:#111}</style>'
                     '<p style="color:#111">Read the <a href="#"><u>privacy</u> policy</a>.</p>')
    assert [r["result"] for r in check_color_alone(page)] == ["NEEDS_REVIEW"]


def test_hover_and_keyboard_focus_cues_are_checked_without_dispatching_handlers(page):
    page.set_content('<style>p{color:#000}a{color:#888;text-decoration:none}'
                     'a:hover,a:focus{ text-decoration:underline }</style>'
                     '<input id="prior"><p>Read our <a id="policy" href="#">privacy policy</a>.</p>'
                     '<script>window.events=0;document.querySelector("a").onfocus=()=>events++;</script>')
    page.locator("#prior").focus()
    results = check_color_alone(page)
    assert [r["result"] for r in results] == ["PASS"]
    assert page.evaluate("document.activeElement.id") == "prior"
    assert page.evaluate("window.events") == 0
    assert not page.locator("#policy").evaluate(
        "el => el.matches(':hover') || el.matches(':focus')"
    )


def test_hover_only_cue_retains_review_for_missing_keyboard_focus_evidence(page):
    page.set_content('<style>p{color:#000}a{color:#888;text-decoration:none}'
                     'a:hover{text-decoration:underline}a:focus{outline:none}</style>'
                     '<p>Read our <a href="#">privacy policy</a>.</p>')
    reviews = [r for r in check_color_alone(page) if r["result"] == "NEEDS_REVIEW"]
    assert len(reviews) == 1
    evidence = reviews[0]["detail"]["rendered_link_evidence"]
    assert evidence["interactionCheckComplete"]
    assert evidence["hoverHasNonColorCue"]
    assert not evidence["focusHasNonColorCue"]
