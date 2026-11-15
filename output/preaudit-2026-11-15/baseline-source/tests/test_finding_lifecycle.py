"""Lifecycle consistency and safe migration using isolated databases only."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from a11y_audit.db import repo
from a11y_audit.db.models import SCHEMA, init_db
from a11y_audit.decision.lifecycle import (
    get_finding_history,
    get_finding_lifecycle,
    transition_finding,
    validate_finding_lifecycle,
)
from a11y_audit.decision.verification import recheck_prior_scan_findings

URL = "https://example.test/page"
RULE = "link-name"


@pytest.fixture
def conn(tmp_path: Path):
    connection = init_db(tmp_path / "lifecycle.db")
    yield connection
    connection.close()


def _finding(conn: sqlite3.Connection, **kwargs) -> tuple[int, int]:
    scan = repo.create_scan(conn, [URL], {}, "unused")
    page = repo.create_page(conn, scan, URL)
    check = repo.add_check_result(conn, page, RULE, "FAIL")
    finding = repo.add_finding(
        conn,
        "fingerprint",
        "Link has no name",
        check_result_id=check,
        rule_id=RULE,
        selector="#link",
        **kwargs,
    )
    return scan, finding


def _state(conn: sqlite3.Connection, finding: int) -> dict:
    return get_finding_lifecycle(
        conn.execute("SELECT * FROM findings WHERE id = ?", (finding,)).fetchone()
    )


def _implemented(conn: sqlite3.Connection, finding: int) -> None:
    transition_finding(
        conn,
        finding,
        remediation_status="IMPLEMENTED",
        actor="reviewer",
        reason="Source updated",
        implementation_reference="commit:example-change",
    )


def _retest(conn: sqlite3.Connection, result="PASS", url=URL, rule=RULE) -> tuple[int, int]:
    scan = repo.create_scan(conn, [URL], {}, "unused")
    page = repo.create_page(conn, scan, url)
    return scan, repo.add_check_result(
        conn,
        page,
        rule,
        result,
        detail=json.dumps(
            {
                "selector": "#link",
                "selector_match_count": 1,
                "validation_scope": "live_page",
            }
        ),
    )


def test_preview_pass_does_not_mean_source_implemented(conn):
    _, finding = _finding(
        conn,
        recommendation="Add a name",
        remediation_verification=json.dumps(
            {
                "status": "PASS",
                "verification_status": "VERIFIED",
                "source_applied": False,
            }
        ),
    )
    state = _state(conn, finding)
    assert (state["finding_status"], state["remediation_status"], state["verification_status"]) == (
        "OPEN",
        "SUGGESTED",
        "NOT_VERIFIED",
    )
    assert len(get_finding_history(conn, finding)) == 1


def test_canonical_columns_are_authoritative_over_legacy_disposition(conn):
    _, finding = _finding(conn, status="AI_ERROR")
    conn.execute("UPDATE findings SET status = 'LIKELY_FALSE_POSITIVE' WHERE id = ?", (finding,))
    assert _state(conn, finding)["finding_status"] == "NEEDS_REVIEW"
    assert (
        get_finding_lifecycle(
            {"status": "RESOLVED", "remediation_verification": '{"status":"PASS"}'}
        )["verification_status"]
        == "NOT_VERIFIED"
    )


@pytest.mark.parametrize(
    "state",
    [
        ("OPEN", "VERIFIED", "PASSED"),
        ("RESOLVED", "SUGGESTED", "PASSED"),
        ("RESOLVED", "IMPLEMENTED", "NOT_VERIFIED"),
        ("OPEN", "SUGGESTED", "PENDING"),
        ("OPEN", "SUGGESTED", "FAILED"),
    ],
)
def test_inconsistent_state_combinations_are_invalid(state):
    with pytest.raises(ValueError):
        validate_finding_lifecycle(
            dict(
                zip(
                    ("finding_status", "remediation_status", "verification_status"),
                    state,
                    strict=True,
                )
            )
        )


def test_suggestion_cannot_pass_or_resolve_and_invalid_changes_have_no_history(conn):
    _, finding = _finding(conn, recommendation="Give link a name")
    for change in (
        {"verification_status": "PASSED"},
        {"finding_status": "RESOLVED"},
        {"remediation_status": "VERIFIED"},
        {"remediation_status": "IMPLEMENTED"},
    ):
        with pytest.raises(ValueError):
            transition_finding(conn, finding, actor="test", reason="Invalid claim", **change)
    assert len(get_finding_history(conn, finding)) == 1
    assert _state(conn, finding)["remediation_status"] == "SUGGESTED"


def test_explicit_implementation_and_fresh_success_resolve_together(conn):
    _, finding = _finding(conn)
    evidence = repo.add_evidence(
        conn, "html_snippet", finding_id=finding, content="Original failure"
    )
    _implemented(conn, finding)
    scan, check = _retest(conn)
    state = transition_finding(
        conn,
        finding,
        verification_status="PASSED",
        actor="scan",
        reason="Fresh rule PASS",
        verified_scan_id=scan,
        verification_check_ids=[check],
        evidence_ids=[evidence],
    )
    assert (state["finding_status"], state["remediation_status"], state["verification_status"]) == (
        "RESOLVED",
        "VERIFIED",
        "PASSED",
    )
    assert (
        conn.execute("SELECT status FROM findings WHERE id = ?", (finding,)).fetchone()[0]
        == "RESOLVED"
    )
    history = get_finding_history(conn, finding)
    assert len(history) == 3
    assert json.loads(history[-1]["verification_check_ids"]) == [check]
    assert (
        conn.execute("SELECT content FROM evidence WHERE id = ?", (evidence,)).fetchone()[0]
        == "Original failure"
    )


@pytest.mark.parametrize(
    "invalid", ["old_scan", "wrong_url", "wrong_rule", "mixed_error", "mixed_fail"]
)
def test_verification_requires_fresh_matching_unambiguous_execution(conn, invalid):
    _, finding = _finding(conn)
    if invalid == "old_scan":
        scan, check = _retest(conn)
        _implemented(conn, finding)
    else:
        _implemented(conn, finding)
        scan, check = _retest(
            conn,
            url=URL + "/other" if invalid == "wrong_url" else URL,
            rule="other-rule" if invalid == "wrong_rule" else RULE,
        )
        if invalid in {"mixed_error", "mixed_fail"}:
            page = conn.execute("SELECT id FROM pages WHERE scan_id = ?", (scan,)).fetchone()[0]
            repo.add_check_result(conn, page, RULE, "ERROR" if invalid == "mixed_error" else "FAIL")
    with pytest.raises(ValueError):
        transition_finding(
            conn,
            finding,
            verification_status="PASSED",
            actor="scan",
            reason="Unproved",
            verified_scan_id=scan,
            verification_check_ids=[check],
        )
    assert _state(conn, finding)["verification_status"] == "NOT_VERIFIED"


def test_failed_verification_keeps_finding_and_original_evidence(conn):
    _, finding = _finding(conn)
    evidence = repo.add_evidence(conn, "html_snippet", finding_id=finding, content="Original DOM")
    _implemented(conn, finding)
    transition_finding(
        conn,
        finding,
        verification_status="FAILED",
        actor="reviewer",
        reason="Still reproducible",
        evidence_ids=[evidence],
    )
    assert _state(conn, finding)["finding_status"] == "OPEN"
    assert _state(conn, finding)["remediation_status"] == "IMPLEMENTED"
    assert _state(conn, finding)["verification_status"] == "FAILED"
    assert (
        conn.execute("SELECT content FROM evidence WHERE id = ?", (evidence,)).fetchone()[0]
        == "Original DOM"
    )


def test_false_positive_is_a_disposition_not_repair(conn):
    _, finding = _finding(conn)
    transition_finding(
        conn, finding, finding_status="FALSE_POSITIVE", actor="reviewer", reason="Named control"
    )
    assert _state(conn, finding)["finding_status"] == "FALSE_POSITIVE"
    assert _state(conn, finding)["verification_status"] == "NOT_VERIFIED"


def test_scan_level_finding_can_be_verified_with_fresh_scan_check(conn):
    scan = repo.create_scan(conn, [URL], {}, "unused")
    repo.create_page(conn, scan, URL)
    check = repo.add_scan_check_result(conn, scan, "consistent-navigation", "FAIL")
    finding = repo.add_finding(
        conn,
        "scan-fingerprint",
        "Inconsistent navigation",
        scan_check_result_id=check,
        rule_id="consistent-navigation",
    )
    _implemented(conn, finding)
    retest = repo.create_scan(conn, [URL], {}, "unused")
    repo.create_page(conn, retest, URL)
    success = repo.add_scan_check_result(
        conn,
        retest,
        "consistent-navigation",
        "PASS",
        detail=json.dumps(
            {
                "validation_scope": "source_rescan",
                "source_applied": True,
                "verified_page_urls": [URL],
            }
        ),
    )
    state = transition_finding(
        conn,
        finding,
        verification_status="PASSED",
        actor="scan",
        reason="Fresh cross-page PASS",
        verified_scan_id=retest,
        verification_scan_check_ids=[success],
    )
    assert state["finding_status"] == "RESOLVED"


def test_unrelated_evidence_cannot_change_state_or_history(conn):
    _, finding = _finding(conn)
    _, other = _finding(conn)
    evidence = repo.add_evidence(conn, "html", finding_id=other, content="Different issue")
    with pytest.raises(ValueError, match="belong"):
        transition_finding(
            conn,
            finding,
            finding_status="CONFIRMED",
            actor="auditor",
            reason="Wrong evidence",
            evidence_ids=[evidence],
        )
    assert _state(conn, finding)["finding_status"] == "OPEN"
    assert len(get_finding_history(conn, finding)) == 1


def test_recheck_records_observations_without_promoting_unimplemented_suggestion(conn):
    _, finding = _finding(conn, recommendation="Add a name")
    scan, _ = _retest(conn)
    assert recheck_prior_scan_findings(conn, scan)["passed"] == 1
    assert _state(conn, finding)["verification_status"] == "NOT_VERIFIED"
    assert _state(conn, finding)["finding_status"] == "OPEN"
    observations = conn.execute("SELECT * FROM finding_verification_observations").fetchall()
    assert len(observations) == 1
    assert observations[0]["outcome"] == "Verification passed"


def test_recheck_can_verify_explicit_implementation(conn):
    _, finding = _finding(conn)
    _implemented(conn, finding)
    scan, _ = _retest(conn)
    assert recheck_prior_scan_findings(conn, scan)["passed"] == 1
    assert _state(conn, finding)["finding_status"] == "RESOLVED"
    assert _state(conn, finding)["verification_status"] == "PASSED"


def test_legacy_migration_is_idempotent_and_preserves_links_and_evidence(tmp_path):
    path = tmp_path / "legacy.db"
    legacy_schema = SCHEMA
    for line in (
        "    finding_status TEXT NOT NULL DEFAULT 'OPEN',\n",
        "    remediation_status TEXT NOT NULL DEFAULT 'NOT_STARTED',\n",
        "    verification_status TEXT NOT NULL DEFAULT 'NOT_VERIFIED',\n",
        "    lifecycle_updated_at TEXT,\n",
        "    implementation_scan_floor INTEGER,\n",
    ):
        legacy_schema = legacy_schema.replace(line, "")
    legacy_schema = legacy_schema.replace(
        "'NEEDS_REVIEW', 'NOT_TESTED', 'ERROR', 'SKIPPED', 'AI_ERROR'",
        "'LEGACY_UNUSED'",
    )
    old = sqlite3.connect(path)
    old.executescript(legacy_schema)
    old.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    old.execute("INSERT INTO pages (id, scan_id, url) VALUES (2, 1, ?)", (URL,))
    old.execute(
        "INSERT INTO check_results (id, page_id, rule_id, result) VALUES (3, 2, ?, 'FAIL')", (RULE,)
    )
    metadata = '{"status":"PASS","verification_status":"VERIFIED","source_applied":false}'
    old.execute(
        "INSERT INTO findings (id, check_result_id, fingerprint, title, status, recommendation, "
        "remediation_verification) "
        "VALUES (4, 3, 'original', 'Original', 'RESOLVED', 'Suggestion', ?)",
        (metadata,),
    )
    old.execute(
        "INSERT INTO evidence (id, finding_id, evidence_type, content) "
        "VALUES (5, 4, 'html', 'Original evidence')"
    )
    old.commit()
    old.close()
    for _ in range(2):
        migrated = init_db(path)
        row = migrated.execute("SELECT * FROM findings WHERE id = 4").fetchone()
        assert row["check_result_id"] == 3
        assert row["status"] == "RESOLVED"
        assert row["remediation_verification"] == metadata
        assert get_finding_lifecycle(row)["finding_status"] == "NEEDS_REVIEW"
        assert get_finding_lifecycle(row)["remediation_status"] == "SUGGESTED"
        assert get_finding_lifecycle(row)["verification_status"] == "NOT_VERIFIED"
        assert (
            migrated.execute("SELECT content FROM evidence WHERE id = 5").fetchone()[0]
            == "Original evidence"
        )
        assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
        assert migrated.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        history = get_finding_history(migrated, 4)
        assert len(history) == 1
        assert json.loads(history[0]["previous_state"])["remediation_verification"] == metadata
        assert (
            migrated.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE name = 'finding_lifecycle_v1'"
            ).fetchone()[0]
            == 1
        )
        migrated.close()


def test_implementation_history_has_explicit_reference(conn):
    _, finding = _finding(conn)
    _implemented(conn, finding)
    history = get_finding_history(conn, finding)
    assert history[-1]["implementation_reference"] == "commit:example-change"
    assert datetime.fromisoformat(_state(conn, finding)["lifecycle_updated_at"]) <= datetime.now(
        UTC
    )


def test_deferred_transition_respects_caller_rollback(conn):
    _, finding = _finding(conn)
    transition_finding(
        conn,
        finding,
        finding_status="CONFIRMED",
        actor="auditor",
        reason="Batch change",
        commit=False,
    )
    assert _state(conn, finding)["finding_status"] == "CONFIRMED"
    conn.rollback()
    assert _state(conn, finding)["finding_status"] == "OPEN"
    assert len(get_finding_history(conn, finding)) == 1
