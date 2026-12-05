"""Screenshot artifact serving and PDF/JSON/CSV/VPAT export routes."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from collections.abc import Callable
from html import escape
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, Response

from a11y_audit.report.builder import (
    _render_report_context,
    _sanitize_secrets_in_obj,
    export_jira_csv,
)
from a11y_audit.server.review_repo import recalculate_scan_outcomes
from a11y_audit.server.vpat_exporter import export_vpat_docx_bytes, export_vpat_html
from api.state import cached_recalculate, require_api_key


def _render_pdf_bytes(html_str: str) -> bytes:
    """Render HTML string to PDF bytes synchronously using Playwright Chromium."""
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
        return pdf_path.read_bytes()
    finally:
        pdf_path.unlink(missing_ok=True)


def _render_exec_summary_html(ctx: dict[str, Any]) -> str:
    """Render a compact 1-page CISO Executive Summary HTML document."""
    scan = ctx.get("scan") or {}
    target_url = (
        scan.get("urls_list", [""])[0] if scan.get("urls_list") else scan.get("urls", "")
    )
    vg = ctx.get("verdict_grid_counts") or {}
    active_open = ctx.get(
        "active_open_fail_root_causes",
        (ctx.get("report_metrics") or {}).get("open_fail_root_causes", 0),
    )
    top5 = ctx.get("top_5_fixes") or []
    journeys = (ctx.get("scope_method_box") or {}).get("journeys") or []
    ver = ctx.get("auditor_verification") or {}

    fix_rows = "".join(
        f"<tr><td>{i}</td><td>{escape(str(r.get('priority') or 'P3'))}</td>"
        f"<td>{escape(str(r.get('title') or ''))}</td>"
        f"<td>{escape(str(r.get('criteria') or ''))}</td>"
        f"<td><code>{escape(str(r.get('where') or ''))}</code></td>"
        f"<td>{escape(str(r.get('effort') or 'S'))}</td></tr>"
        for i, r in enumerate(top5, 1)
    ) or "<tr><td colspan='6'>No open failures remaining.</td></tr>"

    journey_rows = "".join(
        f"<tr><td>{escape(str(j.get('name') or ''))}</td>"
        f"<td>{escape(str(j.get('priority') or '').upper())}</td>"
        f"<td>{int(j.get('page_count') or 0)}</td>"
        f"<td>{int(j.get('finding_count') or 0)}</td></tr>"
        for j in journeys[:6]
    ) or "<tr><td colspan='4'>No user journeys defined.</td></tr>"

    return f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8">
<title>Executive Pre-Audit Summary - Scan #{scan.get('id', '')}</title>
<style>
  body {{
    font-family: system-ui, -apple-system, sans-serif;
    color: #0f172a; margin: 0; font-size: 9pt;
  }}
  h1 {{ font-size: 16pt; margin: 0 0 4px; color: #0f172a; }}
  h2 {{
    font-size: 10.5pt; margin: 12px 0 6px;
    border-bottom: 1.5px solid #0284c7; padding-bottom: 2px;
  }}
  .meta {{ color: #475569; font-size: 8pt; margin-bottom: 10px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; margin: 8px 0 12px; }}
  .kpi {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px; background: #f8fafc; }}
  .kpi strong {{ display: block; font-size: 15pt; color: #0369a1; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 8pt; margin-top: 4px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 4px 6px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; }}
</style></head>
<body>
  <h1>WCAG 2.2 AA Automated Pre-Audit — CISO Executive Summary</h1>
  <div class="meta">
    Scan #{scan.get('id', '')} &bull; Target: <code>{escape(str(target_url))}</code> &bull;
    Date: {escape(str(scan.get('created_at') or ''))} &bull;
    Status: {escape(str(ver.get('status') or 'AUTOMATED_PREAUDIT'))}
    {(' (' + escape(str(ver.get('auditor_name'))) + ')') if ver.get('auditor_name') else ''}
  </div>
  <div class="kpis">
    <div class="kpi"><strong>{active_open}</strong>Open FAIL Root Causes</div>
    <div class="kpi"><strong>{vg.get('NOT_MET', 0)}</strong>Criteria NOT MET</div>
    <div class="kpi"><strong>{vg.get('NEEDS_VERIFICATION', 0)}</strong>Criteria NEEDS REVIEW</div>
    <div class="kpi">
      <strong>{vg.get('NO_ISSUES_FOUND', 0) + vg.get('MET_CONFIRMED', 0)}</strong>Criteria PASS
    </div>
  </div>
  <h2>Top Priority Remediations</h2>
  <table><thead><tr><th>#</th><th>Priority</th><th>Fix</th><th>Criteria</th>
  <th>Where</th><th>Effort</th></tr></thead>
  <tbody>{fix_rows}</tbody></table>
  <h2>Journey Impact Summary</h2>
  <table><thead><tr><th>Journey</th><th>Priority</th><th>Pages</th><th>Findings</th></tr></thead>
  <tbody>{journey_rows}</tbody></table>
  <p class="meta" style="margin-top:12px;">
    Automated pre-audit findings; not a certification of legal conformance.
    Full methodology and evidence preserved in the complete audit package.
  </p>
</body></html>"""


