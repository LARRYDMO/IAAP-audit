"""Human register proof requirements and immutable observation history."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.decision.manual_register import (
    create_manual_observation,
    get_manual_observation,
    get_manual_observation_history,
    get_manual_observations,
    update_manual_observation,
)


@pytest.fixture
def conn(tmp_path):
    connection = init_db(tmp_path / "manual.db")
    yield connection
    connection.close()


def _observation(conn, **kwargs):
    return create_manual_observation(
        conn,
        description="Navigation state is not announced",
        url="https://example.test/",
        wcag_criterion="4.1.2",
        evidence="Original screen-reader observation",
        severity="HIGH",
        actor="auditor",
        **kwargs,
    )


def test_new_observation_has_required_fields_and_cannot_start_fixed(conn):
    observation = _observation(conn, assigned_reviewer="reviewer")
    assert observation["id"].startswith("MANUAL-")
    assert observation["status"] == "OPEN"
    assert observation["assigned_reviewer"] == "reviewer"
    assert observation["verification_evidence"] == []
    assert get_manual_observations(conn) == [observation]
    with pytest.raises(ValueError, match="later verification"):
        _observation(conn, status="FIXED")
    assert len(get_manual_observations(conn)) == 1


@pytest.mark.parametrize(
    "proof",
    [
        None,
        [],
        [{"description": "No date"}],
        [{"observed_at": "2000-01-01T00:00:00+00:00", "description": "Stale evidence"}],
        [{"observed_at": "2099-01-01T00:00:00+00:00", "description": "Future evidence"}],
    ],
)
def test_fixed_requires_new_dated_verification_evidence(conn, proof):
    observation = _observation(conn)
    with pytest.raises(ValueError):
        update_manual_observation(
            conn,
            observation["id"],
            status="FIXED",
            actor="auditor",
            reason="Unproved claim",
            verification_evidence=proof,
        )
    assert get_manual_observation(conn, observation["id"])["status"] == "OPEN"
    assert len(get_manual_observation_history(conn, observation["id"])) == 1


def test_verified_fix_retains_original_observation_and_all_status_changes(conn):
    observation = _observation(conn)
    progress = update_manual_observation(
        conn,
        observation["id"],
        status="IN_PROGRESS",
        actor="developer",
        reason="Working on fix",
        remediation_notes="Source change submitted",
    )
    proof = [
        {
            "observed_at": datetime.now(UTC).isoformat(),
            "description": "Expanded state now announced",
        }
    ]
    fixed = update_manual_observation(
        conn,
        observation["id"],
        status="FIXED",
        actor="auditor",
        reason="Fresh manual retest",
        verification_evidence=proof,
    )
    assert fixed["status"] == "FIXED"
    assert fixed["evidence"] == observation["evidence"]
    assert fixed["updated_at"] > progress["updated_at"]
    history = get_manual_observation_history(conn, observation["id"])
    assert [json.loads(row["current_state"])["status"] for row in history] == [
        "OPEN",
        "IN_PROGRESS",
        "FIXED",
    ]
    assert json.loads(history[-1]["previous_state"])["status"] == "IN_PROGRESS"
    update_manual_observation(
        conn, observation["id"], status="NOT_VERIFIED", actor="auditor", reason="Page changed"
    )
    with pytest.raises(ValueError, match="fresh"):
        update_manual_observation(
            conn,
            observation["id"],
            status="FIXED",
            actor="auditor",
            reason="Reused proof",
            verification_evidence=proof,
        )


def test_register_rejects_invalid_labels_and_cleared_evidence(conn):
    observation = _observation(conn)
    for changes in ({"status": "PASS"}, {"evidence": []}, {"unknown_field": "value"}):
        with pytest.raises(ValueError):
            update_manual_observation(
                conn, observation["id"], actor="auditor", reason="Edit", **changes
            )
    assert len(get_manual_observation_history(conn, observation["id"])) == 1


def test_timezone_naive_verification_is_not_fresh_proof(conn):
    observation = _observation(conn)
    proof = [
        {
            "observed_at": (datetime.now(UTC) + timedelta(seconds=1))
            .replace(tzinfo=None)
            .isoformat(),
            "reference": "manual retest note",
        }
    ]
    with pytest.raises(ValueError, match="dated"):
        update_manual_observation(
            conn,
            observation["id"],
            actor="auditor",
            reason="Missing timezone",
            status="FIXED",
            verification_evidence=proof,
        )
