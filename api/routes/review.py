"""HITL Auditor review queue, decision persistence, and recalculation routes."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from a11y_audit.server.review_repo import (
    bulk_upsert_review_decisions,
    recalculate_scan_outcomes,
    upsert_review_decision,
)
from api.state import cached_review_queue, invalidate_scan_cache, require_api_key


class ReviewDecisionIn(BaseModel):
    """Single HITL auditor review decision payload (supports iaap_id/notes and legacy keys)."""

    target_type: str = Field(default="finding")
    target_id: str
    decision: str
    auditor_name: str = ""
    iaap_id: str = ""
    auditor_certification_id: str = ""
    notes: str = ""
    auditor_notes: str = ""
    evidence_attachments: list[Any] = Field(default_factory=list)


class BulkReviewDecisionsIn(BaseModel):
    """Bulk HITL auditor review decisions payload."""

    items: list[ReviewDecisionIn]


class RecalculateIn(BaseModel):
    """Optional compliance & branding profile overrides for recalculation."""

    compliance_profile: str | None = None
    branding_profile_id: str | None = None


def build_review_router(conn_factory: Callable[[], sqlite3.Connection]) -> APIRouter:
    """Create /api/scans/{scan_id}/review-* and recalculate routes."""
    router = APIRouter(prefix="/api/scans", tags=["review"])

    @router.get("/{scan_id}/review-queue", dependencies=[Depends(require_api_key)])
    def api_review_queue(
        scan_id: int,
        criterion: str | None = Query(default=None),
        risk: str | None = Query(default=None),
        journey: str | None = Query(default=None),
        decision_status: str | None = Query(default=None),
        rule_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                return cached_review_queue(
                    conn,
                    scan_id,
                    criterion=criterion,
                    risk=risk,
                    journey=journey,
                    decision_status=decision_status,
                    rule_id=rule_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/{scan_id}/review-decisions", dependencies=[Depends(require_api_key)])
    def api_save_decision(scan_id: int, payload: ReviewDecisionIn) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                saved = upsert_review_decision(
                    conn,
                    scan_id,
                    target_type=payload.target_type,
                    target_id=payload.target_id,
                    decision=payload.decision,
                    auditor_name=payload.auditor_name,
                    auditor_certification_id=(
                        payload.iaap_id or payload.auditor_certification_id
                    ),
                    auditor_notes=(payload.notes or payload.auditor_notes),
                    evidence_attachments=payload.evidence_attachments,
                )
                invalidate_scan_cache(scan_id)
                ctx = recalculate_scan_outcomes(conn, scan_id)
                return {
                    "decision": saved,
                    "verdict_grid_counts": ctx["verdict_grid_counts"],
                    "open_fail_root_causes": ctx.get(
                        "active_open_fail_root_causes",
                        (ctx.get("report_metrics") or {}).get("open_fail_root_causes", 0),
                    ),
                }
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/{scan_id}/review-decisions/bulk", dependencies=[Depends(require_api_key)])
    def api_bulk_decisions(scan_id: int, payload: BulkReviewDecisionsIn) -> dict[str, Any]:
        with conn_factory() as conn:
            try:
                items = [
                    {
                        "target_type": item.target_type,
                        "target_id": item.target_id,
                        "decision": item.decision,
                        "auditor_name": item.auditor_name,
                        "auditor_certification_id": (
                            item.iaap_id or item.auditor_certification_id
                        ),
                        "auditor_notes": (item.notes or item.auditor_notes),
                        "evidence_attachments": item.evidence_attachments,
                    }
                    for item in payload.items
                ]
                saved = bulk_upsert_review_decisions(conn, scan_id, items)
                invalidate_scan_cache(scan_id)
                return {"updated": len(saved), "decisions": saved}
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/{scan_id}/recalculate", dependencies=[Depends(require_api_key)])
    def api_recalculate(
        scan_id: int,
        payload: RecalculateIn | None = None,
    ) -> dict[str, Any]:
        body = payload or RecalculateIn()
        with conn_factory() as conn:
            try:
                invalidate_scan_cache(scan_id)
                ctx = recalculate_scan_outcomes(
                    conn,
                    scan_id,
                    compliance_profile=body.compliance_profile,
                    branding_profile_id=body.branding_profile_id,
                )
                return {
                    "scan_id": scan_id,
                    "verdict_grid_counts": ctx["verdict_grid_counts"],
                    "fix_plan_count": len(ctx["fix_plan"]),
                    "auditor_false_positives_count": len(ctx["auditor_false_positives"]),
                    "auditor_verification": ctx["auditor_verification"],
                    "compliance_profile": ctx["compliance_profile"],
                    "sebi_readiness_summary": ctx["sebi_readiness_summary"],
                }
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

    return router
