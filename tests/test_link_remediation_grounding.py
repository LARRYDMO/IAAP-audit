"""A suggested link repair must retain the observed destination and a grounded name."""

import json
import re
from html import unescape

import pytest

from a11y_audit.remediation.suggest import RemediationSuggestion, _specific_fix_advice
from a11y_audit.remediation.templates import (
    derive_accessible_link_name,
    generate_rule_fix,
    is_advice_compliant,
    sanitize_or_generate_fix,
)
from a11y_audit.report.action_guide import build_action_guide
from a11y_audit.report.builder import build_finding_presentation
from a11y_audit.report.catalogue import resolve_finding_fix


def _candidate(after: str) -> RemediationSuggestion:
    return RemediationSuggestion(
        root_cause="Link needs a name", recommended_change="Add a descriptive accessible name.",
        before_code="", after_code=after,
        implementation_instructions="Edit the owning component.",
        validation_criteria=["Inspect the name and destination."],
    )


@pytest.mark.parametrize("snippet", [
    '<a id="x" href="#">Link</a>', '<a id="x">Link</a>', '',
])
def test_unknown_destination_produces_manual_guidance_without_fake_replacement(snippet):
    fix = generate_rule_fix("link-name", "#x", snippet)
    assert fix.after_code == ""
    assert "review" in fix.recommended_change.lower()
    assert fix.before_code == snippet or not snippet


def test_missing_link_selector_is_explicit_in_guidance():
    fix = generate_rule_fix("link-name", "", "")
    assert fix.after_code == ""
    assert "the recorded link" in fix.recommended_change
    assert "''" not in fix.recommended_change


def test_grounded_link_fix_preserves_source_href_attributes_and_children():
    source = ('<a id="x" href="/accounts/annual-statement" target="_blank" '
              'data-item="17"><img src="/icon.svg" alt=""></a>')
    fix = generate_rule_fix("link-name", "#x", source)
    assert 'href="/accounts/annual-statement"' in fix.after_code
    assert 'target="_blank"' in fix.after_code and 'data-item="17"' in fix.after_code
    assert '<img src="/icon.svg" alt="">' in fix.after_code
    name = re.search(r'aria-label="([^"]+)"', fix.after_code)
    assert name and "Annual Statement" in unescape(name[1])


def test_empty_name_candidate_is_rejected_and_replaced_with_grounded_home_name():
    candidate = _candidate('<a href="/" aria-label="">Link</a>')
    assert is_advice_compliant("link-name", candidate)[0] is False
    fixed = sanitize_or_generate_fix(
        "link-name", "#home", '<a id="home" href="/"><img alt="" src="/logo.png"></a>',
        candidate_suggestion=candidate,
    )
    assert 'href="/"' in fixed.after_code
    assert 'aria-label="Home"' in fixed.after_code
    assert 'aria-label=""' not in fixed.after_code


def test_ungrounded_candidate_does_not_turn_unknown_destination_into_fake_report_link():
    candidate = _candidate('<a href="#" aria-label="Download annual report">Link</a>')
    fixed = sanitize_or_generate_fix(
        "link-name", "#unknown", '<a id="unknown" href="#">Link</a>',
        candidate_suggestion=candidate,
    )
    assert fixed.after_code == ""
    assert "manual review" in fixed.recommended_change


def test_candidate_cannot_change_the_observed_link_destination():
    candidate = _candidate('<a id="x" href="/payments" aria-label="Navigate to Contact Us"></a>')
    fixed = sanitize_or_generate_fix(
        "link-name", "#x", '<a id="x" href="/contact-us"><img src="i.svg" alt=""></a>',
        candidate_suggestion=candidate,
    )
    assert 'href="/contact-us"' in fixed.after_code
    assert "/payments" not in fixed.after_code


def test_even_reliable_flag_cannot_generate_an_empty_label(monkeypatch):
    monkeypatch.setattr(
        "a11y_audit.remediation.templates.derive_accessible_link_name", lambda *_args: ("", True),
    )
    fixed = generate_rule_fix("link-name", "#x", '<a id="x" href="/">Link</a>')
    assert fixed.after_code == ""
    assert "manual review" in fixed.recommended_change


def test_link_name_quotes_and_ampersands_remain_valid_html(monkeypatch):
    name = 'Research & "Design"'
    monkeypatch.setattr(
        "a11y_audit.remediation.templates.derive_accessible_link_name", lambda *_args: (name, True),
    )
    fixed = generate_rule_fix("link-name", "#x", '<a id="x" href="/research">Link</a>')
    attribute = re.search(r'aria-label="([^"]+)"', fixed.after_code)
    assert attribute and unescape(attribute[1]) == name
    assert 'href="/research"' in fixed.after_code


