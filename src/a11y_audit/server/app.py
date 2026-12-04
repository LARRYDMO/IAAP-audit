"""FastAPI server for the HITL Auditor Review Workbench, SEBI profiles, VPAT & PDF export."""

from __future__ import annotations

import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

from ..db.models import init_db
from ..report.builder import _render_report_context
from ..report.standards import COMPLIANCE_PROFILES
from .branding import get_branding_profile, list_branding_profiles, upsert_branding_profile
from .review_repo import (
    bulk_upsert_review_decisions,
    list_review_queue,
    recalculate_scan_outcomes,
    upsert_review_decision,
)
from .vpat_exporter import export_vpat_docx_bytes, export_vpat_html

_STATIC_DIR = Path(__file__).resolve().parent / "static"


class ReviewDecisionIn(BaseModel):
    """Single HITL auditor review decision payload."""

    target_type: str = Field(default="finding")
    target_id: str
    decision: str
    auditor_name: str = ""
    auditor_certification_id: str = ""
    auditor_notes: str = ""
    evidence_attachments: list[Any] = Field(default_factory=list)


class BulkReviewDecisionsIn(BaseModel):
    """Bulk HITL auditor review decisions payload."""

    items: list[ReviewDecisionIn]


class RecalculateIn(BaseModel):
    """Optional compliance & branding profile overrides for recalculation."""

    compliance_profile: str | None = None
    branding_profile_id: str | None = None


class BrandingProfileIn(BaseModel):
    """Agency white-label branding profile payload."""

    id: str | None = None
    organization_name: str
    logo_file: str = ""
    primary_hex_color: str = "#0284c7"
    secondary_hex_color: str = "#0f172a"
    footer_disclaimer_text: str = ""
    contact_email: str = ""
    auditor_signature_block: str = ""


def _require_api_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> None:
    expected = os.environ.get("API_KEY", "").strip()
    if not expected:
        return
    token = (x_api_key or "").strip()
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


