"""Auditor recalculation must preserve failures that have no accepted dismissal."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _finding_data, _report_context
from a11y_audit.server.review_repo import recalculate_scan_outcomes, upsert_review_decision


def _seed(
    conn, directory: Path, *, roots: int = 2, orphan: bool = False,
    review_sc: str = "3.3.3", reviews: int = 1,
):
    scan_id = repo.create_scan(
        conn, ["https://public.example/"], {"wcag_level": "AAA"}, str(directory)
    )
    page_id = repo.create_page(conn, scan_id, "https://public.example/")
    conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (page_id,))
    for index in range(roots):
        selector = f"#field-{index}"
        check_id = repo.add_check_result(
            conn, page_id=page_id, rule_id=f"label-{index}", criterion="3.3.2", result="FAIL",
            detail=json.dumps({"selector": selector, "html": f'<input id="field-{index}">'}),
        )
        repo.add_finding(
            conn, check_result_id=check_id, fingerprint=f"missing-label-{index}",
            wcag_criterion="1.3.1, 3.3.2", severity="HIGH", title=f"Field {index} has no label",
            selector=selector, dom_snippet=f'<input id="field-{index}">',
        )
    if orphan:
        repo.add_check_result(
            conn, page_id=page_id, rule_id="unlinked-name-failure", criterion="3.3.2",
            result="FAIL", detail=json.dumps({"selector": "#unlinked"}),
        )
    for index in range(reviews):
        rule_id = "form-error-helpfulness" if index == 0 else f"field-review-{index}"
        repo.add_check_result(
            conn, page_id=page_id, rule_id=rule_id, criterion=review_sc,
            result="NEEDS_REVIEW", detail=json.dumps({"selector": f"#error-{index}",
                                                     "title": "Review help"}),
        )
    conn.execute("UPDATE scans SET status='completed' WHERE id=?", (scan_id,))
    conn.commit()
    context = _report_context(conn, scan_id, *_finding_data(conn, scan_id))
    return scan_id, context


def _criterion(context, sc="3.3.2"):
    return next(row for row in context["criterion_results"] if row["sc"] == sc)


def _dismiss(conn, scan_id, finding, decision):
    upsert_review_decision(
        conn, scan_id, target_type="finding", target_id=finding["root_cause_id"],
        decision=decision, auditor_name="Fixture auditor",
    )


def test_no_decisions_preserve_full_canonical_grid(tmp_path):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path)
        related = _criterion(canonical)
        assert related["verdict"] == "NOT_MET" and not related["findings"]
        assert related["elements_failed"] == 2
        before = {row["sc"]: row["verdict"] for row in canonical["criterion_results"]}
        assert len(before) == 86
        recalculated = recalculate_scan_outcomes(conn, scan_id)
        assert {row["sc"]: row["verdict"] for row in recalculated["criterion_results"]} == before
        assert recalculated["verdict_grid_counts"] == canonical["verdict_grid_counts"]
        assert Counter(before.values())["NOT_MET"] >= 2


@pytest.mark.parametrize("decision", ["PENDING", "DEFERRED"])
def test_pending_or_deferred_finding_is_not_a_dismissal(tmp_path, decision):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path, roots=1)
        _dismiss(conn, scan_id, canonical["findings"][0], decision)
        result = recalculate_scan_outcomes(conn, scan_id)
        assert _criterion(result)["verdict"] == "NOT_MET"
        assert _criterion(result, "1.3.1")["verdict"] == "NOT_MET"


@pytest.mark.parametrize("decision", ["PASS", "FALSE_POSITIVE", "NOT_APPLICABLE"])
def test_partial_dismissal_preserves_other_root_failure(tmp_path, decision):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path)
        assert len(canonical["findings"]) == 2
        _dismiss(conn, scan_id, canonical["findings"][0], decision)
        result = recalculate_scan_outcomes(conn, scan_id)
        assert _criterion(result)["verdict"] == "NOT_MET"
        assert result["active_open_fail_root_causes"] == 1


@pytest.mark.parametrize("decision", ["PASS", "FALSE_POSITIVE", "NOT_APPLICABLE"])
def test_all_owned_dismissals_apply_to_primary_and_related_criteria(tmp_path, decision):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path)
        for finding in canonical["findings"]:
            assert "3.3.2" in finding["related_criteria"]
            _dismiss(conn, scan_id, finding, decision)
        result = recalculate_scan_outcomes(conn, scan_id)
        assert _criterion(result)["verdict"] == "NO_ISSUES_FOUND"
        assert _criterion(result, "1.3.1")["verdict"] == "NO_ISSUES_FOUND"
        assert result["active_open_fail_root_causes"] == 0


def test_unowned_raw_failure_survives_all_known_finding_dismissals(tmp_path):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path, roots=1, orphan=True)
        _dismiss(conn, scan_id, canonical["findings"][0], "FALSE_POSITIVE")
        result = recalculate_scan_outcomes(conn, scan_id)
        assert result["active_open_fail_root_causes"] == 0
        assert _criterion(result)["verdict"] == "NOT_MET"
        assert _criterion(result)["elements_failed"] == 2


@pytest.mark.parametrize(
    ("decision", "expected"),
    [("PASS", "MET_CONFIRMED"), ("CONFIRMED_FAIL", "NOT_MET"),
     ("NOT_APPLICABLE", "NOT_APPLICABLE")],
)
def test_explicit_criterion_decision_retains_precedence(tmp_path, decision, expected):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, _canonical = _seed(conn, tmp_path, roots=1, orphan=True, review_sc="3.3.2")
        upsert_review_decision(
            conn, scan_id, target_type="review_task", target_id="3.3.2::form-error-helpfulness",
            decision="CONFIRMED_FAIL", auditor_name="Fixture reviewer",
        )
        upsert_review_decision(
            conn, scan_id, target_type="criterion", target_id="3.3.2", decision=decision,
            auditor_name="Fixture auditor",
        )
        assert _criterion(recalculate_scan_outcomes(conn, scan_id))["verdict"] == expected


@pytest.mark.parametrize(
    ("decision", "expected"),
    [("PASS", "MET_CONFIRMED"), ("CONFIRMED_FAIL", "NOT_MET"),
     ("NOT_APPLICABLE", "NOT_APPLICABLE"), ("DEFERRED", "NEEDS_VERIFICATION")],
)
def test_explicit_review_task_semantics_preserved(tmp_path, decision, expected):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, _canonical = _seed(conn, tmp_path, roots=1)
        upsert_review_decision(
            conn, scan_id, target_type="review_task", target_id="3.3.3::form-error-helpfulness",
            decision=decision, auditor_name="Fixture auditor",
        )
        assert _criterion(recalculate_scan_outcomes(conn, scan_id), "3.3.3")["verdict"] == expected


@pytest.mark.parametrize(
    ("decision", "expected"),
    [("CONFIRMED_FAIL", "NOT_MET"), ("PENDING", "NEEDS_VERIFICATION"),
     ("DEFERRED", "NEEDS_VERIFICATION"), (None, "NEEDS_VERIFICATION"),
     ("PASS", "MET_CONFIRMED"), ("NOT_APPLICABLE", "NO_ISSUES_FOUND")],
)
def test_dismissed_deterministic_failure_preserves_same_criterion_review(
    tmp_path, decision, expected,
):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path, roots=1, review_sc="3.3.2")
        assert _criterion(canonical)["verdict"] == "NOT_MET"
        assert _criterion(canonical)["elements_review"] == 1
        _dismiss(conn, scan_id, canonical["findings"][0], "FALSE_POSITIVE")
        if decision is not None:
            upsert_review_decision(
                conn, scan_id, target_type="review_task", target_id="3.3.2::form-error-helpfulness",
                decision=decision, auditor_name="Fixture reviewer",
            )
        assert _criterion(recalculate_scan_outcomes(conn, scan_id))["verdict"] == expected


@pytest.mark.parametrize("decision", ["PASS", "NOT_APPLICABLE"])
def test_partial_review_acceptance_after_finding_dismissal_keeps_missing_task_open(
    tmp_path, decision,
):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path, roots=1, review_sc="3.3.2", reviews=2)
        _dismiss(conn, scan_id, canonical["findings"][0], "FALSE_POSITIVE")
        queue = [item for item in canonical["manual_review_queue"] if item["criterion"] == "3.3.2"]
        assert len(queue) == 2
        upsert_review_decision(
            conn, scan_id, target_type="review_task", target_id="3.3.2::form-error-helpfulness",
            decision=decision, auditor_name="Fixture reviewer",
        )
        criterion = _criterion(recalculate_scan_outcomes(conn, scan_id))
        assert criterion["verdict"] == "NEEDS_VERIFICATION"


def test_partial_review_acceptance_cannot_confirm_review_only_criterion(tmp_path):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, canonical = _seed(conn, tmp_path, roots=1, reviews=2)
        assert _criterion(canonical, "3.3.3")["verdict"] == "NEEDS_VERIFICATION"
        upsert_review_decision(
            conn, scan_id, target_type="review_task", target_id="3.3.3::form-error-helpfulness",
            decision="PASS", auditor_name="Fixture reviewer",
        )
        criterion = _criterion(recalculate_scan_outcomes(conn, scan_id), "3.3.3")
        assert criterion["verdict"] == "NEEDS_VERIFICATION"


@pytest.mark.parametrize("excluded_sc", ["3.3.2", "1.3.1"])
def test_canonical_excluded_execution_does_not_block_real_finding_dismissal(tmp_path, excluded_sc):
    with init_db(tmp_path / "audit.db") as conn:
        scan_id, _initial = _seed(conn, tmp_path, roots=1)
        page_id = conn.execute("SELECT id FROM pages WHERE scan_id=?", (scan_id,)).fetchone()[0]
        excluded_id = repo.add_check_result(
            conn, page_id=page_id, rule_id="quarantined-label", criterion=excluded_sc,
            result="FAIL", detail='{"selector":"#security-audit-test"}',
        )
        repo.add_finding(
            conn, check_result_id=excluded_id, fingerprint="quarantined-test-field",
            wcag_criterion="1.3.1, 3.3.2", severity="HIGH", title="Test field has no label",
            selector="#security-audit-test", dom_snippet='<input id="security-audit-test">',
        )
        conn.commit()
        canonical = _report_context(conn, scan_id, *_finding_data(conn, scan_id))
        assert len(canonical["excluded_test_findings"]) == 1
        criterion = _criterion(canonical, excluded_sc)
        assert criterion["verdict"] == "NOT_MET"
        assert all(row["id"] != str(excluded_id) for row in criterion["failed_executions"])
        if excluded_sc == "1.3.1":
            assert criterion["failed_executions"] == []
        real = next(f for f in canonical["findings"]
                    if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or []))
        _dismiss(conn, scan_id, real, "FALSE_POSITIVE")
        result = recalculate_scan_outcomes(conn, scan_id)
        assert _criterion(result, excluded_sc)["verdict"] == "NO_ISSUES_FOUND"
