"""AAA repair text remains concrete and never inherits the lower AA threshold."""

import pytest

from a11y_audit.remediation.aaa import aaa_remediation
from a11y_audit.remediation.suggest import _specific_fix_advice
from a11y_audit.remediation.templates import get_rule_specific_manual_sentence
from a11y_audit.report.catalogue import resolve_finding_fix


@pytest.mark.parametrize("classification,required", [("normal text", 7.0), ("large text", 4.5)])
def test_aaa_contrast_guide_uses_recorded_enhanced_requirement(classification, required):
    facts = {"required_ratio": required, "text_classification": classification,
             "contrast_ratio": 4.952 if required == 7 else 3.54,
             "fg_color": "#707070", "bg_color": "#ffffff"}
    finding = {"rule_id": "color-contrast-enhanced", "selector": "#sample",
               "detail": facts, "wcag_criterion": "1.4.6",
               "remediation": (
                   "Manual fix required: Update normal to satisfy requirements for contrast"
               ),
               "dom_snippet": '<p id="sample">Actual text</p>'}
    guide = resolve_finding_fix(finding)
    assert f"at least {required:g}:1" in guide["specific"]
    assert classification in guide["specific"]
    assert "#sample" in guide["specific"]
    assert f"at least {required:g}:1" in guide["done_when"]
    assert "4.5:1" in guide["general"] and "7:1" in guide["general"]
    assert "Update" not in guide["specific"] and "to satisfy" not in guide["specific"]
    assert guide["after"] == ""  # No invented replacement color or source patch.
    recommendation, code, instructions, verification = _specific_fix_advice(
        "color-contrast-enhanced", "#sample", "1.4.6", facts, "HTML",
    )
    assert f"at least {required:g}:1" in recommendation
    assert f"at least {required:g}:1" in " ".join(verification)
    assert "7:1" in instructions and code == ""


def test_aaa_normal_text_cannot_inherit_a_stale_aa_ratio():
    guide = aaa_remediation("color-contrast-enhanced", "#sample", {
        "required_ratio": 4.5, "text_classification": "normal text",
    })
    assert "at least 7:1" in guide["specific"]
    assert "at least 7:1" in guide["done_when"]


@pytest.mark.parametrize("rule,criterion,expected", [
    ("target-size-enhanced", "2.5.5", "44 by 44"),
    ("link-purpose-only", "2.4.9", "destination-specific accessible name"),
    ("identical-links-same-purpose", "2.4.9", "destination-specific accessible name"),
    ("meta-refresh-no-exceptions", "2.2.4", "Remove the automatic refresh"),
])
def test_new_aaa_rules_have_concrete_raw_and_report_advice(rule, criterion, expected):
    specific = get_rule_specific_manual_sentence(rule, "#actual", criterion)
    assert expected in specific
    assert "#actual" in specific
    assert "Update" not in specific and "to satisfy" not in specific
    recommendation, after, instructions, verification = _specific_fix_advice(
        rule, "#actual", criterion, {}, "HTML",
    )
    assert recommendation == specific and after == ""
    assert instructions and len(verification) == 2
    assert "Update" not in instructions and "to satisfy" not in instructions
    fix = resolve_finding_fix({"rule_id": rule, "selector": "#actual", "detail": {}})
    assert expected in fix["specific"]
    assert fix["done_when"] and "to satisfy" not in fix["specific"]


def test_aaa_size_guidance_has_four_exceptions_and_rejects_spacing_alone():
    guide = aaa_remediation("target-size-enhanced", "#small")
    combined = " ".join(str(value) for value in guide.values())
    for expected in ["44 by 44", "equivalent-target", "inline", "user-agent", "essential"]:
        assert expected in combined
    assert "Spacing alone is not an AAA exception" in guide["specific"]


def test_aaa_guidance_does_not_replace_existing_aa_rules():
    assert aaa_remediation("color-contrast", "#sample", {"required_ratio": 4.5}) is None
