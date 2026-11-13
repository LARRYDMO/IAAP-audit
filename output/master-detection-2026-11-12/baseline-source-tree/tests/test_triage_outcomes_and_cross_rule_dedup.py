"""Tests for criterion outcome recomputation, cross-rule dedup, and false positive display."""

import json
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from a11y_audit.ai.tool_bug import retest_keyboard_trap_with_trace
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_finding, create_page, create_scan
from a11y_audit.decision.fingerprint import merge_same_element_duplicates, share_root_cause
from a11y_audit.report.builder import _finding_data, render_report_html


def _init_test_scan(tmp_path: Path) -> tuple[sqlite3.Connection, int, int]:
    conn = init_db(tmp_path / "test.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    return conn, scan_id, page_id


def test_no_fail_criterion_without_open_issue(tmp_path: Path) -> None:
    """If all findings for a criterion are false positives, criterion outcome is not FAIL."""
    conn, scan_id, page_id = _init_test_scan(tmp_path)

    # Add a FAIL check result for 1.4.1 (color-alone)
    cr_id = add_check_result(
        conn,
        page_id=page_id,
        rule_id="color-alone",
        result="FAIL",
        confidence=1.0,
        criterion="1.4.1",
        detail="Color alone detected",
    )

    # Add a finding triaged as LIKELY_FALSE_POSITIVE
    f_id = add_finding(
        conn,
        fingerprint="fp-1",
        title="Inline link color",
        check_result_id=cr_id,
        rule_id="color-alone",
        description="Link indistinguishable",
        wcag_criterion="1.4.1",
        selector="a.nav-link",
        status="LIKELY_FALSE_POSITIVE",
        finding_status="FALSE_POSITIVE",
        priority="P4",
        severity="LOW",
        affected_urls='["https://example.test"]',
    )

    conn.execute(
        """
        UPDATE findings
        SET triage_verdict = 'likely_false_positive',
            triage_confidence = 1.0,
            triage_reason = 'Link is inside navigation'
        WHERE id = ?
        """,
        (f_id,),
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    c_141 = next(item for item in matrix if item["criterion"] == "1.4.1")
    assert c_141["execution_status"] == "EXECUTED"
    assert c_141["audit_outcome"] != "FAIL"
    # Dismissed by AI / triage -> REVIEW, never PASS
    assert c_141["audit_outcome"] == "NEEDS_REVIEW"
    assert c_141["audit_outcome"] != "PASS"

    # Now add an OPEN finding under 1.4.1
    add_finding(
        conn,
        fingerprint="fp-2",
        title="Inline text link",
        check_result_id=cr_id,
        rule_id="color-alone",
        description="Link inside article body",
        wcag_criterion="1.4.1",
        selector="p > a.body-link",
        status="OPEN",
        priority="P2",
        severity="MEDIUM",
        affected_urls='["https://example.test"]',
    )
    conn.commit()

    matrix_after = build_matrix(conn, scan_id)
    c_141_after = next(item for item in matrix_after if item["criterion"] == "1.4.1")
    assert c_141_after["execution_status"] == "EXECUTED"
    assert c_141_after["audit_outcome"] == "FAIL"


def test_dismissed_finding_does_not_pass_criterion_with_unresolved_check(tmp_path: Path) -> None:
    """An AI dismissal cannot pass a criterion with another unresolved manual check."""
    conn, scan_id, page_id = _init_test_scan(tmp_path)
    fail_id = add_check_result(
        conn,
        page_id=page_id,
        rule_id="color-alone",
        result="FAIL",
        confidence=1.0,
        criterion="1.4.1",
        detail="Color distinction flagged",
    )
    add_finding(
        conn,
        fingerprint="dismissed-color",
        title="Color distinction",
        check_result_id=fail_id,
        rule_id="color-alone",
        description="Potential color-only distinction",
        wcag_criterion="1.4.1",
        selector=".status",
        status="LIKELY_FALSE_POSITIVE",
        finding_status="FALSE_POSITIVE",
        affected_urls='["https://example.test"]',
    )
    add_check_result(
        conn,
        page_id=page_id,
        rule_id="link-in-text-block",
        result="NEEDS_REVIEW",
        confidence=None,
        criterion="1.4.1",
        detail="Manual contrast verification still required",
    )
    conn.commit()

    criterion = next(item for item in build_matrix(conn, scan_id) if item["criterion"] == "1.4.1")

    assert criterion["audit_outcome"] == "NEEDS_REVIEW"
    assert (
        "other findings or required manual checks remain unresolved" in criterion["notes"].lower()
    )


def test_focus_report_counts_reconcile_across_generic_site_fixtures(tmp_path: Path) -> None:
    """Grouped focus counts preserve page and locator evidence across different sites."""
    conn, scan_id, page1_id = _init_test_scan(tmp_path)
    page1_url = "https://alpha.example.test/contact"
    conn.execute("UPDATE pages SET url = ? WHERE id = ?", (page1_url, page1_id))
    page2_url = "https://beta.example.test/support"
    page2_id = create_page(conn, scan_id, page2_url)
    details = [
        {
            "page_url": page1_url,
            "focus_occurrences": [
                {"page_url": page1_url, "selector": "#email", "locator": "#email"}
            ],
            "tested_elements": [
                {"page_url": page1_url, "selector": "#email", "locator": "#email"},
                {"page_url": page1_url, "selector": "#submit", "locator": "#submit"},
            ],
            "pages_tested": [page1_url],
        },
        {
            "page_url": page2_url,
            "focus_occurrences": [
                {"page_url": page2_url, "selector": "button.search", "locator": "button.search"}
            ],
            "tested_elements": [
                {"page_url": page2_url, "selector": "button.search", "locator": "button.search"},
                {"page_url": page2_url, "selector": "a.help", "locator": "a.help"},
            ],
            "pages_tested": [page2_url],
        },
    ]
    check_ids = [
        add_check_result(
            conn,
            page_id=page_id,
            rule_id="focus-visible",
            result="FAIL",
            confidence=1.0,
            criterion="2.4.7",
            detail=json.dumps(details[index]),
        )
        for index, page_id in enumerate((page1_id, page2_id))
    ]
    finding_id = add_finding(
        conn,
        fingerprint="focus-visible-alpha",
        title="Missing visible focus indicator",
        check_result_id=check_ids[0],
        rule_id="focus-visible",
        description="One focused element lacks an indicator",
        wcag_criterion="2.4.7",
        selector="#email",
        status="OPEN",
        occurrence_count=2,
        affected_urls=f'["{page1_url}", "{page2_url}"]',
    )
    for index, page_id in enumerate((page1_id, page2_id)):
        repo.add_evidence(
            conn,
            evidence_type="check_detail",
            finding_id=finding_id,
            page_id=page_id,
            content=json.dumps(details[index]),
        )

    findings, _, _, _ = _finding_data(conn, scan_id)
    focus = next(item for item in findings if item["rule_id"] == "focus-visible")

    assert focus["tested_page_count"] == 2
    assert focus["tested_element_count"] == 4
    assert focus["focus_occurrence_count"] == 2
    assert focus["occurrence_count"] == len(focus["focus_occurrences"]) == 2
    assert {item["page_url"] for item in focus["focus_occurrences"]} == {
        page1_url,
        page2_url,
    }


def test_matrix_outcome_counts_sum_to_55_and_no_executed_not_tested(tmp_path: Path) -> None:
    """Outcome counts across all 55 criteria must strictly sum to 55 with 0 EXECUTED+NOT_TESTED."""
    conn, scan_id, page_id = _init_test_scan(tmp_path)

    # Add some pass, fail, not_applicable checks
    add_check_result(
        conn, page_id=page_id, rule_id="image-alt", result="PASS", confidence=1.0, criterion="1.1.1"
    )
    cr_fail = add_check_result(
        conn,
        page_id=page_id,
        rule_id="color-contrast",
        result="FAIL",
        confidence=1.0,
        criterion="1.4.3",
    )
    add_finding(
        conn,
        fingerprint="fp-3",
        title="Low contrast",
        check_result_id=cr_fail,
        rule_id="color-contrast",
        description="Contrast below threshold",
        wcag_criterion="1.4.3",
        selector="p.sub",
        status="OPEN",
        priority="P2",
        severity="MEDIUM",
        affected_urls='["https://example.test"]',
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    assert len(matrix) == 55

    outcomes = [item["audit_outcome"] for item in matrix]
    valid_outcomes = {"PASS", "FAIL", "NEEDS_REVIEW", "NOT_APPLICABLE", "NOT_TESTED"}
    assert set(outcomes).issubset(valid_outcomes)
    assert len(outcomes) == 55

    executed_not_tested = [
        item["criterion"]
        for item in matrix
        if item["execution_status"] == "EXECUTED" and item["audit_outcome"] == "NOT_TESTED"
    ]
    assert executed_not_tested == []


def test_cross_rule_duplicate_merging() -> None:
    """Findings sharing element and root cause across rules are merged."""
    assert share_root_cause("link-name", "link-button-clarity") is True
    assert share_root_cause("image-alt", "alt-text-quality") is True
    assert share_root_cause("link-name", "color-contrast") is False

    findings: list[dict[str, Any]] = [
        {
            "id": 1,
            "public_id": "A11Y-001",
            "rule_id": "link-name",
            "title": "Links must have discernible text",
            "selector": "a.profile-card",
            "url": "https://example.test/team",
            "wcag_criterion": "2.4.4",
            "priority": "P2",
            "severity": "HIGH",
            "occurrence_count": 1,
            "description": "Empty link text",
            "source": "axe",
            "page_id": 8,
            "evidence": [{"id": 11, "evidence_type": "axe_node"}],
        },
        {
            "id": 2,
            "public_id": "A11Y-002",
            "rule_id": "link-button-clarity",
            "title": "Interactive control has empty accessible name",
            "selector": "a.profile-card",
            "url": "https://example.test/team",
            "wcag_criterion": "2.4.4",
            "priority": "P4",
            "severity": "LOW",
            "occurrence_count": 1,
            "description": "Link lacks clear label",
            "source": "heuristic",
            "page_id": 8,
            "evidence": [{"id": 12, "evidence_type": "check_detail"}],
        },
    ]

    merged = merge_same_element_duplicates(findings)
    assert len(merged) == 1
    m = merged[0]
    assert m["rule_id"] == "link-name"
    assert m["priority"] == "P2"
    assert m["occurrence_count"] == 1
    assert "link-button-clarity" in m.get("merged_rules", [])
    assert len(m["related_checks"]) == 2
    assert {item["rule_id"] for item in m["related_checks"]} == {
        "link-name",
        "link-button-clarity",
    }
    assert {item["source"] for item in m["related_checks"]} == {"axe", "heuristic"}
    assert {item["id"] for item in m["evidence"]} == {11, 12}


def test_retest_keyboard_trap_with_trace_unblocked() -> None:
    """Bidirectional keyboard trap re-test records transitions and escapes."""
    mock_page = MagicMock()
    # Mock evaluate returning initial element, then forward and reverse targets
    mock_page.locator.return_value.first.count.return_value = 1

    states = [
        # initial activeElement
        {"tag": "BUTTON", "class": "dropdown-toggle", "text": "MENU", "aria_label": ""},
        # forward tab steps
        {"tag": "A", "class": "nav-item", "text": "ABOUT", "aria_label": ""},
        {"tag": "A", "class": "nav-item", "text": "SERVICES", "aria_label": ""},
        {"tag": "A", "class": "nav-item", "text": "CONTACT", "aria_label": ""},
        {"tag": "BUTTON", "class": "login-btn", "text": "LOGIN", "aria_label": ""},
        {"tag": "BODY", "class": "", "text": "", "aria_label": ""},
        # reverse shift+tab steps
        {"tag": "A", "class": "logo-link", "text": "", "aria_label": "Home"},
        {"tag": "A", "class": "skip-link", "text": "Skip", "aria_label": ""},
        {"tag": "BODY", "class": "", "text": "", "aria_label": ""},
        {"tag": "BODY", "class": "", "text": "", "aria_label": ""},
        {"tag": "BODY", "class": "", "text": "", "aria_label": ""},
    ]
    mock_page.evaluate.side_effect = states

    res = retest_keyboard_trap_with_trace(mock_page, "button.dropdown-toggle", steps=5)
    assert res["is_trapped"] is False
    assert res["escapes_forward"] is True
    assert res["escapes_reverse"] is True
    assert len(res["forward_trace"]) == 5
    assert len(res["reverse_trace"]) == 5


def test_false_positive_report_rendering_all_six_fields(tmp_path: Path) -> None:
    """Report template renders rule, page, verdict, confidence, reason, model."""
    conn, scan_id, page_id = _init_test_scan(tmp_path)

    cr_id = add_check_result(
        conn,
        page_id=page_id,
        rule_id="keyboard-trap",
        result="FAIL",
        confidence=1.0,
        criterion="2.1.2",
    )

    f_id = add_finding(
        conn,
        fingerprint="fp-4",
        title="Keyboard trap",
        check_result_id=cr_id,
        rule_id="keyboard-trap",
        description="Trap on dropdown",
        wcag_criterion="2.1.2",
        selector="button.dropdown-toggle",
        status="LIKELY_FALSE_POSITIVE",
        finding_status="FALSE_POSITIVE",
        priority="P4",
        severity="LOW",
        affected_urls='["https://example.test"]',
    )

    conn.execute(
        """
        UPDATE findings
        SET triage_verdict = 'likely_false_positive',
            triage_confidence = 0.98,
            triage_reason = 'Focus escapes in both directions',
            model_name = 'qwen2.5vl:7b'
        WHERE id = ?
        """,
        (f_id,),
    )
    conn.commit()

    findings, inconclusive, fps, manuals = _finding_data(conn, scan_id)
    assert len(fps) == 1
    fp = fps[0]
    assert fp["rule_id"] == "keyboard-trap"
    assert fp["url"] == "https://example.test"
    assert fp["triage_verdict"] == "likely_false_positive"
    assert fp["triage_confidence"] == 0.98
    assert fp["triage_reason"] == "Focus escapes in both directions"
    assert fp["triage_model"] == "qwen2.5vl:7b"

    html = render_report_html(conn, scan_id)
    assert "Rule: keyboard-trap" in html or "<code>keyboard-trap</code>" in html
    assert "https://example.test" in html
    assert "likely_false_positive" in html
    assert "0.98" in html
    assert "Focus escapes in both directions" in html
    assert "qwen2.5vl:7b" in html