def _resolve_screenshot_path(conn: sqlite3.Connection, scan_id: int, filename: str) -> Path | None:
    """Safely resolve a screenshot filename within the scan's storage directories."""
    if not filename or filename != Path(filename).name or "/" in filename or "\\" in filename:
        return None
    if ".." in filename:
        return None

    scan_row = conn.execute(
        "SELECT output_dir FROM scans WHERE id = ?", (scan_id,)
    ).fetchone()
    candidates: list[Path] = []
    if scan_row and scan_row[0]:
        out_root = Path(str(scan_row[0]))
        candidates.extend([out_root / str(scan_id), out_root])
    candidates.append(Path("output") / str(scan_id))

    # Also resolve matching evidence record inside SQLite for exact file_path verification
    ev_rows = conn.execute(
        """
        SELECT DISTINCT e.file_path
        FROM evidence e
        LEFT JOIN findings f ON f.id = e.finding_id
        LEFT JOIN check_results cr ON cr.id = f.check_result_id
        LEFT JOIN pages p ON p.id = COALESCE(e.page_id, cr.page_id)
        WHERE p.scan_id = ? AND e.file_path IS NOT NULL AND e.file_path != ''
        """,
        (scan_id,),
    ).fetchall()
    for er in ev_rows:
        fp = Path(str(er[0]))
        if fp.name == filename and fp.exists() and fp.is_file():
            return fp.resolve()

    for base in candidates:
        if not base.exists():
            continue
        base_resolved = base.resolve()
        target = (base_resolved / filename).resolve()
        if target.is_relative_to(base_resolved) and target.exists() and target.is_file():
            return target
    return None


