"""Exact repair colors require recorded measurements and honest verification state."""

import json
import math
import re
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.remediation.aaa import aaa_remediation
from a11y_audit.remediation.colors import (
    contrast_color_proposal,
    contrast_ratio,
    contrast_requirement,
    contrast_threshold_basis,
    parse_color,
    solve_hue_preserving_contrast,
)
from a11y_audit.remediation.templates import (
    compute_contrast_fix,
    generate_rule_fix,
    regenerate_scan_remediations,
    sanitize_or_generate_fix,
    validate_rule_fix_in_playwright,
)


def _facts(**overrides):
    return {
        "selector": "#actual", "selector_match_count": 1, "visible": True,
        "fix_eligible": True, "background_kind": "SOLID",
        "fg_color": "#777777", "bg_color": "#FFFFFF",
        "hit_test": {"sampled": 9, "blocked": 0, "outside_viewport": 0},
        "text_classification": "normal text", "required_ratio": 4.5,
        **overrides,
    }


@pytest.mark.parametrize("value", [
    "rgb(1,2,3) trailing", "xrgb(1,2,3)", "rgba(1,2,3,0.5) broken",
    "rgba(1,2,3,2)", "rgba(1,2,3,-1)", "rgba(1,2,3,1.2.3)",
    "rgb(999,0,0)", "##ffffff", "#1234", "transparent", "currentColor",
])
def test_partial_or_translucent_css_is_never_an_opaque_measurement(value):
    assert parse_color(value) is None


@pytest.mark.parametrize("value,expected", [
    ("#123f", (17, 34, 51)), ("rgba(1,2,3,1)", (1, 2, 3)),
    ("rgb(1, 2, 3)", (1, 2, 3)), ("rgba(1,2,3,100%)", (1, 2, 3)),
])
def test_complete_opaque_css_values_retain_actual_channels(value, expected):
    assert parse_color(value) == expected


def test_solver_checks_both_directions_for_midtone_background():
    result = solve_hue_preserving_contrast("#888888", "#888888", 4.5)
    assert result is not None
    color, ratio = result
    assert contrast_ratio(color, "#888888") == ratio >= 4.5
    assert parse_color(color)[0] < 136
    assert contrast_ratio("white", "#888888") < 4.5


@pytest.mark.parametrize("required", [3.0, 4.5, 7.0, 20.0])
def test_solver_output_passes_after_quantization_or_reports_impossibility(required):
    palette = ["#777777", "#888888", "#ffffff", "#000000", "#0080ff", "#ff8000",
               "#85b34c", "#aa00ff", "#fefefe", "#010101"]
    for foreground in palette:
        for background in palette:
            result = solve_hue_preserving_contrast(foreground, background, required)
            possible = max(contrast_ratio("black", background),
                           contrast_ratio("white", background)) >= required
            assert (result is not None) == possible
            if result:
                color, ratio = result
                assert re.fullmatch(r"#[0-9A-F]{6}", color)
                assert ratio == contrast_ratio(color, background) >= required


@pytest.mark.parametrize("required,margin", [(math.nan, 0), (7, math.inf), (22, 0)])
def test_invalid_or_unachievable_solver_targets_are_not_reported_passing(required, margin):
    assert solve_hue_preserving_contrast("gray", "white", required, margin) is None


@pytest.mark.parametrize("rule,classification,required", [
    ("color-contrast", "normal text", 4.5), ("color-contrast", "large text", 3.0),
    ("color-contrast-enhanced", "normal text", 7.0),
    ("color-contrast-enhanced", "large text", 4.5),
])
def test_qualified_proposal_records_actual_pair_threshold_and_unverified_state(
    rule, classification, required,
):
    detail = _facts(fg_color="#aaaaaa", text_classification=classification)
    proposal = contrast_color_proposal(rule, "#actual", detail)
    assert proposal is not None
    assert proposal["selector"] == "#actual"
    assert proposal["current_foreground"] == "#AAAAAA"
    assert proposal["current_background"] == "#FFFFFF"
    assert proposal["required_ratio"] == required
    assert proposal["achieved_ratio"] == contrast_ratio(
        proposal["proposed_foreground"], "white",
    ) >= required + 0.5
    assert proposal["verification_status"] == "UNVERIFIED"
    assert proposal["source_applied"] is False
    assert detail["fg_color"] == "#aaaaaa"


