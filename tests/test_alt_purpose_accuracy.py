"""Image guidance must not invent interaction or present unchanged source as a fix."""
import json
from pathlib import Path

import pytest

from a11y_audit.decision.severity_rubric import describe_actual_defect
from a11y_audit.remediation.suggest import _specific_fix_advice
from a11y_audit.remediation.templates import (
    derive_image_purpose_with_reliability,
    generate_rule_fix,
    sanitize_or_generate_fix,
    validate_rule_fix_in_playwright,
)
from a11y_audit.report.action_guide import build_action_guide
from a11y_audit.report.builder import build_finding_presentation, export_jira_csv
from a11y_audit.report.catalogue import resolve_finding_fix
from a11y_audit.report.issue_log import _finding_record


def test_plain_informative_image_is_not_described_as_an_interactive_control():
    description = describe_actual_defect(
        "image-alt", "#teaser", '<img id="teaser" src="teaser_right2.jpg">', {}
    )
    assert "lacks an 'alt' attribute entirely" in description
    assert "Interactive control" not in description
    assert "destination unannounced" not in description


def test_ambiguous_image_has_purpose_guidance_without_a_false_source_repair():
    original = '<img id="teaser" src="teaser_right2.jpg" width="150" height="154">'
    fix = generate_rule_fix("image-alt", "#teaser", original, {})
    assert fix.before_code == original
    assert fix.after_code == ""
    assert "informative image" in fix.recommended_change
    assert "functional image" in fix.recommended_change
    assert 'alt=""' in fix.recommended_change
    assert "no exact alternative text is proposed" in fix.recommended_change
    assert "2.4.4" not in fix.recommended_change
    assert "Interactive image" not in fix.root_cause
    assert fix.validation_criteria


def test_missing_source_never_generates_a_placeholder_alternative():
    fix = generate_rule_fix("image-alt", "#unknown-image", "", {})
    assert fix.after_code == ""
    assert "Specify accessible name" not in fix.after_code
    assert "purpose" in fix.recommended_change


def test_named_parent_control_still_has_a_concrete_decorative_image_proposal():
    original = '<a href="/news" aria-label="City news"><img src="news.png"></a>'
    fix = generate_rule_fix("image-alt", "#news-image", original, {})
    assert fix.after_code and fix.after_code != original
    assert 'alt=""' in fix.after_code
    assert 'href="/news"' in fix.after_code
    assert 'aria-label="City news"' in fix.after_code


@pytest.mark.parametrize("source", [
    '<img src="./img/top_logo_next_start.gif" width="22px" height="86px">',
    '<img src="./img/top_logo_next_end.gif" width="24px" height="86px">',
    '<img class="brand-logo" src="/facebook-menu-close-search-play.png">',
    '<img id="menu" src="navbar.svg" data-alt="Home" data-href="mailto:test@site.com">',
    '<a href="/"><img src="logo.svg"></a>',
    '<a href="/welcome"><img src="logo.svg"></a>',
    '<a href="https://x.com/login"><img src="x.svg"></a>',
    '<a href="https://linkedin.com.example.org/company/test/"><img src="in.svg"></a>',
    '<a href="https://youtube.com/watch?v=123"><img src="social-logo.svg"></a>',
    '<a href="mailto:test@site.com"></a><img src="mail.svg">',
    '<a href="tel:555" aria-label="Call"></a><img src="phone.svg">',
    '<button><img src="play.svg"><img src="pause.svg">Pause</button>',
    '<a href="/news"><span hidden>News</span><img src="news.svg"></a>',
    '<button data-aria-label="Play"><img src="play.svg"></button>',
    '<a href="mailto:a@example.org" href="/"><img src="mail.svg"></a>',
])
def test_filenames_and_unrelated_links_never_establish_an_image_action(source: str) -> None:
    selector, url = "#menu.logo", "https://www.w3.org/WAI/demos/bad/before/home.html"
    assert derive_image_purpose_with_reliability(source, selector, url) == ("", False)
    for rule in ("image-alt", "alt-text-quality"):
        fix = generate_rule_fix(rule, selector, source, {}, page_url=url)
        assert fix.before_code == source
        assert fix.after_code == ""
        assert "no exact alternative text is proposed" in fix.recommended_change
        assert "alt attribute equals" not in " ".join(fix.validation_criteria)
        assert not _specific_fix_advice(rule, selector, "1.1.1", {}, "HTML", source)[1]
        candidate = fix.model_copy(update={
            "after_code": '<img src="..." alt="W3 home">',
            "recommended_change": "Use W3 home",
            "validation_criteria": ["Verify W3 home"],
        })
        sanitized = sanitize_or_generate_fix(rule, selector, source, candidate_suggestion=candidate)
        assert sanitized == fix


