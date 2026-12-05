"""Overview, findings, documents, and scan-diff routes (/api/scans/{scan_id}/*)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query

from a11y_audit.checks.pdf_checker import summarize_third_party_pdf_skips
from api.state import cached_recalculate, require_api_key


def _attach_screenshot_urls(findings: list[dict[str, Any]], scan_id: int) -> None:
    """Attach safe /api/scans/{scan_id}/screenshots/{filename} URLs from evidence records."""
    for f in findings:
        shot_url = ""
        data_uri = ""
        for ev in f.get("evidence") or []:
            fp = str(ev.get("file_path") or "").strip()
            et = str(ev.get("evidence_type") or "")
            if (
                fp
                and fp.lower().endswith((".png", ".jpg", ".jpeg", ".webp"))
                and (et == "element_screenshot" or not shot_url)
            ):
                shot_url = f"/api/scans/{scan_id}/screenshots/{Path(fp).name}"
            if not data_uri and ev.get("data_uri"):
                data_uri = str(ev["data_uri"])
        f["screenshot_url"] = shot_url or data_uri


def build_findings_router(conn_factory: Callable[[], sqlite3.Connection]) -> APIRouter:
    """Create scan overview, findings, documents, and diff routes."""
    router = APIRouter(prefix="/api/scans", tags=["findings"])

    @router.get("/{scan_id}/overview", dependencies=[Depends(require_api_key)])
    def api_scan_overview(
        scan_id: int,
        compliance_profile: str | None = Query(default=None),
    ) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                ctx = cached_recalculate(
                    conn, scan_id, compliance_profile=compliance_profile
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            doc_audits = ctx.get("document_audits") or []
            pdfs_audited = sum(1 for d in doc_audits if d.get("audit_outcome") != "NOT_TESTED")
            mrq = ctx.get("manual_review_queue") or []
            pending_reviews = sum(1 for item in mrq if item.get("status") != "RESOLVED")
            journeys = (ctx.get("scope_method_box") or {}).get("journeys") or []
            journeys_impacted = sum(1 for j in journeys if (j.get("finding_count") or 0) > 0)

            criteria_out = [
                {
                    "id": cr["sc"],
                    "sc": cr["sc"],
                    "title": cr["title"],
                    "level": cr["level"],
                    "principle": cr["principle"],
                    "outcome": cr["verdict"],
                    "verdict": cr["verdict"],
                    "verdict_label": cr["verdict_label"],
                    "pages_flagged": (cr.get("coverage") or {}).get("pages_flagged", 0),
                    "fail_count": cr.get("elements_failed", 0),
                    "review_count": cr.get("elements_review", 0),
                    "quarantined_note": cr.get("quarantined_note") or "",
                    "auditor_decision": cr.get("auditor_decision"),
                }
                for cr in (ctx.get("criterion_results") or [])
            ]
            scan_meta = ctx.get("scan") or {}
            return {
                "scan": {
                    "scan_id": scan_id,
                    "target_url": (
                        scan_meta.get("urls_list", [""])[0]
                        if scan_meta.get("urls_list")
                        else scan_meta.get("urls", "")
                    ),
                    "created_at": scan_meta.get("created_at") or "",
                    "status": scan_meta.get("status") or "",
                    "auditor_verification": ctx.get("auditor_verification"),
                    "compliance_profile": ctx.get("compliance_profile"),
                    "model_used": (ctx.get("ai_metrics") or {}).get("model")
                    or ("disabled" if not ctx.get("ai_enabled") else "qwen3-vl:8b-instruct"),
                },
                "kpis": {
                    "open_fail_root_causes": ctx.get(
                        "active_open_fail_root_causes",
                        (ctx.get("report_metrics") or {}).get("open_fail_root_causes", 0),
                    ),
                    "pending_review_tasks": pending_reviews,
                    "journeys_impacted": journeys_impacted,
                    "pdfs_audited": pdfs_audited,
                    "pdfs_total": len(doc_audits),
                    "pages_inspected": (ctx.get("page_counts") or {}).get("inspected", 0),
                    "pages_total": (ctx.get("page_counts") or {}).get("selected", 0),
                },
                "verdict_grid_counts": ctx.get("verdict_grid_counts"),
                "criteria": criteria_out,
                "journeys": journeys,
                "top_5_fixes": ctx.get("top_5_fixes") or [],
                "summary": ctx.get("active_summary") or ctx.get("summary"),
                "scope_summary": ctx.get("active_scope_summary") or ctx.get("scope_summary"),
                "ai_health": {
                    "ai_enabled": bool(ctx.get("ai_enabled")),
                    "ai_metrics": ctx.get("ai_metrics") or {},
                    "ai_triage_summary": ctx.get("ai_triage_summary") or {},
                    "image_pixel_summary": ctx.get("image_pixel_summary") or {},
                    "grouped_ai_advisories": (ctx.get("grouped_ai_advisories") or [])[:50],
                },
            }

    @router.get("/{scan_id}/findings", dependencies=[Depends(require_api_key)])
    def api_scan_findings(
        scan_id: int,
        criterion: str | None = Query(default=None),
        priority: str | None = Query(default=None),
        journey: str | None = Query(default=None),
        scope: str | None = Query(default=None),
        search: str | None = Query(default=None),
    ) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                ctx = cached_recalculate(conn, scan_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            all_findings = [
                dict(f)
                for f in (
                    list(ctx.get("findings") or [])
                    + list(ctx.get("auditor_false_positives") or [])
                )
            ]
            _attach_screenshot_urls(all_findings, scan_id)
            for f in all_findings:
                f.setdefault("is_quarantined", "SUSPECTED_TEST_CONTENT" in (f.get("flags") or []))

            filtered = all_findings
            if scope == "quarantined":
                filtered = [f for f in filtered if f["is_quarantined"]]
            elif scope == "in_scope":
                filtered = [
                    f for f in filtered if not f["is_quarantined"] and f.get("in_scope", True)
                ]
            elif scope == "out_of_scope":
                filtered = [
                    f for f in filtered if not f["is_quarantined"] and not f.get("in_scope", True)
                ]
            else:
                filtered = [f for f in filtered if not f["is_quarantined"]]

            if criterion:
                c_q = criterion.strip()
                filtered = [
                    f
                    for f in filtered
                    if c_q == str(f.get("wcag_criterion") or "")
                    or c_q in (f.get("sc") or [])
                    or c_q in str(f.get("wcag_criterion") or "")
                ]
            if priority:
                p_q = priority.strip().upper()
                filtered = [f for f in filtered if str(f.get("priority") or "").upper() == p_q]
            if journey:
                j_q = journey.strip()
                filtered = [f for f in filtered if j_q in (f.get("journeys") or [])]
            if search:
                s_q = search.strip().lower()
                filtered = [
                    f
                    for f in filtered
                    if s_q in str(f.get("display_selector") or f.get("selector") or "").lower()
                    or s_q in str(f.get("url") or "").lower()
                    or s_q in str(f.get("title") or "").lower()
                    or s_q in str(f.get("rule_id") or "").lower()
                    or s_q in str(f.get("root_cause_id") or "").lower()
                    or any(
                        s_q in str(u).lower() for u in (f.get("affected_urls_list") or [])
                    )
                ]

            fix_plan = list(ctx.get("fix_plan") or [])
            rc_lookup = {str(f.get("root_cause_id") or ""): f for f in all_findings}
            for row in fix_plan:
                rc_ids = [r.strip() for r in str(row.get("root_cause_id") or "").split(",")]
                primary_f = next((rc_lookup[rid] for rid in rc_ids if rid in rc_lookup), None)
                row["primary_finding_id"] = rc_ids[0] if rc_ids else ""
                row["status"] = (
                    ((primary_f.get("auditor_decision") or {}).get("decision"))
                    if primary_f and primary_f.get("auditor_decision")
                    else ((primary_f or {}).get("finding_status") or "OPEN")
                )
                row["screenshot_url"] = (primary_f or {}).get("screenshot_url") or ""

            return {
                "scan_id": scan_id,
                "total": len(filtered),
                "quarantined_count": sum(1 for f in all_findings if f["is_quarantined"]),
                "findings": filtered,
                "fix_plan": fix_plan,
            }

    @router.get("/{scan_id}/documents", dependencies=[Depends(require_api_key)])
    def api_scan_documents(scan_id: int) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                ctx = cached_recalculate(conn, scan_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            docs = list(ctx.get("document_audits") or [])
            rows = conn.execute(
                "SELECT url, raw_details FROM document_audits WHERE scan_id = ? ORDER BY id",
                (scan_id,),
            ).fetchall()
            viewer_skips_by_domain: dict[str, list[str]] = {}
            for r in rows:
                try:
                    raw = json.loads(r["raw_details"] or "{}").get("summary", {})
                except ValueError:
                    raw = {}
                err = str(raw.get("error") or "")
                if (
                    raw.get("retrieval_status") == "NOT_RETRIEVABLE"
                    and "third-party viewer" in err.lower()
                ):
                    u = str(raw.get("url") or r["url"] or "")
                    dom = urlparse(u).netloc.lower() or "unknown"
                    viewer_skips_by_domain.setdefault(dom, []).append(u)

            return {
                "scan_id": scan_id,
                "documents": docs,
                "viewer_skips": [
                    {"domain": dom, "count": len(urls), "urls": urls}
                    for dom, urls in sorted(viewer_skips_by_domain.items())
                ],
                "viewer_skip_summaries": summarize_third_party_pdf_skips(conn, scan_id),
            }

    @router.get("/{scan_id}/diff/{other_scan_id}", dependencies=[Depends(require_api_key)])
    def api_scan_diff(scan_id: int, other_scan_id: int) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                base_ctx = cached_recalculate(conn, scan_id)
                other_ctx = cached_recalculate(conn, other_scan_id)
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            def _key(f: dict[str, Any]) -> tuple[str, str, str]:
                return (
                    str(f.get("rule_id") or ""),
                    str(f.get("wcag_criterion") or ""),
                    str(f.get("display_selector") or f.get("selector") or ""),
                )

            base_active = [
                f
                for f in (base_ctx.get("findings") or [])
                if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
                and f.get("outcome") == "FAIL"
            ]
            other_active = [
                f
                for f in (other_ctx.get("findings") or [])
                if "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
                and f.get("outcome") == "FAIL"
            ]
            base_map = {_key(f): f for f in base_active}
            other_map = {_key(f): f for f in other_active}

            resolved = [f for k, f in base_map.items() if k not in other_map]
            new_findings = [f for k, f in other_map.items() if k not in base_map]
            persisting = [f for k, f in other_map.items() if k in base_map]

            base_sc = {cr["sc"]: cr["verdict"] for cr in (base_ctx.get("criterion_results") or [])}
            other_sc = {
                cr["sc"]: cr["verdict"] for cr in (other_ctx.get("criterion_results") or [])
            }
            criterion_deltas = [
                {
                    "sc": sc,
                    "title": cr["title"],
                    "before": base_sc.get(sc, ""),
                    "after": other_sc.get(sc, ""),
                }
                for cr in (other_ctx.get("criterion_results") or [])
                if (sc := cr["sc"]) and base_sc.get(sc) != other_sc.get(sc)
            ]

            return {
                "baseline_scan_id": scan_id,
                "target_scan_id": other_scan_id,
                "summary": {
                    "fixed": len(resolved),
                    "new": len(new_findings),
                    "remaining": len(persisting),
                },
                "resolved_findings": resolved,
                "new_findings": new_findings,
                "persisting_findings": persisting,
                "criterion_deltas": criterion_deltas,
            }

    return router
