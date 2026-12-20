"""Historical check wording must not prescribe unsupported repairs."""

import csv
from pathlib import Path

from a11y_audit.remediation.templates import generate_rule_fix
from a11y_audit.report.action_guide import build_action_guide
from a11y_audit.report.builder import build_finding_presentation, export_jira_csv
from a11y_audit.report.catalogue import resolve_finding_fix


def test_help_comparison_is_review_only_for_all_page_references(tmp_path: Path) -> None:
    urls = ["https://example.test/a", "https://example.test/b"]
    finding = build_finding_presentation({
        "rule_id": "consistent-help", "selector": ":root", "url": "Cross-page",
        "wcag_criterion": "3.2.6", "status": "NEEDS_REVIEW", "result": "NEEDS_REVIEW",
        "detail": {"affected_pages": urls},
        "recommendation": "Manual fix required: Update ':root'.",
        "occurrences": [{"page_url": url, "selector": ":root"} for url in urls],
    })
    assert all(url in finding["reproduction_steps"] for url in urls)
    assert "user initiated" in finding["recommendation"]
    assert not finding["after_code"]
    guide = build_action_guide(finding)
    assert len(guide["locations"]) == 2
    for location in guide["locations"]:
        assert "Compare the order" in " ".join(location["repair_steps"])
        assert not location["source_change"]
        assert "confirm pass" not in " ".join(location["verification_steps"])

    finding["fix"] = resolve_finding_fix(finding)
    export_jira_csv([finding], tmp_path / "review.csv")
    with (tmp_path / "review.csv").open(encoding="utf-8-sig", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["finding_status"] == "NEEDS_REVIEW"
    assert "Compare the order" in row["fix"]
    assert "fix" not in row["fix"].lower()
    assert "review decision" in row["verification"]


def test_archived_unnamed_select_does_not_claim_conflicting_labels() -> None:
    original = '<select name="service"><option>Accounts</option></select>'
    detail = {
        "root_cause_mechanism": "missing_control_name",
        "accessible_name_source": "browser_ax", "accessible_name": "",
    }
    finding = build_finding_presentation({
        "rule_id": "form-field-multiple-labels", "selector": "select", "detail": detail,
        "wcag_criterion": "3.3.2", "status": "OPEN", "result": "FAIL",
        "dom_snippet": original, "description": "Fails form-field-multiple-labels.",
    })
    assert "no accessible name" in finding["description"]
    assert "multiple" not in finding["recommendation"]
    assert "unique id" in resolve_finding_fix(finding)["specific"]
    guide = build_action_guide(finding)
    assert "unique id" in " ".join(guide["repair_steps"])
    assert "accessibility tree" in " ".join(guide["verification_steps"])
    assert not guide["source_change"]
    assert detail["accessible_name"] == ""

    actual = generate_rule_fix(
        "form-field-multiple-labels", "select", original,
        {"root_cause_mechanism": "multiple_labels"},
    )
    assert "multiple <label> associations" in actual.recommended_change


def test_old_inline_link_threshold_does_not_become_large_text_or_claim_an_image() -> None:
    detail = {"expected_condition": "Underline or 3:1 contrast with surrounding text"}
    finding = build_finding_presentation({
        "rule_id": "color-alone", "wcag_criterion": "1.4.1", "status": "OPEN",
        "selector": '[data-a11y-name-index="6"]', "dom_snippet": '<a href="/a">A</a>',
        "expected_condition": detail["expected_condition"], "detail": detail,
        "reproduction_steps": 'Inspect [data-a11y-name-index="6"].',
    })
    assert "underline" in finding["expected_condition"]
    assert "3:1" not in finding["expected_condition"]
    assert "text_classification" not in finding["finding_detail"]
    assert "screenshot if available" in finding["reproduction_steps"]
    assert "Underline this inline link" in build_action_guide(finding)["repair_steps"][0]
    assert detail["expected_condition"] == "Underline or 3:1 contrast with surrounding text"
