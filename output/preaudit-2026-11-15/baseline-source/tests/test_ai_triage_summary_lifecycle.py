"""AI disposition metrics honor canonical state and actual producer attribution."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.lifecycle import transition_finding
from a11y_audit.report.builder import _report_context

URL = "https://example.test/page"
RULE = "button-name"


@pytest.fixture
def audit(tmp_path: Path):
    conn = init_db(tmp_path / "triage.db")
    scan_id = repo.create_scan(conn, [URL], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, URL)
    yield conn, scan_id, page_id
    conn.close()


def _finding(
    audit,
    key: str,
    *,
    state: str = "OPEN",
    verdict: str = "confirmed",
    source: str = "ai-triage",
    scan_level: bool = False,
) -> int:
    conn, scan_id, page_id = audit
    check_args = (
        {"scan_check_result_id": repo.add_scan_check_result(conn, scan_id, RULE, "FAIL")}
        if scan_level
        else {"check_result_id": repo.add_check_result(conn, page_id, RULE, "FAIL")}
    )
    return repo.add_finding(
        conn,
        key,
        "Control has no accessible name",
        **check_args,
        rule_id=RULE,
        selector=f"#{key}",
        wcag_criterion="4.1.2",
        finding_status=state,
        source=source,
        triage_verdict=verdict,
        model_name="local-model" if source == "ai-triage" else None,
    )


def _ai_run(audit) -> None:
    conn, scan_id, _ = audit
    conn.execute(
        "INSERT INTO ai_runs(scan_id, analyzer, rule_id, model_name, final_state) "
        "VALUES (?, 'triage', ?, 'local-model', 'COMPLETED')",
        (scan_id, RULE),
    )
    conn.commit()


def _context(audit) -> dict:
    conn, scan_id, _ = audit
    return _report_context(conn, scan_id, [], [])


def test_human_confirmation_prevents_stale_ai_false_positive_resolution(audit):
    conn, _, _ = audit
    finding = _finding(audit, "human-confirmed", verdict="likely_false_positive")
    transition_finding(
        conn,
        finding,
        finding_status="FALSE_POSITIVE",
        actor="ai-triage",
        reason="Initial model assessment",
    )
    transition_finding(
        conn,
        finding,
        finding_status="CONFIRMED",
        actor="auditor",
        reason="Missing name confirmed using the captured control",
    )
    # Historical compatibility fields can disagree with the authoritative state.
    conn.execute("UPDATE findings SET status='LIKELY_FALSE_POSITIVE' WHERE id=?", (finding,))
    _ai_run(audit)

    context = _context(audit)
    summary = context["ai_triage_summary"]
    assert summary["resolved_fp"] == summary["confirmed"] == summary["total"] == 0
    assert summary["open_before"] == summary["open_after"] == 1
    assert context["ai_metrics"]["resolved_count"] == 0
    assert context["ai_metrics"]["resolution_rate"] is None


@pytest.mark.parametrize("state", ["OPEN", "CONFIRMED"])
def test_later_remediation_suggestion_preserves_ai_confirmation_count(audit, state):
    conn, _, _ = audit
    finding = _finding(audit, "model-confirmed", state=state)
    transition_finding(
        conn,
        finding,
        remediation_status="SUGGESTED",
        actor="recommendation",
        reason="A suggested fix does not change the model disposition",
    )

    context = _context(audit)
    summary = context["ai_triage_summary"]
    assert summary["confirmed"] == summary["total"] == 1
    assert summary["resolved_fp"] == 0
    assert summary["open_before"] == summary["open_after"] == 1
    assert context["ai_metrics"]["resolution_rate"] == 1.0
    assert context["lifecycle_counts"]["remediation_status"] == {"SUGGESTED": 1}


def test_current_model_dispositions_exclude_code_human_and_incompatible_states(audit):
    conn, _, _ = audit
    _finding(audit, "model-fp", state="FALSE_POSITIVE", verdict="likely_false_positive")
    _finding(audit, "model-confirmed")
    _finding(audit, "model-review", state="NEEDS_REVIEW", verdict="needs_human")
    _finding(audit, "scan-confirmed", scan_level=True)
    _finding(
        audit,
        "code-fp",
        state="FALSE_POSITIVE",
        verdict="likely_false_positive",
        source="code-rule",
    )
    _finding(audit, "code-confirmed", source="code-rule")
    _finding(audit, "human-fp", state="FALSE_POSITIVE", source="heuristic")
    _finding(audit, "stale-model-confirmed", state="FALSE_POSITIVE")
    still_open = _finding(audit, "legacy-error", source="heuristic")
    conn.execute("UPDATE findings SET status='AI_ERROR' WHERE id=?", (still_open,))
    human_confirmed = _finding(audit, "human-confirmed")
    transition_finding(
        conn,
        human_confirmed,
        finding_status="CONFIRMED",
        actor="auditor",
        reason="Human confirmation is not a model disposition",
    )

    context = _context(audit)
    summary = context["ai_triage_summary"]
    assert (summary["resolved_fp"], summary["confirmed"], summary["escalated"]) == (1, 2, 1)
    assert summary["total"] == 4
    assert (summary["open_before"], summary["open_after"]) == (7, 6)
    assert summary["resolution_scope"] == "triage_disposition_only"
    assert summary["source_repairs"] == 0
    assert context["ai_metrics"]["resolution_rate"] == 0.75
    assert context["ai_metrics"]["resolved_count"] == 3
    display = context["ai_metrics"]["resolution_rate_display"]
    assert "triage dispositions; not source repairs" in display


def test_verified_source_repair_is_not_counted_as_model_triage_resolution(audit):
    conn, scan_id, _ = audit
    finding = _finding(audit, "repaired")
    transition_finding(
        conn,
        finding,
        remediation_status="IMPLEMENTED",
        implementation_reference="commit:add-button-name",
        actor="developer",
        reason="Implemented accessible name in source",
    )
    retest_scan = repo.create_scan(conn, [URL], {}, "unused")
    retest_page = repo.create_page(conn, retest_scan, URL)
    retest_check = repo.add_check_result(conn, retest_page, RULE, 'PASS', detail=json.dumps({
        'selector': '#repaired', 'selector_match_count': 1, 'validation_scope': 'live_page',
    }))
    transition_finding(
        conn,
        finding,
        verification_status="PASSED",
        verified_scan_id=retest_scan,
        verification_check_ids=[retest_check],
        actor="scan_verification",
        reason="Fresh matching rule PASS after implementation",
    )
    _ai_run(audit)

    context = _context(audit)
    assert context["scan"]["id"] == str(scan_id)
    assert context["ai_triage_summary"]["total"] == 0
    assert context["ai_triage_summary"]["open_after"] == 0
    assert context["ai_metrics"]["resolved_count"] == 0
    assert context["lifecycle_counts"]["finding_status"] == {"RESOLVED": 1}


def test_code_only_triage_does_not_create_an_ai_resolution_summary(audit):
    _finding(audit, "code-confirmed", source="code-rule")
    _finding(
        audit,
        "code-fp",
        state="FALSE_POSITIVE",
        verdict="likely_false_positive",
        source="code-rule",
    )

    context = _context(audit)
    assert context["ai_triage_summary"] is None
    assert context["ai_metrics"]["resolution_rate"] is None
    assert context["ai_metrics"]["resolved_count"] == 0
