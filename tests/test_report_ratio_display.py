"""Table and exact-colour prose must present the same qualified contrast ratio."""

import json
import math
import re
from copy import deepcopy
from html import unescape
from pathlib import Path

import pytest
from jinja2 import Environment

from a11y_audit.remediation.colors import contrast_ratio, format_contrast_ratio
from a11y_audit.remediation.templates import generate_rule_fix
from a11y_audit.report import action_guide
from a11y_audit.report.builder import build_finding_presentation
from a11y_audit.report.catalogue import resolve_finding_fix


def _finding(**detail_overrides):
    detail = {
        "fg_color": "#41545D",
        "bg_color": "#A9B8BF",
        "contrast_ratio": contrast_ratio("#41545D", "#A9B8BF"),
        "text_classification": "normal text",
        "selector_match_count": 1,
        "visible": True,
        "fix_eligible": True,
        "background_kind": "SOLID",
        "hit_test": {"sampled": 9, "blocked": 0, "outside_viewport": 0},
        **detail_overrides,
    }
    return {
        "root_cause_id": "A11Y-contrast-owned-target",
        "title": "Recorded text contrast is below the enhanced threshold",
        "rule_id": "color-contrast-enhanced",
        "priority": "P2",
        "severity": "MEDIUM",
        "occurrence_count": 1,
        "in_scope": True,
        "url": "https://public.example/tickets",
        "selector": "#adult",
        "html": '<font id="adult" color="#41545D">ADULT</font>',
        "description": "The recorded text colour needs a measured contrast repair.",
        "detail": detail,
        "fix": {},
        "rubric_factors": {},
        "ai_distribution": {},
        "occurrences": [],
    }


def _render(finding, guide):
    source = (
        Path(action_guide.__file__).with_name("templates") / "report_readable.html"
    ).read_text(encoding="utf-8")
    # Execute the actual production macros, including their own escaping and guards.
    macros = source[
        source.index("{% macro image_caption(f, location, image) %}"):
        source.index("{% macro review_task(item) %}")
    ]
    return Environment(autoescape=True).from_string(
        macros + "{{ finding_card(f) }}"
    ).render(
        f=finding,
        readable_report={
            "action_guides": {finding["root_cause_id"]: guide},
            "locations": {},
        },
    )


def _proposal_paragraph(rendered):
    match = re.search(r"<p><strong>Exact colour proposal:</strong>(.*?)</p>", rendered, re.S)
    assert match is not None
    return unescape(re.sub(r"<[^>]+>", "", match[1]))


def test_qualified_proposal_reuses_the_canonical_floored_ratio_in_real_template():
    finding = _finding()
    before = deepcopy(finding)
    guide = action_guide.build_action_guide(finding)
    location = guide["locations"][0]
    values = location["contrast"]
    ratio_row = location["measurements"][0]
    assert ratio_row["label"] == "Text contrast"
    assert values["recommended_foreground"] == "#1E262B"
    actual = contrast_ratio(values["recommended_foreground"], values["background"])
    assert actual == values["recommended_ratio"] >= 7.0
    expected = f"{math.floor(actual * 1000) / 1000:.3f}:1"
    assert expected == "7.529:1"
    assert f"{actual:.3f}:1" == "7.530:1"  # This formerly differed from the table.
    assert values["recommended_ratio_display"] == ratio_row["recommended"] == expected
    assert location["measurements"][1]["label"] == "Foreground colour"
    assert location["source_change"] == "#adult { color: #1E262B; }"
    assert location["source_applied"] is False
    assert location["verification_status"] == "UNVERIFIED"
    paragraph = _proposal_paragraph(_render(finding, guide))
    assert f"The calculated ratio is {expected}." in paragraph
    assert "7.530:1" not in paragraph
    assert finding == before


@pytest.mark.parametrize("observed,required,display", [
    (4.4999999, 4.5, "4.499:1"),
    (6.9999999, 7.0, "6.999:1"),
])
def test_below_threshold_measurements_keep_conservative_flooring(observed, required, display):
    detail = {
        "contrast_ratio": observed,
        "required_ratio": required,
        "text_classification": "normal text",
    }
    rule = "color-contrast" if required == 4.5 else "color-contrast-enhanced"
    values, measurements, source, _ = action_guide._contrast_values(rule, "#adult", detail)
    assert values["observed_ratio"] == observed < values["required_ratio"]
    assert measurements[0]["current"] == display
    assert "recommended_ratio_display" not in values
    assert source == ""


@pytest.mark.parametrize("measurements", [None, [], [
    {"label": "Foreground colour", "current": "#41545D", "recommended": "#1E262B"},
]])
def test_legacy_guide_without_ratio_display_never_indexes_or_mislabels_measurements(measurements):
    finding = _finding()
    guide = action_guide.build_action_guide(finding)
    location = guide["locations"][0]
    location["contrast"].pop("recommended_ratio_display", None)
    location["measurements"] = measurements
    paragraph = _proposal_paragraph(_render(finding, guide))
    assert "The calculated ratio is unavailable for this recorded proposal." in paragraph
    assert "#1E262B:1" not in paragraph
    assert "The calculated ratio is 7.530:1" not in paragraph
    assert "change foreground #41545D to #1E262B" in paragraph


