"""Append-only AI suggestion review states; no finding lifecycle side effects."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..db import repo

STATES = {
    "GENERATED",
    "PENDING_REVIEW",
    "ACCEPTED",
    "REJECTED",
    "NEEDS_MORE_EVIDENCE",
    "EXPIRED_OR_INVALIDATED",
}


def _evidence_binding(conn: Any, evidence_ids: list[int]) -> dict[str, str | None]:
    binding = {}
    for evidence_id in evidence_ids:
        row = conn.execute('SELECT content,sha256,file_path FROM evidence WHERE id=?',
                           (evidence_id,)).fetchone()
        if row is None:
            binding[str(evidence_id)] = None
            continue
        actual_file_hash = None
        if row['file_path']:
            try:
                actual_file_hash = hashlib.sha256(Path(row['file_path']).read_bytes()).hexdigest()
            except OSError:
                actual_file_hash = 'UNAVAILABLE'
        binding[str(evidence_id)] = hashlib.sha256(
            json.dumps([*row, actual_file_hash], sort_keys=True).encode()).hexdigest()
    return binding


def record_advisory(
    conn: Any,
    finding_id: int,
    *,
    kind: str,
    suggestion: Any,
    evidence_ids: list[int],
    model: str | None = None,
) -> int:
    """Bind generated content to the exact persisted finding and supplied evidence."""
    finding = conn.execute("SELECT id FROM findings WHERE id=?", (finding_id,)).fetchone()
    if finding is None:
        raise ValueError("Unknown advisory finding")
    for evidence_id in evidence_ids:
        row = conn.execute("SELECT finding_id FROM evidence WHERE id=?", (evidence_id,)).fetchone()
        if row is None or row[0] != finding_id:
            raise ValueError("Advisory references must belong to the finding")
    value = {
        "schema_version": 1,
        "finding_id": finding_id,
        "kind": kind,
        "suggestion": suggestion,
        "evidence_ids": sorted(set(evidence_ids)),
        'evidence_binding': _evidence_binding(conn, evidence_ids),
        "model": model,
        "state": "GENERATED",
        "created_at": datetime.now(UTC).isoformat(),
        "reviewer": None,
        "verified_remediation": False,
    }
    evidence_id = repo.add_evidence(
        conn,
        "ai_advisory",
        finding_id=finding_id,
        content=json.dumps(value),
        sha256=hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest(),
    )
    _event(
        conn,
        evidence_id,
        finding_id,
        "PENDING_REVIEW",
        actor="advisory-engine",
        reason="Generated suggestion awaiting independent review",
    )
    return evidence_id


def _event(
    conn: Any, advisory_id: int, finding_id: int, state: str, *, actor: str, reason: str
) -> None:
    repo.add_evidence(
        conn,
        "ai_advisory_review",
        finding_id=finding_id,
        content=json.dumps(
            {
                "schema_version": 1,
                "advisory_id": advisory_id,
                "state": state,
                "actor": actor,
                "reason": reason,
                "created_at": datetime.now(UTC).isoformat(),
            }
        ),
    )


def review_advisory(conn: Any, advisory_id: int, state: str, *, reviewer: str, reason: str) -> None:
    """Record an explicit review; accepting advice cannot resolve a detector result."""
    if (
        state not in STATES - {"GENERATED", "PENDING_REVIEW"}
        or not reviewer.strip()
        or not reason.strip()
    ):
        raise ValueError("An explicit review state, reviewer and reason are required")
    row = conn.execute(
        "SELECT finding_id FROM evidence WHERE id=? AND evidence_type='ai_advisory'", (advisory_id,)
    ).fetchone()
    if row is None:
        raise ValueError("Unknown advisory")
    _event(conn, advisory_id, row["finding_id"], state, actor=reviewer, reason=reason)
    conn.commit()


def load_advisories(conn: Any, scan_id: int) -> dict:
    """Use recorded events only; historical recommendations are not fabricated reviews."""
    rows = conn.execute(
        "SELECT e.id,e.evidence_type,e.content FROM evidence e "
        "JOIN findings f ON f.id=e.finding_id "
        "LEFT JOIN check_results cr ON cr.id=f.check_result_id "
        "LEFT JOIN pages p ON p.id=cr.page_id "
        "LEFT JOIN scan_check_results scr ON scr.id=f.scan_check_result_id "
        "WHERE (p.scan_id=? OR scr.scan_id=?) AND e.evidence_type IN "
        "('ai_advisory','ai_advisory_review') ORDER BY e.id",
        (scan_id, scan_id),
    )
    suggestions = {}
    invalid = 0
    for row in rows:
        try:
            value = json.loads(row["content"])
            if row["evidence_type"] == "ai_advisory":
                suggestions[row["id"]] = {**value, "advisory_id": row["id"], "history": []}
            elif value.get("advisory_id") in suggestions and value.get("state") in STATES:
                item = suggestions[value["advisory_id"]]
                item["history"].append(value)
                item["state"] = value["state"]
                item["reviewer"] = (
                    value["actor"]
                    if value["state"] not in {"GENERATED", "PENDING_REVIEW"}
                    else None
                )
        except (TypeError, ValueError, KeyError):
            invalid += 1
    values = list(suggestions.values())
    for value in values:
        current_binding = _evidence_binding(conn, value.get('evidence_ids') or [])
        if value.get('evidence_binding') != current_binding:
            value['recorded_state'] = value['state']
            value['state'] = 'EXPIRED_OR_INVALIDATED'
            value['invalidation_reason'] = 'Supplied evidence changed or is no longer available'
            value['reviewer'] = None
    return {
        "schema_version": 1,
        "suggestions": values,
        "state_counts": dict(Counter(v["state"] for v in values)),
        "generated": len(values),
        "review_decisions": sum(
            len([e for e in v["history"] if e["state"] not in {"GENERATED", "PENDING_REVIEW"}])
            for v in values
        ),
        "invalid_records": invalid,
        "meaning": "Advisory review states are separate from detector and repair verification.",
    }