def build_exports_router(conn_factory: Callable[[], sqlite3.Connection]) -> APIRouter:
    """Create /api/scans/{scan_id}/screenshots and /export routes."""
    router = APIRouter(prefix="/api/scans", tags=["exports"])

    @router.get("/{scan_id}/screenshots/{filename}", dependencies=[Depends(require_api_key)])
    def api_get_screenshot(scan_id: int, filename: str) -> FileResponse:
        if Path(filename).name != filename or ".." in filename:
            raise HTTPException(status_code=400, detail="Invalid screenshot filename")
        with conn_factory() as conn:
            path = _resolve_screenshot_path(conn, scan_id, filename)
            if path is None:
                raise HTTPException(status_code=404, detail="Screenshot not found")
            return FileResponse(path=str(path))

    @router.get("/{scan_id}/export/{fmt}", dependencies=[Depends(require_api_key)])
    def api_export_format(
        scan_id: int,
        fmt: str,
        compliance_profile: str | None = Query(default=None),
        branding_profile_id: str | None = Query(default=None),
    ) -> Response:
        norm = fmt.strip().lower()
        if norm == "vpat":
            with conn_factory() as conn:
                try:
                    ctx = recalculate_scan_outcomes(
                        conn,
                        scan_id,
                        compliance_profile=compliance_profile or "global_full",
                        branding_profile_id=branding_profile_id,
                    )
                except ValueError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc
                data = export_vpat_docx_bytes(ctx, edition="INT")
                return Response(
                    content=data,
                    media_type=(
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                    ),
                    headers={
                        "Content-Disposition": (
                            f'attachment; filename="scan_{scan_id}_vpat.docx"'
                        )
                    },
                )

        if norm not in {"full-pdf", "exec-summary-pdf", "json", "csv"}:
            raise HTTPException(status_code=400, detail=f"Unsupported export format: {fmt}")

        with conn_factory() as conn:
            try:
                ctx = (
                    recalculate_scan_outcomes(
                        conn,
                        scan_id,
                        compliance_profile=compliance_profile,
                        branding_profile_id=branding_profile_id,
                    )
                    if branding_profile_id
                    else cached_recalculate(conn, scan_id, compliance_profile=compliance_profile)
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc

            if norm == "json":
                clean = _sanitize_secrets_in_obj(ctx)
                return Response(
                    content=json.dumps(clean, indent=2, default=str),
                    media_type="application/json",
                    headers={
                        "Content-Disposition": f'attachment; filename="scan_{scan_id}_report.json"'
                    },
                )

            if norm == "csv":
                with tempfile.NamedTemporaryFile(suffix=".csv", delete=False) as tmp_csv:
                    csv_path = Path(tmp_csv.name)
                try:
                    export_jira_csv(ctx.get("findings") or [], csv_path)
                    csv_bytes = csv_path.read_bytes()
                finally:
                    csv_path.unlink(missing_ok=True)
                return Response(
                    content=csv_bytes,
                    media_type="text/csv; charset=utf-8",
                    headers={
                        "Content-Disposition": f'attachment; filename="scan_{scan_id}_findings.csv"'
                    },
                )

            if norm == "exec-summary-pdf":
                html_str = _render_exec_summary_html(ctx)
                try:
                    pdf_bytes = _render_pdf_bytes(html_str)
                except Exception as exc:
                    raise HTTPException(
                        status_code=500, detail=f"Executive summary PDF failed: {exc}"
                    ) from exc
                return Response(
                    content=pdf_bytes,
                    media_type="application/pdf",
                    headers={
                        "Content-Disposition": (
                            f'attachment; filename="scan_{scan_id}_exec_summary.pdf"'
                        )
                    },
                )

            # full-pdf
            html_str = _render_report_context(ctx)
            try:
                pdf_bytes = _render_pdf_bytes(html_str)
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"PDF export failed: {exc}") from exc
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f'attachment; filename="scan_{scan_id}_full_report.pdf"'
                },
            )

    @router.post("/{scan_id}/export/final-pdf", dependencies=[Depends(require_api_key)])
    def api_export_final_pdf(
        scan_id: int,
        compliance_profile: str | None = Query(default=None),
        branding_profile_id: str | None = Query(default=None),
    ) -> Response:
        with conn_factory() as conn:
            try:
                ctx = (
                    recalculate_scan_outcomes(
                        conn,
                        scan_id,
                        compliance_profile=compliance_profile,
                        branding_profile_id=branding_profile_id,
                    )
                    if branding_profile_id
                    else cached_recalculate(conn, scan_id, compliance_profile=compliance_profile)
                )
            except ValueError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            html_str = _render_report_context(ctx)
            try:
                pdf_bytes = _render_pdf_bytes(html_str)
            except Exception as exc:
                raise HTTPException(status_code=500, detail=f"PDF export failed: {exc}") from exc
            return Response(
                content=pdf_bytes,
                media_type="application/pdf",
                headers={
                    "Content-Disposition": (
                        f'attachment; filename="scan_{scan_id}_verified_report.pdf"'
                    )
                },
            )

    @router.get("/{scan_id}/export/vpat", dependencies=[Depends(require_api_key)])
    def api_export_vpat(
        scan_id: int,
        edition: str = Query(default="INT"),
        format: str = Query(default="docx"),
        compliance_profile: str | None = Query(default="global_full"),
        branding_profile_id: str | None = Query(default=None),
    ) -> Response:
        with conn_factory() as conn:
            try:
                ctx = (
                    recalculate_scan_outcomes(
                        conn,
                        scan_id,
                        compliance_profile=compliance_profile,
                        branding_profile_id=branding_profile_id,
                    )
                    if branding_profile_id
                    else cached_recalculate(conn, scan_id, compliance_profile=compliance_profile)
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

    return router
