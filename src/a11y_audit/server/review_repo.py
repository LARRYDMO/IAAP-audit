"""HITL Auditor Review Queue, Decision Persistence, and Outcome Recalculation (Phase 1)."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from typing import Any

from ..report.builder import _finding_data, _report_context
from ..report.catalogue import build_fix_plan, criterion_verdict
from ..report.standards import (
    build_sebi_readiness_summary,
    load_standards_mapping,
    resolve_compliance_profile,
)
from .branding import get_branding_profile

VALID_DECISIONS = {
    "PENDING",
    "CONFIRMED_FAIL",
    "PASS",
    "FALSE_POSITIVE",
    "NOT_APPLICABLE",
    "DEFERRED",
}
VALID_TARGET_TYPES = {"finding", "review_task", "criterion"}


def _finding_execution_keys(finding: dict[str, Any]) -> set[tuple[str, str]]:
    """Keep page and scan execution identities separate, including deduplicated occurrences."""
    keys: set[tuple[str, str]] = set()
    for item in [finding, *(finding.get("occurrences") or [])]:
        for kind, field in (("page", "check_result_id"), ("scan", "scan_check_result_id")):
            if item.get(field) is not None:
                keys.add((kind, str(item[field])))
    return keys


def _finding_criteria(finding: dict[str, Any]) -> set[str]:
    """Include related criterion references without moving the printed primary finding."""
    refs = re.findall(r"\d+\.\d+\.\d+", str(finding.get("wcag_criterion") or ""))
    refs.extend(str(value) for value in finding.get("sc") or [])
    refs.extend(str(value) for value in finding.get("related_criteria") or [])
    refs.append(str(finding.get("primary_criterion") or ""))
    return set(refs) - {""}


def _failed_executions_by_criterion(
    conn: sqlite3.Connection, scan_id: int
) -> dict[str, set[tuple[str, str]]]:
    """Raw failures remain blockers unless an accepted decision owns that exact execution."""
    rows = conn.execute(
        "SELECT 'page' AS kind, cr.id, cr.criterion FROM check_results cr "
        "JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=? AND cr.result='FAIL' "
        "UNION ALL SELECT 'scan', id, criterion FROM scan_check_results "
        "WHERE scan_id=? AND result='FAIL'",
        (scan_id, scan_id),
    ).fetchall()
    by_criterion: dict[str, set[tuple[str, str]]] = {}
    for row in rows:
        for sc in re.findall(r"\d+\.\d+\.\d+", str(row["criterion"] or "")):
            by_criterion.setdefault(sc, set()).add((str(row["kind"]), str(row["id"])))
    return by_criterion


def _decode_decision(row: sqlite3.Row) -> dict[str, Any]:
    item = dict(row)
    try:
        item["evidence_attachments"] = json.loads(item.get("evidence_attachments") or "[]")
    except ValueError:
        item["evidence_attachments"] = []
    return item


def list_review_decisions(conn: sqlite3.Connection, scan_id: int) -> list[dict[str, Any]]:
    """Return all saved review_decisions for a scan."""
    rows = conn.execute(
        "SELECT * FROM review_decisions WHERE scan_id = ? ORDER BY updated_at DESC, id DESC",
        (scan_id,),
    ).fetchall()
    return [_decode_decision(r) for r in rows]


def upsert_review_decision(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    target_type: str,
    target_id: str,
    decision: str,
    auditor_name: str = "",
    auditor_certification_id: str = "",
    auditor_notes: str = "",
    evidence_attachments: list[Any] | None = None,
) -> dict[str, Any]:
    """Create or update a single HITL review decision."""
    if target_type not in VALID_TARGET_TYPES:
        raise ValueError(f"Invalid target_type: {target_type}")
    norm_decision = decision.strip().upper()
    if norm_decision not in VALID_DECISIONS:
        raise ValueError(f"Invalid decision: {decision}")

    attachments_json = json.dumps(evidence_attachments or [])
    conn.execute(
        """
        INSERT INTO review_decisions (
            scan_id, target_type, target_id, decision,
            auditor_name, auditor_certification_id, auditor_notes,
            evidence_attachments, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(scan_id, target_type, target_id) DO UPDATE SET
            decision = excluded.decision,
            auditor_name = excluded.auditor_name,
            auditor_certification_id = excluded.auditor_certification_id,
            auditor_notes = excluded.auditor_notes,
            evidence_attachments = excluded.evidence_attachments,
            updated_at = datetime('now')
        """,
        (
            scan_id,
            target_type,
            str(target_id),
            norm_decision,
            auditor_name.strip(),
            auditor_certification_id.strip(),
            auditor_notes.strip(),
            attachments_json,
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM review_decisions WHERE scan_id = ? AND target_type = ? AND target_id = ?",
        (scan_id, target_type, str(target_id)),
    ).fetchone()
    return _decode_decision(row)


def bulk_upsert_review_decisions(
    conn: sqlite3.Connection,
    scan_id: int,
    items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Bulk-resolve multiple grouped component occurrences or findings."""
    saved: list[dict[str, Any]] = []
    for item in items:
        saved.append(
            upsert_review_decision(
                conn,
                scan_id,
                target_type=str(item.get("target_type") or "finding"),
                target_id=str(item["target_id"]),
                decision=str(item["decision"]),
                auditor_name=str(item.get("auditor_name") or ""),
                auditor_certification_id=str(item.get("auditor_certification_id") or ""),
                auditor_notes=str(item.get("auditor_notes") or ""),
                evidence_attachments=item.get("evidence_attachments") or [],
            )
        )
    return saved


def list_review_queue(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    criterion: str | None = None,
    risk: str | None = None,
    journey: str | None = None,
    decision_status: str | None = None,
    rule_id: str | None = None,
    precomputed_ctx: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return grouped NEEDS_REVIEW items and open FAIL cards with saved auditor decisions."""
    if precomputed_ctx is not None:
        ctx = precomputed_ctx
        all_findings = list(ctx.get("findings") or []) + list(
            ctx.get("auditor_false_positives") or []
        )
    else:
        findings_data, inconclusive, likely_fps, manual_reviews = _finding_data(conn, scan_id)
        ctx = _report_context(
            conn, scan_id, findings_data, inconclusive, likely_fps, manual_reviews,
            write_sidecars=False,
        )
        all_findings = list(ctx.get("findings") or [])
    decisions = {
        (d["target_type"], d["target_id"]): d for d in list_review_decisions(conn, scan_id)
    }

    items: list[dict[str, Any]] = []
    for f in all_findings:
        if "SUSPECTED_TEST_CONTENT" in (f.get("flags") or []):
            continue
        rc_id = str(f.get("root_cause_id") or f.get("id") or "")
        saved = decisions.get(("finding", rc_id)) or {}
        ev = f.get("evidence") or []
        crop_uri = next((e.get("data_uri") for e in ev if e.get("data_uri")), "")
        if not crop_uri:
            for e in ev:
                fp = str(e.get("file_path") or "")
                if fp.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
                    from pathlib import Path

                    crop_uri = f"/api/scans/{scan_id}/screenshots/{Path(fp).name}"
                    break
        items.append({
            "target_type": "finding",
            "target_id": rc_id,
            "criterion": str(f.get("primary_criterion") or f.get("wcag_criterion") or ""),
            "rule_id": str(f.get("rule_id") or ""),
            "title": str(f.get("title") or ""),
            "risk": str(f.get("severity") or "MEDIUM").upper(),
            "priority": str(f.get("priority") or "P3"),
            "outcome": str(f.get("outcome") or "FAIL"),
            "journeys": f.get("journeys") or [],
            "selector": str(f.get("display_selector") or f.get("selector") or ""),
            "dom_snippet": str(f.get("dom_snippet") or f.get("before_code") or ""),
            "screenshot_uri": crop_uri,
            "model_name": str(f.get("model_name") or ""),
            "ai_classification": str(f.get("triage_verdict") or ""),
            "ai_rationale": str(
                f.get("triage_reason") or f.get("ai_reason") or f.get("description") or ""
            ),
            "affected_urls": (
                f.get("affected_urls_list") or ([f.get("url")] if f.get("url") else [])
            ),
            "wcag_requirement": str(f.get("description") or ""),
            "decision": saved.get("decision") or "PENDING",
            "auditor_name": saved.get("auditor_name") or "",
            "auditor_certification_id": saved.get("auditor_certification_id") or "",
            "auditor_notes": saved.get("auditor_notes") or "",
            "updated_at": saved.get("updated_at") or "",
        })

    for rq in ctx.get("manual_review_queue") or []:
        rt_id = str(rq.get("review_id") or f"{rq.get('criterion')}::{rq.get('rule_id')}")
        saved = decisions.get(("review_task", rt_id)) or {}
        occs = rq.get("occurrences") or []
        rq_crop = ""
        rq_model = str(rq.get("model_name") or "")
        rq_cls = str(rq.get("ai_classification") or "")
        rq_ctx = ""
        for occ in occs:
            if not rq_crop and occ.get("screenshot_crop_b64"):
                b64 = str(occ["screenshot_crop_b64"]).strip()
                rq_crop = b64 if b64.startswith("data:image/") else f"data:image/png;base64,{b64}"
            if not rq_model and occ.get("model_name"):
                rq_model = str(occ["model_name"])
            if not rq_cls and occ.get("ai_classification"):
                rq_cls = str(occ["ai_classification"])
            if not rq_ctx and occ.get("surrounding_text"):
                rq_ctx = str(occ["surrounding_text"])
        items.append({
            "target_type": "review_task",
            "target_id": rt_id,
            "criterion": str(rq.get("criterion") or ""),
            "rule_id": str(rq.get("rule_id") or ""),
            "title": str(rq.get("title") or ""),
            "risk": str(rq.get("risk") or "MEDIUM").upper(),
            "priority": str(rq.get("priority") or "P3"),
            "outcome": "NEEDS_REVIEW",
            "journeys": rq.get("journeys") or [],
            "selector": str(rq.get("display_selector") or rq.get("selector") or ""),
            "dom_snippet": str(occs[0].get("dom_snippet") or "") if occs else "",
            "screenshot_uri": rq_crop,
            "model_name": rq_model,
            "ai_classification": rq_cls,
            "surrounding_context": rq_ctx,
            "ai_rationale": str(rq.get("ai_reason") or rq.get("reason_undecided") or ""),
            "affected_urls": sorted(
                {str(o.get("page_url") or "") for o in occs if o.get("page_url")}
            ),
            "wcag_requirement": str(rq.get("action") or rq.get("reason_undecided") or ""),
            "decision": saved.get("decision") or "PENDING",
            "auditor_name": saved.get("auditor_name") or "",
            "auditor_certification_id": saved.get("auditor_certification_id") or "",
            "auditor_notes": saved.get("auditor_notes") or "",
            "updated_at": saved.get("updated_at") or "",
        })

    total = len(items)
    resolved = sum(1 for it in items if it["decision"] != "PENDING")

    filtered = items
    if criterion:
        filtered = [it for it in filtered if criterion in it["criterion"]]
    if risk:
        filtered = [it for it in filtered if it["risk"] == risk.upper()]
    if journey:
        filtered = [it for it in filtered if journey in (it["journeys"] or [])]
    if decision_status:
        filtered = [it for it in filtered if it["decision"] == decision_status.upper()]
    if rule_id:
        filtered = [it for it in filtered if it["rule_id"] == rule_id]

    return {
        "scan_id": scan_id,
        "progress": {"resolved": resolved, "total": total},
        "items": filtered,
    }


def recalculate_scan_outcomes(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    compliance_profile: str | None = None,
    branding_profile_id: str | None = None,
) -> dict[str, Any]:
    """Merge deterministic scan results with HITL auditor overrides and compliance/branding."""
    findings_data, inconclusive, likely_fps, manual_reviews = _finding_data(conn, scan_id)
    ctx = _report_context(
        conn, scan_id, findings_data, inconclusive, likely_fps, manual_reviews,
        write_sidecars=False,
    )
    decisions = list_review_decisions(conn, scan_id)
    by_key = {(d["target_type"], d["target_id"]): d for d in decisions}
    original_findings = list(ctx.get("findings") or [])
    originally_failed = {id(f) for f in original_findings if f.get("outcome") == "FAIL"}
    failed_executions = _failed_executions_by_criterion(conn, scan_id)

    # 1. Apply finding-level overrides (move FALSE_POSITIVE / PASS / N/A out of active FAILs)
    active_findings: list[dict[str, Any]] = []
    auditor_false_positives: list[dict[str, Any]] = []
    for f in ctx.get("findings") or []:
        rc_id = str(f.get("root_cause_id") or f.get("id") or "")
        dec = by_key.get(("finding", rc_id))
        if dec and dec["decision"] != "PENDING":
            f["auditor_decision"] = dec
            if dec["decision"] == "FALSE_POSITIVE":
                f["outcome"] = "FALSE_POSITIVE"
                auditor_false_positives.append(f)
                continue
            if dec["decision"] == "PASS":
                f["outcome"] = "PASS"
            elif dec["decision"] == "NOT_APPLICABLE":
                f["outcome"] = "NOT_APPLICABLE"
            elif dec["decision"] == "CONFIRMED_FAIL":
                f["outcome"] = "FAIL"
        active_findings.append(f)

    # 2. Recompute 55-criterion Verdict Grid with auditor overrides
    standards_map = load_standards_mapping()
    for cr in ctx.get("criterion_results") or []:
        sc = str(cr["sc"])
        cr_standards = standards_map.get(sc) or {}
        cr["is_17802_clause"] = cr_standards.get("is_17802_clause", "")
        cr["gigw_3_0_guideline"] = cr_standards.get("gigw_3_0_guideline", "")
        cr["sebi_circular_relevance"] = cr_standards.get("sebi_circular_relevance", "")
        cr["en_301_549_clause"] = cr_standards.get("en_301_549_clause", "")

        # Filter out auditor-marked false positives from criterion's findings
        cr["findings"] = [
            f
            for f in (cr.get("findings") or [])
            if f.get("outcome") != "FALSE_POSITIVE"
        ]
        cr_dec = by_key.get(("criterion", sc))
        override_payload: dict[str, Any] | None = None
        if cr_dec and cr_dec["decision"] != "PENDING":
            v_map = {
                "PASS": "MET_CONFIRMED",
                "CONFIRMED_FAIL": "NOT_MET",
                "NOT_APPLICABLE": "NOT_APPLICABLE",
            }
            if cr_dec["decision"] in v_map:
                override_payload = {"verdict": v_map[cr_dec["decision"]], **cr_dec}
                cr["auditor_decision"] = cr_dec
        else:
            # If all findings under this SC were dismissed as FALSE_POSITIVE/PASS
            # and all review tasks under this SC were resolved as PASS, promote verdict
            # Include the complete recorded queue: a saved subset is not proof
            # that the criterion's other review tasks have been accepted.
            review_ids = {
                str(item.get("review_id") or f"{sc}::{item.get('rule_id')}")
                for item in ctx.get("manual_review_queue") or []
                if str(item.get("criterion") or "") == sc
            }
            review_ids.update(
                tid for tt, tid in by_key if tt == "review_task" and tid.startswith(f"{sc}::")
            )
            sc_reviews = [
                by_key.get(("review_task", tid), {"decision": "PENDING"})
                for tid in sorted(review_ids)
            ]
            confirmed_review_fail = next(
                (d for d in sc_reviews if d["decision"] == "CONFIRMED_FAIL"), None
            )
            raw_failures = (
                {
                    (execution["kind"], str(execution["id"]))
                    for execution in cr.get("failed_executions") or []
                    if execution.get("kind") in {"page", "scan"}
                    and execution.get("id") is not None
                }
                if "failed_executions" in cr
                else failed_executions.get(sc, set())
            )
            relevant = [
                f for f in original_findings
                if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
                and (sc in _finding_criteria(f) or raw_failures & _finding_execution_keys(f))
            ]
            dismissed = [
                f for f in relevant
                if id(f) in originally_failed
                and (f.get("auditor_decision") or {}).get("decision")
                in {"PASS", "FALSE_POSITIVE", "NOT_APPLICABLE"}
            ]
            dismissed_executions = {
                key for f in dismissed for key in _finding_execution_keys(f)
            }
            has_fail = any(f.get("outcome") == "FAIL" for f in relevant)
            if (
                cr["verdict"] == "NOT_MET" and dismissed and not has_fail
                and not (raw_failures - dismissed_executions)
            ):
                if confirmed_review_fail:
                    override_payload = {"verdict": "NOT_MET", **confirmed_review_fail}
                elif sc_reviews and all(d["decision"] == "PASS" for d in sc_reviews):
                    override_payload = {"verdict": "MET_CONFIRMED", **sc_reviews[0]}
                elif (
                    any(d["decision"] not in {"PASS", "NOT_APPLICABLE"} for d in sc_reviews)
                    or (not sc_reviews and (
                        cr.get("elements_review", 0) or cr.get("review_items_total", 0)
                    ))
                ):
                    override_payload = {"verdict": "NEEDS_VERIFICATION"}
                else:
                    override_payload = {"verdict": "NO_ISSUES_FOUND"}
            elif cr["verdict"] == "NEEDS_VERIFICATION" and sc_reviews:
                if confirmed_review_fail:
                    override_payload = {"verdict": "NOT_MET", **confirmed_review_fail}
                elif all(d["decision"] == "PASS" for d in sc_reviews):
                    override_payload = {"verdict": "MET_CONFIRMED", **sc_reviews[0]}
                elif all(d["decision"] == "NOT_APPLICABLE" for d in sc_reviews):
                    override_payload = {"verdict": "NOT_APPLICABLE", **sc_reviews[0]}

        if override_payload:
            outcomes = [str(f.get("outcome") or "FAIL") for f in cr["findings"]]
            verdict_info = criterion_verdict(
                outcomes, cr["coverage"], auditor_decisions=override_payload
            )
            cr["verdict"] = verdict_info["verdict"]
            cr["verdict_label"] = verdict_info["label"]
            cr["verdict_badge_class"] = verdict_info["badge_class"]
            cr["verdict_meaning"] = verdict_info["meaning"]

    # 3. Recompute verdict_grid_counts, fix_plan, top_5_fixes
    verdict_counts_raw = Counter(cr["verdict"] for cr in ctx.get("criterion_results") or [])
    ctx["verdict_grid_counts"] = {
        "NOT_MET": verdict_counts_raw.get("NOT_MET", 0),
        "NEEDS_VERIFICATION": verdict_counts_raw.get("NEEDS_VERIFICATION", 0),
        "NO_ISSUES_FOUND": verdict_counts_raw.get("NO_ISSUES_FOUND", 0),
        "MET_CONFIRMED": verdict_counts_raw.get("MET_CONFIRMED", 0),
        "NOT_APPLICABLE": verdict_counts_raw.get("NOT_APPLICABLE", 0),
        "NOT_TESTED": verdict_counts_raw.get("NOT_TESTED", 0),
        "incomplete_coverage": sum(
            1 for cr in ctx.get("criterion_results") or [] if cr.get("incomplete")
        ),
    }
    ctx["findings"] = active_findings
    ctx["fix_plan"] = build_fix_plan(active_findings)
    ctx["top_5_fixes"] = ctx["fix_plan"][:5]
    ctx["auditor_false_positives"] = auditor_false_positives
    ctx["active_open_fail_root_causes"] = sum(
        1
        for f in active_findings
        if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
        and str(f.get("outcome") or "FAIL").upper() == "FAIL"
    )

    # 4. Compliance Profile & Branding Profile
    comp_prof = resolve_compliance_profile(compliance_profile)
    if ctx.get("wcag_level") == "AAA" and comp_prof["id"] == "wcag22_aa":
        comp_prof["label"] = "WCAG 2.2 through Level AAA"
    resolved_decisions = [d for d in decisions if d["decision"] != "PENDING"]
    auditor_verified = bool(resolved_decisions)
    latest = resolved_decisions[0] if resolved_decisions else {}
    ctx["compliance_profile"] = comp_prof
    ctx["sebi_readiness_summary"] = (
        build_sebi_readiness_summary(
            ctx.get("criterion_results") or [],
            ctx["fix_plan"],
            auditor_verified=auditor_verified,
        )
        if comp_prof["show_sebi_summary"]
        else None
    )
    ctx["auditor_verification"] = {
        "status": "AUDITOR_VERIFIED" if auditor_verified else "AUTOMATED_PREAUDIT",
        "auditor_name": latest.get("auditor_name") or "",
        "auditor_certification_id": latest.get("auditor_certification_id") or "",
        "verified_at": latest.get("updated_at") or "",
        "resolved_count": len(resolved_decisions),
    }
    ctx["branding"] = get_branding_profile(conn, branding_profile_id)
    return ctx
