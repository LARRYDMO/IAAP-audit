"""Remediation must preserve an observed form control's actual choices and behavior."""

import pytest

from a11y_audit.remediation.suggest import RemediationSuggestion
from a11y_audit.remediation.templates import generate_rule_fix, sanitize_or_generate_fix

SOURCE = ('<select id="service" name="service" required onchange="choose(this)">'
          '<option value="">Choose a service</option><option value="wealth">'
          'Wealth Management</option></select>')


@pytest.mark.parametrize("replacement", [
    '<select id="service">',
    '<select id="service"></select>',
    SOURCE.replace('name="service" ', ''),
    SOURCE.replace(' required', ''),
    SOURCE.replace(' onchange="choose(this)"', ''),
    SOURCE.replace('value="wealth"', 'value="other"'),
])
def test_destructive_model_select_replacement_uses_preserving_guidance(replacement):
    candidate = RemediationSuggestion(
        root_cause="Missing name", recommended_change="Add a visible associated label.",
        before_code='<select id="service">',
        after_code='<label for="service">Service</label>' + replacement,
        implementation_instructions="Add the label.", validation_criteria=["Retest the name."],
    )
    fix = sanitize_or_generate_fix(
        "select-name", "#service", SOURCE, candidate_suggestion=candidate,
    )
    assert SOURCE in fix.after_code
    assert fix.before_code == SOURCE
    assert "Preserve the existing options" in fix.implementation_instructions


def test_incomplete_recorded_select_is_never_offered_as_complete_replacement():
    fix = generate_rule_fix("select-name", "#service", '<select id="service" required>')
    assert fix.after_code == ""
    assert fix.recommended_change.startswith("Manual fix required:")
    assert "not replacement markup" in fix.implementation_instructions


def test_model_label_addition_preserving_original_select_remains_usable():
    candidate = RemediationSuggestion(
        root_cause="Missing name", recommended_change="Add a visible associated label.",
        before_code=SOURCE, after_code='<label for="service">Service</label>' + SOURCE,
        implementation_instructions="Add the label.", validation_criteria=["Retest the name."],
    )
    assert sanitize_or_generate_fix(
        "select-name", "#service", SOURCE, candidate_suggestion=candidate,
    ) is candidate


def test_form_instruction_fallback_keeps_original_control_instead_of_inventing_input():
    from a11y_audit.remediation.suggest import _specific_fix_advice

    recommendation, code, instructions, verification = _specific_fix_advice(
        "form-field-multiple-labels", "#service", "3.3.2", {}, "plain HTML",
        dom_snippet=SOURCE,
    )
    assert "visible" in recommendation.lower()
    assert "aria-label alone does not" in recommendation
    assert "multiple <label> associations" in recommendation
    assert "preserve its choices and behavior" in recommendation
    assert code == ""
    assert "component owning the recorded target" in instructions
    assert any("original rule" in step for step in verification)

    fix = generate_rule_fix("form-field-multiple-labels", "#service", SOURCE)
    assert fix.before_code == SOURCE
    assert fix.after_code == ""
    assert "<input" not in fix.after_code
    assert "preserve its choices and behavior" in fix.recommended_change
    assert 'name="service"' in fix.before_code
    assert 'value="wealth"' in fix.before_code
    assert 'onchange="choose(this)"' in fix.before_code
