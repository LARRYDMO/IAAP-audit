"""Tests for universal severity rubric mapping across all findings."""

from a11y_audit.decision.severity_rubric import (
    evaluate_rule_rubric,
    format_rule_priority_table,
)


def test_every_known_rule_maps_to_deterministic_priority_and_no_unknown():
    """Every rule must map to P1-P4 and CRITICAL/HIGH/MEDIUM/LOW, never UNKNOWN."""
    rules_to_test = [
        "keyboard-trap",
        "flashing-threshold",
        "keyboard-reachable",
        "button-name",
        "link-name",
        "label",
        "focus-not-obscured",
        "color-contrast",
        "contextual-contrast",
        "focus-visible",
        "color-alone",
        "reflow",
        "document-title",
        "page-title",
        "skip-link",
        "bypass",
        "target-size",
        "page-language",
        "html-has-lang",
        "html-lang-valid",
        "heading-label-quality",
        "empty-heading",
        "alt-text-quality",
        "listitem",
        "dlitem",
    ]

    for rule_id in rules_to_test:
        priority, severity, factors = evaluate_rule_rubric(rule_id)
        assert priority in {"P1", "P2", "P3", "P4"}, f"Invalid priority for {rule_id}: {priority}"
        valid_sevs = {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
        assert severity in valid_sevs, f"Invalid severity for {rule_id}: {severity}"
        assert severity != "UNKNOWN"
        assert "blocks_task" in factors
        assert "affects_assistive_tech" in factors
        assert "on_critical_flow" in factors
        assert "score" in factors


def test_same_rule_always_maps_to_same_priority():
    """The same rule must always evaluate to the exact same priority consistently."""
    for rule_id in ["keyboard-trap", "focus-visible", "color-contrast", "target-size"]:
        res1 = evaluate_rule_rubric(rule_id)
        res2 = evaluate_rule_rubric(rule_id)
        assert res1 == res2, f"Inconsistent evaluation for {rule_id}"


def test_unknown_rule_has_safe_fallback_and_not_unknown():
    """An unknown rule must fall back to a valid priority (P4/LOW) and never UNKNOWN."""
    priority, severity, factors = evaluate_rule_rubric("unrecognized-custom-rule")
    assert priority == "P4"
    assert severity == "LOW"
    assert severity != "UNKNOWN"


def test_format_rule_priority_table():
    """Table generator should return a formatted table containing rules, priorities, and factors."""
    sample_rules = ["keyboard-trap", "color-contrast", "focus-visible", "target-size"]
    table = format_rule_priority_table(sample_rules)
    assert "Rule" in table
    assert "Priority" in table
    assert "Severity" in table
    assert "keyboard-trap" in table
    assert "P1" in table
    assert "color-contrast" in table
    assert "P3" in table
    assert "target-size" in table
    assert "P4" in table
    assert "UNKNOWN (Engineering Triage)" not in table
    assert "UNKNOWN (ENGINEERING TRIAGE)" not in table


def test_rubric_table_inputs_to_expected_priority():
    """Table of inputs -> expected priority enforcing Section 6 rubric rules.

    - P1 only if user cannot complete a primary task with no workaround.
    - Missing focus indicator: P2 by default (P1 only if only way to complete core task).
    - Embedded PDF iframe focus: P3 with note.
    """
    from a11y_audit.decision.severity_rubric import evaluate_element_rubric

    rubric_test_cases = [
        # 1. True keyboard trap -> P1
        {
            "rule_id": "keyboard-trap",
            "selector": "div.modal",
            "html": "<div role='dialog'>...</div>",
            "finding_data": {},
            "expected_priority": "P1",
            "expected_severity": "CRITICAL",
        },
        # 2. Unlabeled form control on a primary form -> P1
        {
            "rule_id": "button-name",
            "selector": "#submit-btn",
            "html": "<button type='submit'></button>",
            "finding_data": {"on_primary_form": True},
            "expected_priority": "P1",
            "expected_severity": "CRITICAL",
        },
        {
            "rule_id": "label",
            "selector": "input#login-user",
            "html": "<input type='text' id='login-user'>",
            "finding_data": {"on_primary_form": True},
            "expected_priority": "P1",
            "expected_severity": "CRITICAL",
        },
        # 3. No keyboard access to a core action -> P1
        {
            "rule_id": "keyboard-reachable",
            "selector": "button#checkout",
            "html": "<button type='submit'>Checkout</button>",
            "finding_data": {},
            "expected_priority": "P1",
            "expected_severity": "CRITICAL",
        },
        # 4. Missing focus indicator: P2 by default
        {
            "rule_id": "focus-visible",
            "selector": "button.tab-button",
            "html": "<button class='tab-button'>Details</button>",
            "finding_data": {},
            "expected_priority": "P2",
            "expected_severity": "HIGH",
        },
        # 5. Missing focus indicator: P1 only if only way to complete task & no other visible
        {
            "rule_id": "focus-visible",
            "selector": "button#next-step",
            "html": "<button id='next-step'>Proceed</button>",
            "finding_data": {
                "only_way_to_complete_task": True,
                "no_other_focusable_visible": True,
            },
            "expected_priority": "P1",
            "expected_severity": "CRITICAL",
        },
        # 6. Embedded PDF iframe focus: P3 with note
        {
            "rule_id": "focus-visible",
            "selector": "iframe#pdf-viewer",
            "html": "<iframe src='document.pdf'></iframe>",
            "finding_data": {"embedded_document": True},
            "expected_priority": "P3",
            "expected_severity": "MEDIUM",
            "expected_note": "embedded PDF",
        },
        # 7. Non-primary button missing name (e.g. carousel arrow) -> P2
        {
            "rule_id": "button-name",
            "selector": "button.carousel-arrow",
            "html": "<button class='carousel-arrow'><svg></svg></button>",
            "finding_data": {"critical_flow": True},
            "expected_priority": "P2",
            "expected_severity": "HIGH",
        },
        # 8. Color contrast violation -> P3
        {
            "rule_id": "color-contrast",
            "selector": "a.nav-link",
            "html": "<a class='nav-link' href='#'>Link</a>",
            "finding_data": {"critical_flow": True},
            "expected_priority": "P3",
            "expected_severity": "MEDIUM",
        },
        # 9. Target size violation -> P4
        {
            "rule_id": "target-size",
            "selector": "a.small-icon",
            "html": "<a class='small-icon' href='#'>x</a>",
            "finding_data": {},
            "expected_priority": "P4",
            "expected_severity": "LOW",
        },
    ]

    for case in rubric_test_cases:
        prio, sev, factors = evaluate_element_rubric(
            rule_id=case["rule_id"],
            element_html=case["html"],
            selector=case["selector"],
            finding_data=case["finding_data"],
        )
        assert prio == case["expected_priority"], (
            f"Case {case['rule_id']} ({case['selector']}): expected priority "
            f"{case['expected_priority']}, got {prio}"
        )
        assert sev == case["expected_severity"], (
            f"Case {case['rule_id']} ({case['selector']}): expected severity "
            f"{case['expected_severity']}, got {sev}"
        )
        if "expected_note" in case:
            assert case["expected_note"] in factors.get("rationale", "")