@pytest.mark.parametrize("overrides", [
    {"visible": False}, {"fix_eligible": False}, {"selector_match_count": 2},
    {"background_kind": "GRADIENT"}, {"fg_color": "rgba(0,0,0,0.5)"},
    {"bg_color": None}, {"selector_supported": False},
    {"hit_test": {"sampled": 8}}, {"hit_test": {"sampled": 9, "blocked": 1}},
    {"hit_test": {"sampled": 9, "outside_viewport": 1}},
    {"screenshot_capture": {"blocked_samples": 1}},
    {"measurement_limitation": "Blended pixels"}, {"selector": "#other"},
])
def test_missing_or_ambiguous_measurement_suppresses_exact_colors(overrides):
    detail = _facts(**overrides)
    assert contrast_color_proposal("color-contrast-enhanced", "#actual", detail) is None
    fix = generate_rule_fix("color-contrast-enhanced", "#actual", "<p>Text</p>", detail)
    assert fix.after_code == ""
    assert "7:1" in fix.recommended_change


def test_unknown_background_never_uses_an_invented_dark_fallback():
    assert compute_contrast_fix("transparent", "white") is None
    assert contrast_color_proposal("color-contrast", "#actual", _facts(bg_color="unknown")) is None


def test_extra_margin_does_not_hide_a_valid_threshold_color():
    proposal = contrast_color_proposal("color-contrast", "#actual", _facts(bg_color="#777777"))
    assert proposal is not None
    assert 4.5 <= proposal["achieved_ratio"] < 5.0
    assert proposal["safety_margin_met"] is False
    assert "extra contrast margin is unavailable" in generate_rule_fix(
        "color-contrast", "#actual", "<p>Text</p>", _facts(bg_color="#777777"),
    ).recommended_change
    assert contrast_color_proposal(
        "color-contrast-enhanced", "#actual", _facts(bg_color="#777777"),
    ) is None  # Neither black nor white can meet 7:1 against this fixed background.


def test_aaa_normal_classification_cannot_inherit_stale_aa_or_large_flags():
    assert contrast_requirement("color-contrast-enhanced", _facts(is_large_text=True)) == 7


@pytest.mark.parametrize("rule,legacy_ratio,required", [
    ("color-contrast", 3.0, 4.5), ("color-contrast-enhanced", 4.5, 7.0),
])
def test_unknown_font_size_cannot_inherit_a_lower_legacy_threshold(rule, legacy_ratio, required):
    detail = _facts(required_ratio=legacy_ratio)
    detail.pop("text_classification")
    assert contrast_requirement(rule, detail) == required
    assert contrast_threshold_basis(detail) == "conservative_normal_text_unknown_size"
    proposal = contrast_color_proposal(rule, "#actual", detail)
    assert proposal["required_ratio"] == required
    assert proposal["threshold_basis"] == "conservative_normal_text_unknown_size"


@pytest.mark.parametrize("size,weight,large,basis", [
    ("24px", "400", True, "recorded_font_size_and_weight"),
    ("14pt", "700", True, "recorded_font_size_and_weight"),
    ("18px", "bold", False, "recorded_font_size_and_weight"),
    ("18pt (24px)", "normal", True, "recorded_font_size_and_weight"),
    ("24px", "bolder", False, "conservative_normal_text_unknown_size"),
    ("2em", "700", False, "conservative_normal_text_unknown_size"),
    ("24px", "", False, "conservative_normal_text_unknown_size"),
])
def test_actual_recorded_font_facts_establish_text_size_without_guessing(
    size, weight, large, basis,
):
    detail = {"font_size": size, "font_weight": weight, "required_ratio": 4.5}
    assert contrast_requirement("color-contrast-enhanced", detail) == (4.5 if large else 7.0)
    assert contrast_requirement("color-contrast", detail) == (3.0 if large else 4.5)
    assert contrast_threshold_basis(detail) == basis