def test_aaa_candidate_cannot_lower_normal_text_to_aa_requirement():
    fixed = sanitize_or_generate_fix(
        "color-contrast-enhanced", "#text", '<p id="text">Actual text</p>',
        detail={"required_ratio": 7.0, "text_classification": "normal text"},
        candidate_suggestion=_candidate('<p id="text" style="color:#777">Actual text</p>'),
    )
    assert "at least 7:1" in fixed.recommended_change
    assert fixed.after_code == "" and "Update" not in fixed.implementation_instructions


def test_link_purpose_guidance_names_the_action_and_has_no_generic_update_fallback():
    fix = resolve_finding_fix({"rule_id": "link-button-clarity", "selector": "#more",
                               "remediation": "Manual fix required: Update links container"})
    assert "actual page or document title" in fix["specific"]
    assert "Update" not in fix["specific"]
    recommendation, after, instructions, _verify = _specific_fix_advice(
        "link-button-clarity", "#more", "2.4.4", {}, "HTML",
    )
    assert "actual page or document title" in recommendation
    assert after == "" and "Update" not in instructions


@pytest.mark.parametrize("href", [
    "javascript:location.href='tickets.html';", "location.href='news.html';",
    "Location.HREF='/home", "window.location = 'survey.html'", "location.assign('home')",
    "java&#x09;script:history.back()", "javascript:void(0)", "void(0)",
])
def test_script_link_cannot_supply_a_name_or_a_replacement(href: str) -> None:
    source = f'<a href="{href}">Visible text</a>'
    assert derive_accessible_link_name(source, "#go") == ("", False)
    fix = sanitize_or_generate_fix(
        "link-name", "#go", source,
        candidate_suggestion=_candidate('<a href="/" aria-label="Invented"></a>'),
    )
    assert fix.before_code == source and fix.after_code == ""
    assert "manual review" in fix.recommended_change
    assert "Location.href=" not in " ".join(fix.validation_criteria)
    assert resolve_finding_fix({"rule_id": "link-name", "dom_snippet": source})["after"] == ""


@pytest.mark.parametrize("rule", ["link-name", "keyboard-reachable"])
@pytest.mark.parametrize("href", ["news.html", "location.href='tickets.html';"])
def test_forced_blur_needs_removal_and_retest_without_stale_preview(rule: str, href: str) -> None:
    source = f'<a href="{href}" onfocus="this.blur();"><img src="nav.gif"></a>'
    preview = {
        "verification_scope": "browser_snapshot_preview", "source_applied": False,
        "status": "PASS", "verified_by_rescan": True, "details": "Old preview",
    }
    row = {
        "rule_id": rule, "selector": "#go", "dom_snippet": source,
        "remediation_verification": json.dumps(preview),
        "recommendation": "Old advice", "after_code": "Old code",
    }
    current = build_finding_presentation(dict(row))
    assert "blur()" in current["recommendation"]
    assert current["preview_verification"] is None
    assert "Review required" in current["remediation_verification"]
    assert current["after_code"] == ""
    location = build_action_guide({**row, "html": source})["locations"][0]
    assert location["source_html"] == source and location["source_change"] == ""
    assert "blur()" in " ".join(location["repair_steps"])
    assert "Shift+Tab" in " ".join(location["verification_steps"])
    preview["verification_scope"] = "live_target_rescan"
    row["remediation_verification"] = json.dumps(preview)
    assert build_finding_presentation(row)["rescan_observation"] == preview


@pytest.mark.parametrize("source", [
    '<select name="cc">', '<select onchange="location.href = this.value;">',
    '<select data-id="sample"><option id="child">One</option></select>',
])
def test_no_unpaired_for_or_invented_select_id(source: str) -> None:
    fix = generate_rule_fix("select-name", "select", source)
    assert "unique id" in fix.recommended_change
    assert "for attribute exactly matches" in fix.recommended_change
    assert "serviceSelection" not in repr(fix) and 'for="cc"' not in repr(fix)
    assert fix.before_code == source and not fix.after_code
    summary = resolve_finding_fix({"rule_id": "select-name", "dom_snippet": source})
    assert summary["specific"] == fix.recommended_change and not summary["after"]


def test_duplicate_link_advice_uses_distinct_public_destinations_or_requests_review() -> None:
    finding = {
        "rule_id": "duplicate-link-purpose",
        "dom_snippet": '<a href="tickets.html">Read More</a>',
        "finding_detail": {"destinations": [
            "https://example.org/tickets.html?token=private",
            "https://example.org/tickets.html#hidden",
            "https://example.org/survey.html",
        ]},
    }
    fix = resolve_finding_fix(finding)
    assert fix["specific"].count("tickets.html") == 1 and "survey.html" in fix["specific"]
    assert "private" not in fix["specific"] and "#hidden" not in fix["specific"]
    assert not fix["after"]
    finding["finding_detail"] = {"destinations": ["https://example.org/tickets.html"]}
    manual = resolve_finding_fix(finding)
    assert "confirm their distinct destinations" in manual["specific"]
    assert "tickets.html and tickets.html" not in manual["specific"]
