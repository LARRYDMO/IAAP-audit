"""Durable capture accounting, separate from content-image inventory."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from datetime import UTC, datetime
from typing import Any

from ..crawler.execution import url_identity
from ..db import repo


def capture_association_error(conn: Any, page_id: int, page: Any) -> str | None:
    """Reject a known navigation away from the accepted audited document."""
    row = conn.execute(
        "SELECT content FROM evidence WHERE page_id=? AND evidence_type='page_execution' "
        "ORDER BY id DESC LIMIT 1", (page_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        observation = json.loads(row[0])
        accepted = observation.get("accepted_final_url_hash")
    except (TypeError, ValueError, AttributeError):
        return None
    observed = getattr(page, "url", None)
    if accepted and (not isinstance(observed, str) or url_identity(observed) != accepted):
        return "Page changed from the accepted audit document during capture"
    expected_epoch = observation.get("accepted_document_epoch")
    if type(expected_epoch) in {int, float}:
        try:
            observed_epoch = page.evaluate("() => performance.timeOrigin")
        except Exception:
            observed_epoch = None
        if observed_epoch != expected_epoch:
            return "Document changed from the accepted navigation execution during capture"
    return None


def record_capture(
    conn: Any,
    page_id: int,
    *,
    page: Any,
    purpose: str,
    status: str,
    attempted: bool,
    selector: str = "",
    finding_id: int | None = None,
    reason: str = "",
    data: bytes | None = None,
    path: str | None = None,
    state: dict | None = None,
    started_at: str | None = None,
    retain_inline: bool = True,
) -> int:
    """Record one real attempt or explicit skip with its page/state association."""
    if status not in {"CAPTURED", "FAILED", "SKIPPED", "UNSUPPORTED", "TIMED_OUT"}:
        raise ValueError("Unknown capture status")
    if status == "CAPTURED" and (not attempted or not data):
        raise ValueError("Captured status requires actual screenshot bytes")
    if status == "CAPTURED":
        from PIL import Image

        try:
            with Image.open(io.BytesIO(data)) as screenshot:
                screenshot.verify()
        except (OSError, ValueError, TypeError):
            status, reason, data = "FAILED", "Invalid screenshot image bytes", None
    row = conn.execute("SELECT scan_id,url FROM pages WHERE id=?", (page_id,)).fetchone()
    if row is None:
        raise ValueError("Capture requires an existing page")
    observed_url = getattr(page, "url", "")
    observed_url = observed_url if isinstance(observed_url, str) else ""
    association_error = capture_association_error(conn, page_id, page)
    if status == "CAPTURED" and association_error:
        status, reason, data = "FAILED", association_error, None
    viewport = getattr(page, "viewport_size", None)
    viewport = viewport if isinstance(viewport, dict) else None
    browser = getattr(getattr(getattr(page, "context", None), "browser", None), "version", None)
    browser = browser if isinstance(browser, str) else None
    now = datetime.now(UTC).isoformat()
    value = {
        "schema_version": 1,
        "scan_id": row["scan_id"],
        "page_id": page_id,
        "finding_id": finding_id,
        "page_url_hash": url_identity(row["url"]),
        "observed_url_hash": url_identity(observed_url) if observed_url else None,
        "purpose": purpose,
        "selector": selector,
        "state": state or {},
        "viewport": viewport,
        "browser_version": browser,
        "status": status,
        "attempted": attempted,
        "reason": reason,
        "artifact_path": path,
        "sha256": hashlib.sha256(data).hexdigest() if data else None,
        "started_at": started_at or now,
        "finished_at": now,
    }
    if status == "CAPTURED" and data and path is None and not retain_inline:
        value["retention"] = "MEMORY_ONLY"
        value["retention_reason"] = (
            "Original measurement pixels were sampled in memory and not retained "
            "to protect form and editable content."
        )
    if status == "CAPTURED" and data and path is None and retain_inline:
        value["inline_evidence_id"] = repo.add_evidence(
            conn,
            "screenshot_frame",
            page_id=page_id,
            finding_id=finding_id,
            content="data:image/png;base64," + base64.b64encode(data).decode("ascii"),
            sha256=value["sha256"],
        )
    return repo.add_evidence(
        conn, "capture_attempt", page_id=page_id, finding_id=finding_id, content=json.dumps(value)
    )


def load_capture_accounting(conn: Any, scan_id: int) -> dict:
    """Read records without inventing missing historical attempts."""
    records = []
    invalid = 0
    for row in conn.execute(
        "SELECT e.content FROM evidence e JOIN pages p ON p.id=e.page_id "
        "WHERE p.scan_id=? AND e.evidence_type='capture_attempt' ORDER BY e.id",
        (scan_id,),
    ):
        try:
            value = json.loads(row[0])
            if not isinstance(value, dict) or value.get("scan_id") != scan_id:
                raise ValueError("Invalid capture association")
            records.append(value)
        except (TypeError, ValueError):
            invalid += 1
    attempted = sum(r.get("attempted") is True for r in records)
    captured = sum(r.get("status") == "CAPTURED" for r in records)
    failed = sum(r.get("attempted") is True and r.get("status") != "CAPTURED" for r in records)
    return {
        "schema_version": 1,
        "records": records,
        "record_count": len(records),
        "attempted": attempted,
        "captured": captured,
        "failed_attempts": failed,
        "not_attempted": len(records) - attempted,
        "invalid_records": invalid,
        "reconciles": attempted == captured + failed,
        "historical_accounting": "RECORDED_ATTEMPTS" if records else "UNKNOWN",
        "meaning": "Individual screenshot attempts; retries count separately. "
        "Content-image inventory has a separate denominator.",
    }