def create_app(db_path: str | Path | None = None) -> FastAPI:
    """Create and configure the FastAPI application."""
    resolved_db = str(db_path or os.environ.get("A11Y_DB_PATH") or "output/audit.db")
    app = FastAPI(title="A11Y Audit Enterprise Workbench", version="1.0.0")

    def _conn() -> sqlite3.Connection:
        return init_db(resolved_db)

    @app.get("/health")
    def health() -> dict[str, Any]:
        db_ok = False
        try:
            with _conn() as conn:
                conn.execute("SELECT 1").fetchone()
            db_ok = True
        except Exception:
            db_ok = False

        pw_ok = False
        try:
            import playwright.sync_api  # noqa: F401

            pw_ok = True
        except Exception:
            pw_ok = False

        ollama_ok = False
        ollama_url = os.environ.get("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        try:
            req = Request(f"{ollama_url}/api/tags", method="GET")
            with urlopen(req, timeout=2) as resp:
                ollama_ok = resp.status == 200
        except Exception:
            ollama_ok = False

        return {
            "status": "ok" if db_ok else "degraded",
            "db": db_ok,
            "playwright": pw_ok,
            "ollama": ollama_ok,
            "airgapped_mode": os.environ.get("AIRGAPPED_MODE", "false").lower() == "true",
        }

    @app.get("/", response_class=HTMLResponse)
    @app.get("/workbench", response_class=HTMLResponse)
    def workbench() -> HTMLResponse:
        html_path = _STATIC_DIR / "workbench.html"
        return HTMLResponse(html_path.read_text(encoding="utf-8"))

    @app.get("/api/scans", dependencies=[Depends(_require_api_key)])
    def api_list_scans() -> dict[str, Any]:
        with _conn() as conn:
            rows = conn.execute(
                "SELECT id, urls, status, created_at FROM scans ORDER BY id DESC LIMIT 50"
            ).fetchall()
            return {"scans": [dict(r) for r in rows]}

    @app.get("/api/compliance-profiles", dependencies=[Depends(_require_api_key)])
    def api_compliance_profiles() -> dict[str, Any]:
        return {"profiles": list(COMPLIANCE_PROFILES.values())}

    @app.get("/api/branding-profiles", dependencies=[Depends(_require_api_key)])
    def api_list_branding() -> dict[str, Any]:
        with _conn() as conn:
            return {"profiles": list_branding_profiles(conn)}

    @app.post("/api/branding-profiles", dependencies=[Depends(_require_api_key)])
    def api_upsert_branding(payload: BrandingProfileIn) -> dict[str, Any]:
        with _conn() as conn:
            return {"profile": upsert_branding_profile(conn, payload.model_dump())}

    @app.get(
        "/api/scans/{scan_id}/review-queue",
        dependencies=[Depends(_require_api_key)],
    )
    def api_review_queue(
        scan_id: int,
        criterion: str | None = Query(default=None),
        risk: str | None = Query(default=None),
        journey: str | None = Query(default=None),
        decision_status: str | None = Query(default=None),
        rule_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        with _conn() as conn:
            try:
                return list_review_queue(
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

    @app.post(
        "/api/scans/{scan_id}/review-decisions",
        dependencies=[Depends(_require_api_key)],
    )
    def api_save_decision(scan_id: int, payload: ReviewDecisionIn) -> dict[str, Any]:
        with _conn() as conn:
            try:
                saved = upsert_review_decision(
                    conn,
                    scan_id,
                    target_type=payload.target_type,
                    target_id=payload.target_id,
                    decision=payload.decision,
                    auditor_name=payload.auditor_name,
                    auditor_certification_id=payload.auditor_certification_id,
                    auditor_notes=payload.auditor_notes,
                    evidence_attachments=payload.evidence_attachments,
                )
                return {"decision": saved}
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/scans/{scan_id}/review-decisions/bulk",
        dependencies=[Depends(_require_api_key)],
    )
    def api_bulk_decisions(scan_id: int, payload: BulkReviewDecisionsIn) -> dict[str, Any]:
        with _conn() as conn:
            try:
                saved = bulk_upsert_review_decisions(
                    conn, scan_id, [item.model_dump() for item in payload.items]
                )
                return {"updated": len(saved), "decisions": saved}
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(
        "/api/scans/{scan_id}/recalculate",
        dependencies=[Depends(_require_api_key)],
    )
    def api_recalculate(
        scan_id: int,
        payload: RecalculateIn | None = None,
    ) -> dict[str, Any]:
        body = payload or RecalculateIn()
        with _conn() as conn:
            try:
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

    @app.post(
        "/api/scans/{scan_id}/export/final-pdf",
        dependencies=[Depends(_require_api_key)],
    )
    def api_export_final_pdf(
        scan_id: int,
        compliance_profile: str | None = Query(default=None),
        branding_profile_id: str | None = Query(default=None),
    ) -> Response:
        with _conn() as conn:
            try:
                ctx = recalculate_scan_outcomes(
                    conn,
                    scan_id,
                    compliance_profile=compliance_profile,
                    branding_profile_id=branding_profile_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            html_str = _render_report_context(ctx)
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp_pdf:
                pdf_path = Path(tmp_pdf.name)
            try:
                from playwright.sync_api import sync_playwright

                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    page = browser.new_page()
                    page.set_content(html_str, wait_until="load")
                    page.pdf(
                        path=str(pdf_path),
                        format="A4",
                        print_background=True,
                        margin={"top": "14mm", "bottom": "14mm", "left": "12mm", "right": "12mm"},
                    )
                    browser.close()
                return FileResponse(
                    path=str(pdf_path),
                    media_type="application/pdf",
                    filename=f"scan_{scan_id}_verified_report.pdf",
                )
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"PDF export failed: {exc}") from exc

    @app.get(
        "/api/scans/{scan_id}/export/vpat",
        dependencies=[Depends(_require_api_key)],
    )
    def api_export_vpat(
        scan_id: int,
        edition: str = Query(default="INT"),
        format: str = Query(default="docx"),
        compliance_profile: str | None = Query(default="global_full"),
        branding_profile_id: str | None = Query(default=None),
    ) -> Response:
        with _conn() as conn:
            try:
                ctx = recalculate_scan_outcomes(
                    conn,
                    scan_id,
                    compliance_profile=compliance_profile,
                    branding_profile_id=branding_profile_id,
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if format.lower() == "html":
                return HTMLResponse(export_vpat_html(ctx, edition=edition))
            data = export_vpat_docx_bytes(ctx, edition=edition)
            return Response(
                content=data,
                media_type=(
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                ),
                headers={
                    "Content-Disposition": (
                        f'attachment; filename="scan_{scan_id}_vpat_{edition.lower()}.docx"'
                    )
                },
            )

    @app.get("/api/branding-profiles/{profile_id}", dependencies=[Depends(_require_api_key)])
    def api_get_branding(profile_id: str) -> dict[str, Any]:
        with _conn() as conn:
            return {"profile": get_branding_profile(conn, profile_id)}

    return app


app = create_app()
