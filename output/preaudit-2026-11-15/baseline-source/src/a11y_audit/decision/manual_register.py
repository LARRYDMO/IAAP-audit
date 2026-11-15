"""Persistent human audit observations with evidence and status-change history."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from .lifecycle import _savepoint
from .status import ManualObservationStatus


def _decode(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    for key in ("evidence", "verification_evidence"):
        result[key] = json.loads(result[key])
    return result


def _evidence(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, str):
        value = [{"description": value}] if value.strip() else []
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError("Evidence must be text or a list of structured evidence objects")
    # Round-trip now, before touching the database, to reject non-JSON values.
    return json.loads(json.dumps(value))


def get_manual_observation(conn: sqlite3.Connection, observation_id: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM manual_observations WHERE id = ?", (observation_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown manual observation: {observation_id}")
    return _decode(row)


def get_manual_observations(
    conn: sqlite3.Connection,
    scan_id: int | None = None,
) -> list[dict[str, Any]]:
    """List the whole register, or observations explicitly associated with a scan."""
    query = "SELECT * FROM manual_observations"
    rows = (
        conn.execute(query + " ORDER BY created_at, id")
        if scan_id is None
        else conn.execute(
            query + " WHERE scan_id = ? ORDER BY created_at, id",
            (scan_id,),
        )
    )
    return [_decode(row) for row in rows]


def create_manual_observation(
    conn: sqlite3.Connection,
    *,
    description: str,
    url: str,
    wcag_criterion: str,
    evidence: str | list[dict[str, Any]],
    severity: str,
    actor: str,
    status: str = "OPEN",
    assigned_reviewer: str | None = None,
    remediation_notes: str = "",
    scan_id: int | None = None,
    observation_id: str | None = None,
) -> dict[str, Any]:
    """Record an observation; historical imports cannot enter as freshly FIXED."""
    state = ManualObservationStatus(status.upper()).value
    if state == ManualObservationStatus.FIXED:
        raise ValueError("FIXED requires a later verification of an existing observation")
    if not all(value.strip() for value in (description, url, wcag_criterion, severity, actor)):
        raise ValueError("Description, URL, criterion, severity and actor are required")
    initial_evidence = _evidence(evidence)
    if not initial_evidence:
        raise ValueError("An observation requires evidence")
    now = datetime.now(UTC).isoformat()
    observation_id = observation_id or f"MANUAL-{uuid4().hex}"
    with _savepoint(conn, "manual_observation"):
        conn.execute(
            "INSERT INTO manual_observations (id, scan_id, description, url, wcag_criterion, "
            "evidence, severity, status, assigned_reviewer, remediation_notes, "
            "created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                observation_id,
                scan_id,
                description,
                url,
                wcag_criterion,
                json.dumps(initial_evidence),
                severity,
                state,
                assigned_reviewer,
                remediation_notes,
                now,
                now,
            ),
        )
        current = get_manual_observation(conn, observation_id)
        conn.execute(
            "INSERT INTO manual_observation_events (observation_id, current_state, actor, reason) "
            "VALUES (?, ?, ?, ?)",
            (observation_id, json.dumps(current), actor, "Observation recorded"),
        )
    conn.commit()
    return current


def update_manual_observation(
    conn: sqlite3.Connection,
    observation_id: str,
    *,
    actor: str,
    reason: str,
    status: str | None = None,
    verification_evidence: list[dict[str, Any]] | None = None,
    **changes: Any,
) -> dict[str, Any]:
    """Append a status/edit event; FIXED needs dated evidence newer than the record.

    Each verification object needs ``observed_at`` (ISO-8601 with timezone) and
    a nonempty ``description``, ``reference`` or ``evidence``. A previous proof
    cannot be reused to claim a newly verified repair.
    """
    allowed = {
        "description",
        "url",
        "wcag_criterion",
        "evidence",
        "severity",
        "assigned_reviewer",
        "remediation_notes",
    }
    if changes.keys() - allowed:
        raise ValueError(f"Unknown observation fields: {sorted(changes.keys() - allowed)}")
    if not actor.strip() or not reason.strip():
        raise ValueError("Observation changes require an actor and reason")
    previous = get_manual_observation(conn, observation_id)
    current = {**previous, **changes}
    current["status"] = ManualObservationStatus(
        status.upper() if status else previous["status"]
    ).value
    current["evidence"] = _evidence(current["evidence"])
    if not current["evidence"] or not all(
        str(current[key] or "").strip()
        for key in ("description", "url", "wcag_criterion", "severity")
    ):
        raise ValueError("Required observation fields and evidence cannot be empty")
    now = datetime.now(UTC)
    if verification_evidence is not None:
        current["verification_evidence"] = _evidence(verification_evidence)
    if current["status"] == "FIXED" and (
        previous["status"] != "FIXED"
        or verification_evidence is not None
        or bool(changes.keys() & {"description", "url", "wcag_criterion", "evidence", "severity"})
    ):
        proofs = current["verification_evidence"]
        if not proofs or proofs == previous["verification_evidence"]:
            raise ValueError("FIXED requires fresh verification evidence")
        prior_time = datetime.fromisoformat(previous["updated_at"])
        for proof in proofs:
            try:
                observed = datetime.fromisoformat(str(proof["observed_at"]).replace("Z", "+00:00"))
                timely = observed.tzinfo is not None and prior_time < observed <= now
            except (KeyError, ValueError, TypeError):
                timely = False
            if not timely or not any(
                str(proof.get(key) or "").strip()
                for key in ("description", "reference", "evidence")
            ):
                raise ValueError(
                    "FIXED needs dated, fresh verification evidence with a description/reference"
                )
    current["updated_at"] = now.isoformat()
    with _savepoint(conn, "manual_observation"):
        conn.execute(
            "UPDATE manual_observations SET description = ?, url = ?, wcag_criterion = ?, "
            "evidence = ?, "
            "severity = ?, status = ?, assigned_reviewer = ?, remediation_notes = ?, "
            "verification_evidence = ?, updated_at = ? WHERE id = ?",
            (
                current["description"],
                current["url"],
                current["wcag_criterion"],
                json.dumps(current["evidence"]),
                current["severity"],
                current["status"],
                current["assigned_reviewer"],
                current["remediation_notes"],
                json.dumps(current["verification_evidence"]),
                current["updated_at"],
                observation_id,
            ),
        )
        conn.execute(
            "INSERT INTO manual_observation_events "
            "(observation_id, previous_state, current_state, actor, reason) VALUES (?, ?, ?, ?, ?)",
            (observation_id, json.dumps(previous), json.dumps(current), actor, reason),
        )
    conn.commit()
    return current


def get_manual_observation_history(
    conn: sqlite3.Connection,
    observation_id: str,
) -> list[dict[str, Any]]:
    """Retain the complete earlier observations, proof and disposition changes."""
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM manual_observation_events WHERE observation_id = ? ORDER BY id",
            (observation_id,),
        )
    ]