def test_unmeasured_nontext_property_is_not_assumed_to_be_text_color():
    assert contrast_color_proposal("non-text-contrast", "#actual", _facts()) is None
    fix = generate_rule_fix("non-text-contrast", "#actual", "<button>Next</button>", _facts())
    assert fix.after_code == ""
    assert "3:1" in fix.recommended_change
    assert "responsible" in fix.implementation_instructions


def test_aaa_target_guidance_quotes_only_recorded_dimensions():
    guide = aaa_remediation("target-size-enhanced", "#actual", {
        "target_measurements": {"width": 32, "height": 28},
    })
    assert "32 by 28 CSS pixels" in guide["specific"]
    assert "44 by 44" in guide["specific"]
    assert "Spacing alone is not" in guide["specific"]
    assert "nan" not in aaa_remediation("target-size-enhanced", "#actual", {
        "target_measurements": {"width": math.nan, "height": 28},
    })["specific"]


@pytest.mark.parametrize("large,required", [(False, 7.0), (True, 4.5)])
def test_real_browser_aaa_color_suggestion_and_recheck_use_enhanced_threshold(large, required):
    from a11y_audit.checks.contrast import qualify_contrast_target

    snippet = (f'<p id="actual" style="color:#999;background:white;'
               f'font-size:{32 if large else 16}px">Preserve this exact text</p>')
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(snippet)
            detail = qualify_contrast_target(page, "#actual")
            # Qualifier's AA threshold must not downgrade the AAA request.
            assert detail["required_ratio"] == (3 if large else 4.5)
            fix = generate_rule_fix("color-contrast-enhanced", "#actual", snippet, detail)
            assert f"at least {required:g}:1" in fix.recommended_change
            assert fix.before_code == snippet and "Preserve this exact text" not in fix.after_code
            assert "unverified" in fix.recommended_change
            result = validate_rule_fix_in_playwright(
                page, "color-contrast-enhanced", "#actual", snippet, fix, detail,
            )
            assert result["status"] == "PASS"
            assert result["recheck_ratio"] >= required
            assert result["source_applied"] is False
            assert page.locator("#actual").inner_text() == "Preserve this exact text"
            # Deterministic facts also override an arbitrary supplied model proposal.
            bad = fix.model_copy(update={"after_code": "#actual {color:#999999}"})
            actual = sanitize_or_generate_fix(
                "color-contrast-enhanced", "#actual", snippet, detail,
                candidate_suggestion=bad,
            )
            assert actual.after_code == fix.after_code
        finally:
            browser.close()


def test_color_facts_are_persisted_separately_from_source_verification(tmp_path: Path):
    conn = init_db(tmp_path / "proposals.db")
    try:
        url = "https://example.invalid/recorded"
        scan_id = repo.create_scan(conn, [url], {"contrast_safety_margin": 0.5}, str(tmp_path))
        page_id = repo.create_page(conn, scan_id, url)
        check_id = repo.add_check_result(
            conn, page_id, "color-contrast-enhanced", "FAIL", detail=json.dumps(_facts()),
        )
        finding_id = repo.add_finding(
            conn, fingerprint="exact-color", title="Enhanced contrast", check_result_id=check_id,
            rule_id="color-contrast-enhanced", selector="#actual",
            dom_snippet='<p id="actual">Recorded text</p>', wcag_criterion="1.4.6",
            affected_urls=json.dumps([url]),
        )
        result = regenerate_scan_remediations(conn, scan_id, validate_with_playwright=False)[0]
        saved = conn.execute(
            "SELECT remediation_verification,after_code FROM findings WHERE id=?", (finding_id,),
        ).fetchone()
        verification = json.loads(saved[0])
        assert verification["verified_by_rescan"] is False
        assert verification["source_applied"] is False
        proposal = verification["contrast_proposal"]
        assert proposal == result["contrast_proposal"]
        assert proposal["verification_status"] == "UNVERIFIED"
        assert proposal["proposed_foreground"] in saved[1]
        assert proposal["required_ratio"] == 7.0
        assert proposal["achieved_ratio"] >= 7.5
    finally:
        conn.close()