@pytest.mark.parametrize("invalid_display", [None, [], {}, 7.529, "", "#1E262B", "nan:1"])
def test_malformed_optional_display_is_unavailable_instead_of_rendering_an_unrelated_value(
    invalid_display,
):
    finding = _finding()
    guide = action_guide.build_action_guide(finding)
    guide["locations"][0]["contrast"]["recommended_ratio_display"] = invalid_display
    paragraph = _proposal_paragraph(_render(finding, guide))
    assert "The calculated ratio is unavailable for this recorded proposal." in paragraph


def test_blocked_target_keeps_qualification_and_does_not_receive_a_proposal_display():
    finding = _finding(hit_test={"sampled": 9, "blocked": 1, "outside_viewport": 0})
    guide = action_guide.build_action_guide(finding)
    location = guide["locations"][0]
    assert "recommended_foreground" not in location["contrast"]
    assert "recommended_ratio_display" not in location["contrast"]
    assert location["source_change"] == ""
    assert location["limitations"]
    assert "Exact colour proposal:" not in _render(finding, guide)


@pytest.mark.parametrize(("rule", "expected", "required"), [
    ("color-contrast", "5.021:1", 4.5),
    ("color-contrast-enhanced", "7.529:1", 7.0),
])
def test_saved_target_ratios_agree_in_repairs_css_and_full_card(
    rule: str, expected: str, required: float,
) -> None:
    """Rebuild proposals from recorded colours without rewriting the detector observation."""
    finding = _finding()
    finding["rule_id"] = rule
    finding["recommendation"] = "Historical calculated contrast ratio is 5.02:1."
    finding["observed_condition"] = "Detector recorded 3.88:1."
    finding["detail"]["contrast_ratio"] = 3.88
    original = deepcopy(finding)
    fix = generate_rule_fix(rule, finding["selector"], finding["html"], finding["detail"])
    assert "contrast ratio 3.883:1, below" in fix.root_cause
    assert f"calculated contrast ratio is {expected}," in fix.recommended_change
    assert f"/* {expected} against #A9B8BF */" in fix.after_code

    guide = action_guide.build_action_guide(finding)
    contrast = guide["contrast"]
    achieved = contrast_ratio(contrast["recommended_foreground"], contrast["background"])
    assert contrast["recommended_ratio"] == achieved >= required
    assert contrast["required_ratio"] == required
    assert contrast["recommended_ratio_display"] == expected
    assert expected == f"{math.floor(achieved * 1000) / 1000:.3f}:1"
    assert guide["measurements"][0]["current"] == "3.883:1"
    assert guide["measurements"][0]["recommended"] == expected
    assert finding == original

    # Representative guidance and each target's steps are generated separately.
    finding["fix"] = resolve_finding_fix(finding)
    assert expected in finding["fix"]["specific"]
    if rule == "color-contrast-enhanced":
        assert f"/* {expected} against #A9B8BF */" in finding["fix"]["after"]
    single = _render(finding, guide)
    assert "Detector recorded 3.88:1." in single
    assert f"calculated contrast ratio is {expected}," in single
    assert f"The calculated ratio is {expected}." in single
    assert "Historical calculated" not in single
    assert f"{achieved:.2f}:1" not in single

    second = {**original, "selector": "#other"}
    grouped = {**finding, "occurrences": [original, second], "occurrence_count": 2}
    multiple = _render(grouped, action_guide.build_action_guide(grouped))
    assert multiple.count(f"The calculated ratio is {expected}.") == 2
    assert multiple.count(f"calculated contrast ratio is {expected},") >= 2
    assert f"{achieved:.2f}:1" not in multiple


@pytest.mark.parametrize("value", [None, math.nan, math.inf, -1.0, 1e308])
def test_invalid_ratio_is_not_published_as_a_measurement(value: float | None) -> None:
    assert format_contrast_ratio(value) == "Not recorded"


@pytest.mark.parametrize(("rule", "expected", "criterion", "threshold"), [
    ("color-contrast", "5.021:1", "1.4.3", "4.5:1"),
    ("color-contrast-enhanced", "7.529:1", "1.4.6", "7:1"),
])
def test_saved_recommendation_and_css_are_rebuilt_from_qualified_facts(
    rule: str, expected: str, criterion: str, threshold: str,
) -> None:
    """Old database suggestions cannot substitute an AA proposal for AAA evidence."""
    saved = _finding(contrast_ratio=3.88, required_ratio=4.5)
    raw_detail = json.dumps(saved["detail"])
    saved.update(
        rule_id=rule, detail=raw_detail, wcag_criterion=criterion,
        observed_condition="Measured contrast ratio 3.88:1",
        recommendation="Historical AA recommendation at 5.02:1.",
        after_code="#adult { color: #34434B; /* 5.02:1 against #A9B8BF */ }",
    )
    result = build_finding_presentation(deepcopy(saved))
    assert result["detail"] == raw_detail
    assert result["observed_condition"] == saved["observed_condition"]
    assert f"ratio is {expected}, meeting at least {threshold} for WCAG {criterion}" in (
        result["recommendation"]
    )
    assert f"/* {expected} against #A9B8BF */" in result["after_code"]
    assert "5.02:1" not in result["recommendation"] + result["after_code"]
    if rule == "color-contrast-enhanced":
        assert "#1E262B" in result["after_code"] and "#34434B" not in result["after_code"]