@pytest.mark.parametrize("href, purpose", [
    ("mailto:info@example.org?subject=Test", "Email info@example.org"),
    ("tel:+1-800-555-0199", "Call +1-800-555-0199"),
    ("https://youtube.com/@example", "YouTube channel @example"),
])
def test_link_action_preserves_observed_source_and_needs_semantic_review(
    href: str, purpose: str,
) -> None:
    original = f'<a href="{href}"><img src="icon.gif" data-alt="old" alt=""></a>'
    fix = generate_rule_fix("image-alt", "a img", original)
    assert f'alt="{purpose}"' in fix.after_code
    assert f'href="{href}"' in fix.after_code
    assert 'src="icon.gif"' in fix.after_code and 'data-alt="old"' in fix.after_code
    assert "alt attribute equals" not in " ".join(fix.validation_criteria)
    assert "our " not in fix.recommended_change

    class SingleTarget:
        def locator(self, _selector: str) -> "SingleTarget":
            return self

        def count(self) -> int:
            return 1

    preview = validate_rule_fix_in_playwright(SingleTarget(), "image-alt", "a img", original, fix)
    assert not preview["verified_by_rescan"] and not preview["applied_patch"]


def test_already_named_image_control_never_discards_independent_content() -> None:
    source = '<button aria-label="Open"><img src="status.gif" alt="3 pending"></button>'
    fix = generate_rule_fix("alt-text-quality", "button img", source)
    assert not fix.after_code
    assert "If it adds information" in fix.recommended_change
    observed = describe_actual_defect("image-alt", "img", '<img data-alt="logo" src="logo.png">')
    assert "lacks an 'alt' attribute entirely" in observed


def test_saved_image_suggestions_are_refreshed_without_rewriting_evidence(tmp_path: Path) -> None:
    source = '<img src="./img/top_logo_next_end.gif" width="24px" height="86px">'
    stale = "Brand home link image leaves primary home navigation link unannounced"
    row = {
        "id": 13, "public_id": "A11Y-6e75cb30cf", "rule_id": "image-alt",
        "selector": 'img[src$="top_logo_next_end.gif"]', "wcag_criterion": "1.1.1",
        "dom_snippet": source, "url": "https://www.w3.org/", "status": "OPEN",
        "recommendation": "Set alt to W3 home", "title": stale, "description": stale,
        "observed_condition": stale, "after_code": '<img src="..." alt="W3 home">',
        "remediation_verification": json.dumps({
            "source_applied": False, "details": "Alt set to W3 home", "status": "PASS",
            "verified_by_rescan": True, "applied_patch": "W3 home",
        }),
        "occurrences": [{
            "selector": 'img[src$="top_logo_next_end.gif"]', "rule_id": "image-alt",
            "html": source, "page_url": "https://www.w3.org/", "recommendation": "W3 home",
            "observed_condition": stale,
        }],
    }
    stored = json.dumps(row)
    item = build_finding_presentation(dict(row))
    issue = _finding_record(row)
    guide = build_action_guide(row)
    item["fix"] = resolve_finding_fix(row)
    csv = export_jira_csv([item], tmp_path / "image.csv")
    assert json.dumps(row) == stored
    assert item["before_code"] == source
    assert not item["after_code"] and not item["preview_verification"]
    assert not item["fix"]["after"] and not guide["source_change"]
    assert issue["browser_preview"]["status"] != "PASS"
    assert "lacks an 'alt' attribute entirely" in item["description"]
    for projection in (item, issue, guide, csv.read_text(encoding="utf8")):
        rendered = json.dumps(projection)
        assert "W3 home" not in rendered
        assert "Brand home link" not in rendered
        assert "primary home navigation" not in rendered
