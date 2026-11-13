"""Regression coverage for evidence-based verification of prior scan findings."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.status import VerificationState
from a11y_audit.decision.verification import (
    evaluate_finding_verification,
    recheck_prior_scan_findings,
)

TARGET = "https://example.test"
PAGE = f"{TARGET}/about"
OTHER_PAGE = f"{TARGET}/contact"
RULE = "link-name"
SELECTOR = "a.learn-more"
FINGERPRINT = "shared-link-fingerprint"


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    """Create an isolated local database without browser or network access."""
    conn = init_db(tmp_path / "verification.db")
    try:
        yield conn
    finally:
        conn.close()


def _scan(conn: sqlite3.Connection, target: str = TARGET) -> int:
    return repo.create_scan(conn, [target], {}, "unused-output")


def _target_pass(conn: sqlite3.Connection, page_id: int) -> int:
    return repo.add_check_result(conn, page_id, RULE, 'PASS', detail=json.dumps({
        'selector': SELECTOR, 'selector_match_count': 1, 'validation_scope': 'live_page',
    }))


def _finding(
    conn: sqlite3.Connection,
    page_id: int,
    *,
    fingerprint: str = FINGERPRINT,
    selector: str = SELECTOR,
    metadata: str | None = None,
) -> int:
    check_id = repo.add_check_result(conn, page_id, RULE, "FAIL")
    return repo.add_finding(
        conn,
        fingerprint=fingerprint,
        title="Missing link name",
        check_result_id=check_id,
        rule_id=RULE,
        selector=selector,
        remediation_verification=metadata,
    )


def _prior_finding(conn: sqlite3.Connection) -> tuple[int, int]:
    scan_id = _scan(conn)
    page_id = repo.create_page(conn, scan_id, PAGE)
    return scan_id, _finding(conn, page_id)


def _metadata(conn: sqlite3.Connection, finding_id: int) -> dict[str, object]:
    value = conn.execute(
        "SELECT remediation_verification FROM findings WHERE id = ?", (finding_id,)
    ).fetchone()[0]
    return json.loads(value) if value else {}


def test_prior_scan_selection_ignores_newer_unrelated_target(
    connection: sqlite3.Connection,
) -> None:
    """An intervening scan for another target cannot overwrite its audit history."""
    _, prior_id = _prior_finding(connection)
    unrelated_scan = _scan(connection, "https://unrelated.test")
    unrelated_page = repo.create_page(connection, unrelated_scan, "https://unrelated.test")
    unrelated_id = _finding(connection, unrelated_page)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    _target_pass(connection, page_id)

    stats = recheck_prior_scan_findings(connection, current_scan)

    assert stats == {"rechecked": 1, "passed": 1, "failed": 0, "inconclusive": 0}
    assert _metadata(connection, prior_id)["rechecked_in_scan_id"] == current_scan
    assert _metadata(connection, unrelated_id) == {}


def test_without_matching_target_no_prior_findings_are_changed(
    connection: sqlite3.Connection,
) -> None:
    """A first scan for one target must leave all unrelated findings untouched."""
    _, prior_id = _prior_finding(connection)
    current_scan = _scan(connection, "https://unrelated.test")

    assert recheck_prior_scan_findings(connection, current_scan) == {
        "rechecked": 0, "passed": 0, "failed": 0, "inconclusive": 0,
    }
    assert _metadata(connection, prior_id) == {}


@pytest.mark.parametrize(
    "result",
    [None, "FAIL", "ERROR", "INCONCLUSIVE", "NEEDS_REVIEW", "NOT_TESTED", "SKIPPED", "AI_ERROR"],
)
def test_absence_of_a_finding_requires_successful_rule_execution(
    connection: sqlite3.Connection, result: str | None,
) -> None:
    """Crawling alone, failed checks and incomplete execution cannot prove repair."""
    _, prior_id = _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    if result:
        repo.add_check_result(connection, page_id, RULE, result)

    stats = recheck_prior_scan_findings(connection, current_scan)

    assert stats == {"rechecked": 1, "passed": 0, "failed": 0, "inconclusive": 1}
    assert _metadata(connection, prior_id)["verification_status"] == (
        VerificationState.VERIFICATION_INCONCLUSIVE.value
    )


@pytest.mark.parametrize("result", ["PASS", "NOT_APPLICABLE"])
def test_only_exact_same_page_target_pass_can_support_resolution(
    connection: sqlite3.Connection, result: str,
) -> None:
    """N/A is not evidence that the original element was re-tested successfully."""
    _, prior_id = _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    if result == 'PASS':
        _target_pass(connection, page_id)
    else:
        repo.add_check_result(connection, page_id, RULE, result)

    stats = recheck_prior_scan_findings(connection, current_scan)
    assert stats['passed'] == int(result == 'PASS')
    assert stats['inconclusive'] == int(result != 'PASS')
    assert _metadata(connection, prior_id)["verification_status"] == (
        VerificationState.VERIFICATION_PASSED.value if result == 'PASS'
        else VerificationState.VERIFICATION_INCONCLUSIVE.value
    )


def test_success_on_another_page_or_rule_does_not_verify_prior_issue(
    connection: sqlite3.Connection,
) -> None:
    """Execution coverage must match both the prior page and its rule."""
    _, prior_id = _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    other_page_id = repo.create_page(connection, current_scan, OTHER_PAGE)
    repo.add_check_result(connection, page_id, "image-alt", "PASS")
    repo.add_check_result(connection, other_page_id, RULE, "PASS")

    assert recheck_prior_scan_findings(connection, current_scan)["inconclusive"] == 1
    assert _metadata(connection, prior_id)["verification_status"] == (
        VerificationState.VERIFICATION_INCONCLUSIVE.value
    )


@pytest.mark.parametrize("other_result", ["FAIL", "ERROR", "NEEDS_REVIEW"])
def test_unrelated_page_failure_or_error_does_not_mask_verified_resolution(
    connection: sqlite3.Connection, other_result: str,
) -> None:
    """Identical rule/selector/fingerprint failures on another page stay separate."""
    _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    other_page_id = repo.create_page(connection, current_scan, OTHER_PAGE)
    _target_pass(connection, page_id)
    if other_result == "FAIL":
        _finding(connection, other_page_id)
    else:
        repo.add_check_result(connection, other_page_id, RULE, other_result)

    assert recheck_prior_scan_findings(connection, current_scan) == {
        "rechecked": 1, "passed": 1, "failed": 0, "inconclusive": 0,
    }


@pytest.mark.parametrize(
    ("fingerprint", "selector"),
    [(FINGERPRINT, "a.changed-selector"), ("changed-fingerprint", SELECTOR)],
)
def test_same_page_prior_failure_is_still_reported(
    connection: sqlite3.Connection, fingerprint: str, selector: str,
) -> None:
    """Either a matching fingerprint or selector reproduces a same-page defect."""
    _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    _finding(connection, page_id, fingerprint=fingerprint, selector=selector)

    assert recheck_prior_scan_findings(connection, current_scan)["failed"] == 1


def test_partial_success_with_incomplete_same_page_execution_is_inconclusive(
    connection: sqlite3.Connection,
) -> None:
    """A partial PASS does not erase incomplete execution of the same page/rule."""
    _prior_finding(connection)
    current_scan = _scan(connection)
    page_id = repo.create_page(connection, current_scan, PAGE)
    repo.add_check_result(connection, page_id, RULE, "PASS")
    repo.add_check_result(connection, page_id, RULE, "NEEDS_REVIEW")

    assert recheck_prior_scan_findings(connection, current_scan)["inconclusive"] == 1


def test_public_evaluator_requires_execution_evidence() -> None:
    """External callers cannot infer success from empty finding/error collections."""
    prior = {"rule_id": RULE, "selector": SELECTOR, "url": PAGE}
    status, reason = evaluate_finding_verification(prior, {PAGE}, {}, {})

    assert status == VerificationState.VERIFICATION_INCONCLUSIVE.value
    assert "No successful execution" in reason


def test_non_object_legacy_metadata_does_not_break_recheck(
    connection: sqlite3.Connection,
) -> None:
    """Malformed legacy metadata cannot prevent recording a valid verification."""
    prior_scan = _scan(connection)
    prior_page = repo.create_page(connection, prior_scan, PAGE)
    prior_id = _finding(connection, prior_page, metadata="[]")
    current_scan = _scan(connection)
    current_page = repo.create_page(connection, current_scan, PAGE)
    _target_pass(connection, current_page)

    assert recheck_prior_scan_findings(connection, current_scan)["passed"] == 1
    assert _metadata(connection, prior_id)["verification_status"] == (
        VerificationState.VERIFICATION_PASSED.value
    )
