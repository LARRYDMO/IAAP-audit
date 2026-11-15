"""Observed page execution coverage, independent from accessibility outcomes."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urldefrag

UNUSABLE = {"BLOCKED_ERROR", "BLANK", "BLANK_CANVAS_ONLY", "FAILED"}
PARTIAL_RENDER = {"EMBEDDED_DOCUMENT_OPAQUE", "OPAQUE", "PARTIAL"}


def url_identity(url: str) -> str:
    """Retain query-distinct identity without publishing the query or credentials."""
    return hashlib.sha256(urldefrag(url)[0].encode()).hexdigest()


def begin_page_execution(
    scan_id: int,
    page_id: int,
    url: str,
    *,
    mode: str,
    required_stages: list[str],
    journey_membership: str = "UNKNOWN",
) -> dict[str, Any]:
    """Start a fresh execution observation before navigation/checks."""
    return {
        "schema_version": 1,
        "scan_id": scan_id,
        "page_id": page_id,
        "requested_url": url,
        "requested_url_hash": url_identity(url),
        "final_url": None,
        "accepted_final_url_hash": None,
        "audit_mode": mode,
        "required_stages": list(required_stages),
        "completed_stages": [],
        "failed_stages": {},
        "skipped_stages": {},
        "navigation_attempted": True,
        "loaded": False,
        "render_quality": "UNKNOWN",
        "status": "pending",
        "journey_membership": journey_membership,
        "started_at": datetime.now(UTC).isoformat(),
    }


def execution_coverage(observation: dict[str, Any]) -> str:
    """FULL means the configured automated pipeline ran, never full conformance."""
    status = str(observation.get("status") or "pending").lower()
    if status.startswith("skipped"):
        return "SKIPPED"
    if observation.get("legacy"):
        return {"pending": "NOT_ATTEMPTED", "error": "FAILED"}.get(status, "UNKNOWN")
    completed = set(observation.get("completed_stages") or [])
    if not observation.get("navigation_attempted") and not completed:
        return "NOT_ATTEMPTED"
    quality = str(observation.get("render_quality") or "UNKNOWN").upper()
    http_status = observation.get("http_status")
    if (type(http_status) is int and http_status >= 400) or observation.get(
        "page_state"
    ) == "FAILED":
        return "FAILED"
    if not observation.get("loaded") or quality in UNUSABLE:
        return "FAILED"
    required = set(observation.get("required_stages") or [])
    if (
        status == "completed"
        and observation.get("audit_mode") in {"deterministic", "full"}
        and quality not in PARTIAL_RENDER | {"UNKNOWN"}
        and observation.get("page_state") != "PARTIAL"
        and required
        and required <= completed
        and not observation.get("failed_stages")
        and not observation.get("skipped_stages")
    ):
        return "FULL"
    return "PARTIAL" if completed else "FAILED"


def mark_execution_stage(
    observation: dict[str, Any],
    stage: str,
    *,
    error: str | None = None,
) -> None:
    """Record actual stage completion or a bounded diagnostic failure."""
    if error is None:
        if stage not in observation["completed_stages"]:
            observation["completed_stages"].append(stage)
    else:
        observation["failed_stages"][stage] = error


def record_page_execution(
    conn: sqlite3.Connection,
    scan_id: int,
    page_id: int,
    observation: dict[str, Any],
) -> None:
    """Persist only into the active scan; keep previous executions as evidence."""
    row = conn.execute(
        "SELECT p.scan_id,s.status FROM pages p JOIN scans s ON s.id=p.scan_id WHERE p.id=?",
        (page_id,),
    ).fetchone()
    if row is None or row[0] != scan_id or row[1] == "completed":
        raise ValueError("Execution observations require a page in the active scan")
    value = {key: item for key, item in observation.items() if not key.startswith("_")}
    value["coverage"] = execution_coverage(value)
    value["updated_at"] = datetime.now(UTC).isoformat()
    content = json.dumps(value, sort_keys=True)
    if evidence_id := observation.get("_evidence_id"):
        cursor = conn.execute(
            "UPDATE evidence SET content=? WHERE id=? AND page_id=? "
            "AND evidence_type='page_execution'",
            (content, evidence_id, page_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("Execution observation identity was lost")
    else:
        cursor = conn.execute(
            "INSERT INTO evidence(page_id,evidence_type,content) VALUES (?,'page_execution',?)",
            (page_id, content),
        )
        observation["_evidence_id"] = cursor.lastrowid


def load_page_execution(conn: sqlite3.Connection, scan_id: int) -> dict[int, dict[str, Any]]:
    """Read-only load; missing historical evidence always remains unknown."""
    rows = conn.execute(
        "SELECT id,url,status,render_quality,in_scope,journeys FROM pages WHERE scan_id=?",
        (scan_id,),
    ).fetchall()
    result = {
        row["id"]: {
            "schema_version": 1,
            "legacy": True,
            "scan_id": scan_id,
            "page_id": row["id"],
            "requested_url": row["url"],
            "requested_url_hash": url_identity(row["url"]),
            "final_url": None,
            "accepted_final_url_hash": None,
            "status": row["status"],
            "render_quality": row["render_quality"] or "UNKNOWN",
            "navigation_attempted": row["status"] in {"completed", "error"},
            "loaded": None if row["status"] == "completed" else False,
            "audit_mode": "UNKNOWN",
            "required_stages": [],
            "completed_stages": [],
            "failed_stages": {},
            "skipped_stages": {},
            "journey_membership": "UNKNOWN",
            "_current_journey_membership": (
                "MATCHED" if row['in_scope'] else "OUTSIDE"
            ) if row['in_scope'] is not None else "UNKNOWN",
        }
        for row in rows
    }
    memberships = {
        page_id: value.pop('_current_journey_membership') for page_id, value in result.items()
    }
    for page_id, content in conn.execute(
        "SELECT e.page_id,e.content FROM evidence e JOIN pages p ON p.id=e.page_id "
        "WHERE p.scan_id=? AND e.evidence_type='page_execution' ORDER BY e.id",
        (scan_id,),
    ):
        try:
            value = json.loads(content)
            if (
                isinstance(value, dict)
                and value.get("schema_version") == 1
                and value.get("scan_id") == scan_id
                and value.get("page_id") == page_id
            ):
                value["status"] = result[page_id]["status"]
                value['journey_membership'] = memberships[page_id]
                result[page_id] = value
        except (TypeError, ValueError):
            continue
    for value in result.values():
        value["coverage"] = execution_coverage(value)
    return result


def summarize_page_execution(records: dict[int, dict[str, Any]], candidate_count: int) -> dict:
    """Keep candidate, navigation and audit-completeness denominators separate."""
    values = list(records.values())
    coverages = [execution_coverage(value) for value in values]
    return {
        "candidate_count": candidate_count,
        "page_records": len(values),
        "attempted": sum(bool(v.get("navigation_attempted")) for v in values),
        "loaded": sum(v.get("loaded") is True for v in values),
        "loaded_unknown": sum(v.get("loaded") is None for v in values),
        "fully_audited": coverages.count("FULL"),
        "partially_audited": coverages.count("PARTIAL"),
        "failed": coverages.count("FAILED"),
        "skipped": coverages.count("SKIPPED"),
        "unknown": coverages.count("UNKNOWN"),
        "not_attempted": coverages.count("NOT_ATTEMPTED"),
        "journey_matched": sum(v.get("journey_membership") == "MATCHED" for v in values),
        "outside_journey": sum(v.get("journey_membership") == "OUTSIDE" for v in values),
        "meaning": "FULL covers the configured automated pipeline, not all WCAG requirements.",
    }
