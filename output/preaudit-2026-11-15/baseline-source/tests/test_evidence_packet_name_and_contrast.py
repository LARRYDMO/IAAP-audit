"""Packet facts use the same names and conservative contrast policy as checks."""

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks.contrast import check_contextual_contrast
from a11y_audit.evidence.packet import (
    build_evidence_packet,
    calculate_contrast_ratio,
    finding_to_evidence_packet,
)


@pytest.fixture(scope="module")
def local_browser():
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


@pytest.mark.parametrize(("control", "expected_name"), [
    ('<select id="target"><option>Choose service</option>'
     '<option>Wealth Management</option><option>Family Office</option></select>', ""),
    ('<label for="target">Service</label><select id="target">'
     '<option>Wealth Management</option><option>Family Office</option></select>', "Service"),
    ('<label for="target">Email</label><input id="target" aria-label="Newsletter email">',
     "Newsletter email"),
    ('<span id="name" hidden>Search documents</span>'
     '<button id="target" aria-labelledby="name">Visible alternative</button>', "Search documents"),
    ('<input id="target" value="Entered value">', ""),
    ('<button id="target"><img alt="Save"><img alt="document"></button>', "Save document"),
])
def test_packet_uses_shared_browser_name_instead_of_value_or_option_text(
    page, control, expected_name,
):
    page.set_content(f'<main style="background:white">{control}</main>')
    packet = build_evidence_packet(page, "F1", "4.1.2", "select-name", "#target")
    assert packet.computed.accessible_name == expected_name
    assert packet.ancestor_chain
    assert packet.target_html
    if "Wealth Management" in control:
        assert "Wealth Management" in packet.surrounding_text
        assert "Wealth Management" not in packet.computed.accessible_name


def test_packet_parent_name_uses_labelledby_precedence_over_aria_label(page):
    page.set_content('<span id="parent-name" hidden>Home</span>'
                     '<a href="#" aria-labelledby="parent-name" aria-label="Wrong priority">'
                     '<img id="target" alt="" width="40" height="40"></a>')
    packet = build_evidence_packet(page, "F1", "1.1.1", "alt-text-quality", "#target")
    assert packet.computed.accessible_name == ""
    assert packet.computed.parent_link_button_name == "Home"


@pytest.mark.parametrize("markup", [
    '<p id="target" style="color:rgba(255,255,255,.05);background:black">DO GOOD</p>',
    '<p id="target" style="color:black;background:rgba(255,255,255,.5)">Text</p>',
    '<p id="target" style="color:white;background:linear-gradient(black,white)">Text</p>',
    '<p id="target" style="color:black">Unknown canvas</p>',
    '<div style="opacity:.2"><p id="target" '
    'style="color:black;background:white">Text</p></div>',
    '<div style="filter:opacity(.2)"><p id="target" '
    'style="color:black;background:white">Text</p></div>',
    '<div style="mix-blend-mode:multiply"><p id="target" '
    'style="color:black;background:white">Text</p></div>',
])
def test_uncertain_compositing_never_becomes_fabricated_packet_contrast(page, markup):
    page.set_content(markup)
    packet = build_evidence_packet(page, "F1", "1.4.3", "color-contrast", "#target")
    assert packet.computed.contrast_ratio is None
    target = next(result for result in check_contextual_contrast(page)
                  if result.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["contrast_ratio"] is None


@pytest.mark.parametrize("markup", [
    '<p id="target" style="color:black;background:white">Text</p>',
    '<div style="background:white"><p id="target" '
    'style="color:black;background:transparent">Text</p></div>',
    '<div style="background:linear-gradient(black,white)"><p id="target" '
    'style="color:black;background:white">Text</p></div>',
])
def test_text_packet_contrast_uses_established_background_not_parent_text_color(page, markup):
    page.set_content(markup)
    packet = build_evidence_packet(page, "F1", "1.4.3", "color-contrast", "#target")
    assert packet.computed.parent_text_color == "rgb(0, 0, 0)"
    assert packet.computed.contrast_ratio == pytest.approx(21)


def test_link_distinction_ratio_stays_relative_to_surrounding_text(page):
    page.set_content('<p style="color:black;background:white">Read '
                     '<a id="target" href="#" style="color:black;text-decoration:none">policy</a>'
                     ' for details</p>')
    packet = build_evidence_packet(page, "F1", "1.4.1", "color-alone", "#target")
    assert packet.computed.contrast_ratio == pytest.approx(1)


@pytest.mark.parametrize("foreground", [
    "rgba(255,255,255,.05)", "rgb(255 255 255 / 5%)", "#ffffff0d",
])
def test_color_helper_does_not_discard_alpha(foreground):
    assert calculate_contrast_ratio(foreground, "#000000") is None


def test_packet_contrast_is_not_rounded_up_at_aa_threshold(page):
    page.set_content('<p id="target" style="color:#777;background:white">Text</p>')
    packet = build_evidence_packet(page, "F1", "1.4.3", "color-contrast", "#target")
    assert 4.47 < packet.computed.contrast_ratio < 4.49


def test_reconstructed_text_packet_does_not_use_parent_text_as_background():
    packet = finding_to_evidence_packet({
        "id": "F1", "rule_id": "color-contrast", "wcag_criterion": "1.4.3",
        "dom_snippet": '<p style="color:white">Text</p>',
        "detail": {"computed": {"color": "rgb(255,255,255)",
                                "parent_text_color": "rgb(0,0,0)"}},
    })
    assert packet.computed.contrast_ratio is None


@pytest.mark.parametrize("long_attribute", [False, True])
def test_packet_truncation_preserves_attribute_boundary_and_marks_evidence_excerpt(
    page, long_attribute,
):
    description = "attribute>content-" * 45 if long_attribute else "Short description"
    options = "".join(f'<option value="{i}">Service {i}</option>' for i in range(30))
    original = f'<select id="target" data-description="{description}">{options}</select>'
    page.set_content(original)
    packet = build_evidence_packet(page, "F1", "4.1.2", "select-name", "#target")
    assert "Evidence excerpt: truncated at a tag boundary; not replacement markup." in (
        packet.target_html
    )
    excerpt = packet.target_html.split("\n<!-- Evidence excerpt:", 1)[0]
    assert excerpt.endswith(">")
    assert page.evaluate("""html => {
      const container = document.createElement('div');
      container.innerHTML = html;
      return container.querySelector('select')?.getAttribute('data-description');
    }""", excerpt) == description
    assert "Service 29" not in excerpt
    # The exact original DOM remains available as a separate saved-page artifact;
    # the bounded packet explicitly describes itself as an excerpt, not a fix.
    assert page.locator("#target option").count() == 30
