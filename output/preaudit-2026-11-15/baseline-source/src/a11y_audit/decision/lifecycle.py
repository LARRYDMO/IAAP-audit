"""Canonical finding lifecycle and evidence-checked, append-only transitions.

Detection results and ``remediation_verification`` browser-preview metadata remain
independent. Reports consume :func:`get_finding_lifecycle`; writers use
:func:`transition_finding` rather than inferring source repair from a preview.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .status import FindingStatus, RemediationStatus, VerificationStatus

_REMEDIATION_TRANSITIONS = {
    "NOT_STARTED": {"NOT_STARTED", "SUGGESTED", "IN_PROGRESS", "IMPLEMENTED"},
    "SUGGESTED": {"SUGGESTED", "NOT_STARTED", "IN_PROGRESS", "IMPLEMENTED"},
    "IN_PROGRESS": {"IN_PROGRESS", "NOT_STARTED", "SUGGESTED", "IMPLEMENTED"},
    "IMPLEMENTED": {"IMPLEMENTED", "IN_PROGRESS", "VERIFIED"},
    "VERIFIED": {"VERIFIED", "IMPLEMENTED", "IN_PROGRESS"},
}


def _value(row: Mapping[str, Any] | sqlite3.Row, key: str, default: Any = None) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def legacy_finding_status(value: Any) -> str:
    """Adapt historical dispositions without claiming an unproved repair."""
    raw = str(value or "OPEN").strip().upper()
    if raw in {"CONFIRMED", "FALSE_POSITIVE", "OPEN", "NEEDS_REVIEW"}:
        return raw
    return FindingStatus.NEEDS_REVIEW.value


def get_finding_lifecycle(row: Mapping[str, Any] | sqlite3.Row) -> dict[str, Any]:
    """Return the shared JSON-safe lifecycle snapshot for a finding row.

    Canonical columns are authoritative. Legacy rows have conservative defaults;
    their preview/recheck JSON never establishes implementation or verification.
    """
    finding = _value(row, "finding_status") or legacy_finding_status(_value(row, "status"))
    remediation = _value(row, "remediation_status") or (
        RemediationStatus.SUGGESTED.value
        if str(_value(row, "recommendation") or "").strip()
        else RemediationStatus.NOT_STARTED.value
    )
    verification = _value(row, "verification_status") or VerificationStatus.NOT_VERIFIED.value
    return {
        "finding_status": FindingStatus(finding).value,
        "remediation_status": RemediationStatus(remediation).value,
        "verification_status": VerificationStatus(verification).value,
        "lifecycle_updated_at": _value(row, "lifecycle_updated_at"),
    }


def validate_finding_lifecycle(state: Mapping[str, Any]) -> None:
    """Reject contradictory combinations even when each individual label is valid."""
    finding = FindingStatus(state["finding_status"])
    remediation = RemediationStatus(state["remediation_status"])
    verification = VerificationStatus(state["verification_status"])
    verified = remediation == RemediationStatus.VERIFIED
    passed = verification == VerificationStatus.PASSED
    resolved = finding == FindingStatus.RESOLVED
    if verified != passed or resolved != passed:
        raise ValueError("RESOLVED, VERIFIED and PASSED must be established together")
    if verification == VerificationStatus.PENDING and remediation != RemediationStatus.IMPLEMENTED:
        raise ValueError("Verification can be pending only after explicit implementation")
    if verification == VerificationStatus.FAILED and remediation != RemediationStatus.IMPLEMENTED:
        raise ValueError("Failed remediation verification requires explicit implementation")


def has_unique_live_target(detail: Any, selector: str) -> bool:
    """Require recorded source inspection of the exact, uniquely matched target.

    An aggregate rule PASS, snapshot preview or absent selector is insufficient.
    Axe PASS records may include several independently resolved target nodes.
    """
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except (TypeError, ValueError):
            return False
    if not isinstance(detail, dict) or not selector:
        return False
    if re.search(r":(?:nth(?:-last)?|first|last)-(?:child|of-type)|\[data-a11y-[^\]]*index",
                 selector, re.I):
        return False
    if detail.get('validation_scope') not in {'live_page', 'source_rescan', 'deployed_rescan'}:
        return False
    if 'source_applied' in detail and detail['source_applied'] is not True:
        return False
    if detail.get('selector_supported') is False:
        return False
    if detail.get('target_path') and detail['target_path'] != [selector]:
        return False
    if detail.get('selector') == selector:
        return (type(detail.get('selector_match_count')) is int
                and detail['selector_match_count'] == 1)
    nodes = detail.get('nodes')
    if not isinstance(nodes, list):
        return False
    return any(
        isinstance(node, dict) and node.get('target') == [selector]
        and node.get('selector_supported') is not False
        and type(node.get('selector_match_count')) is int
        and node['selector_match_count'] == 1
        for node in nodes
    )


def _validate_retest(
    conn: sqlite3.Connection,
    finding: sqlite3.Row,
    scan_id: int | None,
    check_ids: Sequence[int],
    scan_check_ids: Sequence[int],
) -> None:
    """Require positive same-target/rule execution after the original observation."""
    if scan_id is None or not (check_ids or scan_check_ids):
        raise ValueError("A passing verification requires a fresh scan and check evidence")
    floor = _value(finding, "implementation_scan_floor")
    if floor is None or scan_id <= floor:
        raise ValueError("Verification scan must start after the implementation was recorded")
    origin = conn.execute(
        "SELECT p.scan_id, p.url, f.selector, "
        "COALESCE(NULLIF(f.rule_id, ''), cr.rule_id) AS rule_id "
        "FROM findings f JOIN check_results cr ON f.check_result_id = cr.id "
        "JOIN pages p ON p.id = cr.page_id WHERE f.id = ?",
        (finding["id"],),
    ).fetchone()
    if origin:
        if scan_check_ids or not check_ids or scan_id <= origin["scan_id"]:
            raise ValueError("Verification evidence must come from a later matching page scan")
        occurrences = conn.execute(
            "SELECT COALESCE(p.url, o.page_url) AS url, o.selector, o.detail "
            "FROM finding_occurrences o LEFT JOIN pages p ON p.id = o.page_id "
            "WHERE o.finding_id = ?", (finding['id'],),
        ).fetchall()
        targets = [(origin['url'], origin['selector'], {})]
        for occurrence in occurrences:
            try:
                detail = json.loads(occurrence['detail'] or '{}')
            except (TypeError, ValueError):
                raise ValueError('Occurrence target evidence is invalid') from None
            targets.append((occurrence['url'], occurrence['selector'], detail))
        supplied = set(check_ids)
        exact_passes = set()
        rows = []
        for url, selector, original_detail in targets:
            if (not url or not selector or not isinstance(original_detail, dict)
                    or original_detail.get('selector_supported') is False
                    or (original_detail.get('target_path')
                        and original_detail['target_path'] != [selector])):
                raise ValueError('Occurrence target cannot be verified uniquely')
            target_rows = conn.execute(
                "SELECT cr.id, cr.result, cr.detail FROM check_results cr "
                "JOIN pages p ON p.id = cr.page_id "
                "WHERE p.scan_id = ? AND p.url = ? AND cr.rule_id = ?",
                (scan_id, url, origin['rule_id']),
            ).fetchall()
            rows.extend(target_rows)
            passes = {row['id'] for row in target_rows if row['result'] == 'PASS'
                      and has_unique_live_target(row['detail'], selector)}
            if not supplied.intersection(passes):
                raise ValueError('Every occurrence requires an exact unique live target '
                                 'PASS on its original page')
            exact_passes.update(passes)
        if not supplied <= exact_passes:
            raise ValueError('Source verification requires an exact unique live target; '
                             'aggregate, wrong-target and preview PASS evidence is insufficient')
    else:
        origin = conn.execute(
            "SELECT scr.scan_id, COALESCE(NULLIF(f.rule_id, ''), scr.rule_id) AS rule_id, s.urls "
            "FROM findings f JOIN scan_check_results scr ON f.scan_check_result_id = scr.id "
            "JOIN scans s ON s.id = scr.scan_id WHERE f.id = ?",
            (finding["id"],),
        ).fetchone()
        target = conn.execute("SELECT urls FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if (
            not origin
            or not target
            or target["urls"] != origin["urls"]
            or check_ids
            or not scan_check_ids
            or scan_id <= origin["scan_id"]
        ):
            raise ValueError("Verification evidence must come from a later matching scan")
        rows = conn.execute(
            "SELECT id, result, detail FROM scan_check_results WHERE scan_id = ? AND rule_id = ?",
            (scan_id, origin["rule_id"]),
        ).fetchall()
        supplied = set(scan_check_ids)
        # A scan-wide aggregate has no unique element target. Until its checker
        # supplies explicit source-rescan coverage, it cannot close occurrences.
        for check in rows:
            if check['id'] not in supplied:
                continue
            try:
                proof = json.loads(check['detail'] or '{}')
            except (TypeError, ValueError):
                proof = {}
            original_urls = {r['url'] for r in conn.execute(
                'SELECT url FROM pages WHERE scan_id = ?', (origin['scan_id'],))}
            current_urls = {r['url'] for r in conn.execute(
                'SELECT url FROM pages WHERE scan_id = ?', (scan_id,))}
            if (not isinstance(proof, dict)
                    or proof.get('validation_scope') not in {'source_rescan', 'deployed_rescan'}
                    or proof.get('source_applied') is not True
                    or not original_urls or original_urls != current_urls
                    or set(proof.get('verified_page_urls') or []) != original_urls):
                raise ValueError('Scan-wide source verification requires explicit page coverage')
    successful = {row["id"] for row in rows if row["result"] == "PASS"}
    if (
        not supplied
        or not supplied <= successful
        or any(row["result"] not in {"PASS", "NOT_APPLICABLE"} for row in rows)
    ):
        raise ValueError(
            "Verification requires successful checks without unresolved execution outcomes"
        )


def transition_finding(
    conn: sqlite3.Connection,
    finding_id: int,
    *,
    finding_status: str | None = None,
    remediation_status: str | None = None,
    verification_status: str | None = None,
    actor: str,
    reason: str,
    evidence_ids: Sequence[int] = (),
    implementation_reference: str | None = None,
    verified_scan_id: int | None = None,
    verification_check_ids: Sequence[int] = (),
    verification_scan_check_ids: Sequence[int] = (),
    commit: bool = True,
) -> dict[str, Any]:
    """Validate and atomically record a lifecycle transition and its evidence.

    ``IMPLEMENTED`` requires an explicit implementation reference. ``PASSED``
    requires the previous state to be implemented plus a later same-target/rule
    PASS, and sets RESOLVED/VERIFIED together. Preview results are never inputs.
    Reopening a resolved finding resets stale verification unless explicitly set.
    """
    if not actor.strip() or not reason.strip():
        raise ValueError("Lifecycle changes require an actor and reason")
    finding_status = FindingStatus(finding_status.upper()).value if finding_status else None
    remediation_status = (
        RemediationStatus(remediation_status.upper()).value if remediation_status else None
    )
    verification_status = (
        VerificationStatus(verification_status.upper()).value if verification_status else None
    )
    row = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    if row is None:
        from .occurrences import get_finding_redirect

        redirect = get_finding_redirect(conn, finding_id)
        if redirect and redirect["canonical_finding_id"] is not None:
            raise ValueError(
                f"Finding {finding_id} was consolidated into {redirect['canonical_finding_id']}; "
                f"use finding ID {redirect['canonical_finding_id']}"
            )
        raise ValueError(f"Unknown finding: {finding_id}")
    previous = get_finding_lifecycle(row)
    current = dict(previous)
    for key, value in (
        ("finding_status", finding_status),
        ("remediation_status", remediation_status),
        ("verification_status", verification_status),
    ):
        if value is not None:
            current[key] = str(value).upper()
    if remediation_status in {"NOT_STARTED", "SUGGESTED", "IN_PROGRESS", "IMPLEMENTED"}:
        if previous["finding_status"] == "RESOLVED" and finding_status is None:
            current["finding_status"] = "OPEN"
        if verification_status is None and (
            remediation_status != previous["remediation_status"] or implementation_reference
        ):
            current["verification_status"] = "NOT_VERIFIED"
    if finding_status and finding_status != "RESOLVED" and previous["finding_status"] == "RESOLVED":
        if remediation_status is None:
            current["remediation_status"] = RemediationStatus.IMPLEMENTED.value
        if verification_status is None:
            current["verification_status"] = VerificationStatus.NOT_VERIFIED.value
    if verification_status == VerificationStatus.FAILED:
        if previous["remediation_status"] not in {"IMPLEMENTED", "VERIFIED"}:
            raise ValueError("Failed remediation verification requires explicit implementation")
        if finding_status is None:
            current["finding_status"] = FindingStatus.OPEN.value
        if remediation_status is None:
            current["remediation_status"] = RemediationStatus.IMPLEMENTED.value
    if (
        current["remediation_status"] == RemediationStatus.IMPLEMENTED
        and previous["remediation_status"]
        not in {RemediationStatus.IMPLEMENTED, RemediationStatus.VERIFIED}
        and not (implementation_reference or "").strip()
    ):
        raise ValueError("Implementation requires an explicit source change reference")
    if current["verification_status"] == VerificationStatus.PASSED:
        if previous["remediation_status"] not in {
            RemediationStatus.IMPLEMENTED,
            RemediationStatus.VERIFIED,
        }:
            raise ValueError("A suggested or unimplemented fix cannot pass verification")
        _validate_retest(
            conn,
            row,
            verified_scan_id,
            verification_check_ids,
            verification_scan_check_ids,
        )
        if finding_status not in {None, "RESOLVED"} or remediation_status not in {None, "VERIFIED"}:
            raise ValueError("Passing verification must resolve and verify the finding")
        current.update(finding_status="RESOLVED", remediation_status="VERIFIED")
    validate_finding_lifecycle(current)
    if (
        current["remediation_status"]
        not in _REMEDIATION_TRANSITIONS[previous["remediation_status"]]
    ):
        raise ValueError("Invalid remediation transition")
    if previous["finding_status"] == "FALSE_POSITIVE" and current["finding_status"] == "RESOLVED":
        raise ValueError(
            "A false positive is not a repaired finding; reopen it before verification"
        )
    ids = sorted(set(evidence_ids))
    if ids:
        placeholders = ",".join("?" for _ in ids)
        found = conn.execute(
            f"SELECT id FROM evidence WHERE finding_id = ? AND id IN ({placeholders})",
            (finding_id, *ids),
        ).fetchall()
        if len(found) != len(ids):
            raise ValueError("Evidence references must belong to the finding")
    current["lifecycle_updated_at"] = datetime.now(UTC).isoformat()
    implementation_floor = _value(row, "implementation_scan_floor")
    if current["remediation_status"] == "IMPLEMENTED" and (
        previous["remediation_status"] not in {"IMPLEMENTED", "VERIFIED"}
        or (implementation_reference or "").strip()
    ):
        implementation_floor = conn.execute("SELECT COALESCE(MAX(id), 0) FROM scans").fetchone()[0]
    # Savepoints preserve the caller's transaction and avoid partially written history.
    if not commit and not conn.in_transaction:
        conn.execute("BEGIN")
    with _savepoint(conn, "finding_lifecycle"):
        conn.execute(
            "UPDATE findings SET finding_status = ?, remediation_status = ?, "
            "verification_status = ?, "
            "lifecycle_updated_at = ?, status = ?, implementation_scan_floor = ? WHERE id = ?",
            (
                current["finding_status"],
                current["remediation_status"],
                current["verification_status"],
                current["lifecycle_updated_at"],
                current["finding_status"],
                implementation_floor,
                finding_id,
            ),
        )
        conn.execute(
            "INSERT INTO finding_lifecycle_events "
            "(finding_id, previous_state, current_state, actor, reason, evidence_ids, "
            "implementation_reference, verified_scan_id, verification_check_ids, "
            "verification_scan_check_ids) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                finding_id,
                json.dumps(previous),
                json.dumps(current),
                actor,
                reason,
                json.dumps(ids),
                implementation_reference,
                verified_scan_id,
                json.dumps(list(verification_check_ids)),
                json.dumps(list(verification_scan_check_ids)),
            ),
        )
    if commit:
        conn.commit()
    return current


class _savepoint:
    """Small transaction scope that does not commit a surrounding scan batch."""

    def __init__(self, conn: sqlite3.Connection, name: str) -> None:
        self.conn, self.name = conn, name

    def __enter__(self) -> None:
        self.conn.execute(f"SAVEPOINT {self.name}")

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if exc_type:
            self.conn.execute(f"ROLLBACK TO {self.name}")
        self.conn.execute(f"RELEASE {self.name}")


def get_finding_history(conn: sqlite3.Connection, finding_id: int) -> list[dict[str, Any]]:
    """Return chronological, immutable-by-service lifecycle observations."""
    return [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM finding_lifecycle_events WHERE finding_id = ? ORDER BY id",
            (finding_id,),
        )
    ]
