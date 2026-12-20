"""Scan management & live SSE streaming routes (/api/scans/*)."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StrictBool, StrictInt

from a11y_audit.config import load_config
from a11y_audit.safety import (
    SafetyError,
    authorize_scan_target,
    is_domain_authorized,
    load_authorized_domains,
    scan_target_host,
)
from a11y_audit.scan import run_scan
from api.state import ScanJobRegistry, invalidate_scan_cache, iter_sse_events, require_api_key


class StartScanIn(BaseModel, extra="forbid"):
    """Request payload for POST /api/scans/start."""

    target_url: str = Field(..., min_length=1)
    authorize_target: StrictBool = Field(
        default=False, description="Confirm permission to scan this public website once."
    )
    compliance_profile: str = Field(default="global_full")
    enable_ai: bool = Field(default=True)
    max_concurrent_pages: StrictInt | None = Field(
        default=None, ge=1, le=10, description="Override parallel page workers for this scan."
    )
    wcag_level: Literal["AA", "AAA"] = "AA"


def _extract_model_used(config_json: str | None, conn: sqlite3.Connection, scan_id: int) -> str:
    """Resolve model name used during a scan from ai_runs or config_json."""
    try:
        row = conn.execute(
            "SELECT model_name FROM ai_runs WHERE scan_id = ? AND model_name IS NOT NULL "
            "ORDER BY id DESC LIMIT 1",
            (scan_id,),
        ).fetchone()
        if row and row[0]:
            return str(row[0])
    except sqlite3.Error:
        pass
    try:
        cfg = json.loads(config_json or "{}")
        if not isinstance(cfg, dict):
            return "unknown"
        if not cfg.get("ai_analysis_enabled") and cfg.get("execution_mode") != "full":
            return "disabled"
        return str(cfg.get("vision_model") or cfg.get("model") or "unknown")
    except ValueError:
        return "unknown"


def _scan_summary_counts(conn: sqlite3.Connection, scan_id: int) -> dict[str, int]:
    """Compute pass/fail/review criterion counts and open root causes cleanly from SQLite."""
    rows = conn.execute(
        """
        SELECT cr.criterion, cr.result
        FROM check_results cr
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.criterion IS NOT NULL
        """,
        (scan_id,),
    ).fetchall()
    by_sc: dict[str, set[str]] = {}
    for crit, res in rows:
        by_sc.setdefault(str(crit), set()).add(str(res or "").upper())

    pass_cnt = 0
    fail_cnt = 0
    review_cnt = 0
    for outcomes in by_sc.values():
        if "FAIL" in outcomes:
            fail_cnt += 1
        elif "NEEDS_REVIEW" in outcomes or "INCONCLUSIVE" in outcomes:
            review_cnt += 1
        elif "PASS" in outcomes:
            pass_cnt += 1

    open_rc_row = conn.execute(
        """
        SELECT COUNT(*) FROM (
            SELECT COALESCE(NULLIF(f.public_id, ''), CAST(f.id AS TEXT)) AS gid
            FROM findings f
            LEFT JOIN check_results cr ON cr.id = f.check_result_id
            LEFT JOIN pages p ON p.id = cr.page_id
            LEFT JOIN scan_check_results scr ON scr.id = f.scan_check_result_id
            WHERE (p.scan_id = ? OR scr.scan_id = ?)
              AND COALESCE(f.status, 'OPEN') NOT IN ('FALSE_POSITIVE', 'FIXED', 'RESOLVED')
            GROUP BY gid
        )
        """,
        (scan_id, scan_id),
    ).fetchone()
    open_root_causes = int(open_rc_row[0]) if open_rc_row else 0
    return {
        "pass_count": pass_cnt,
        "fail_count": fail_cnt,
        "review_count": review_cnt,
        "open_root_causes": open_root_causes,
    }


def build_scans_router(conn_factory: Callable[[], sqlite3.Connection]) -> APIRouter:
    """Create /api/scans router bound to conn_factory."""
    router = APIRouter(prefix="/api/scans", tags=["scans"])
    # Scan numbers belong to this dashboard's database, not to the Python process.
    jobs = ScanJobRegistry()

    @router.get("", dependencies=[Depends(require_api_key)])
    def api_list_scans() -> dict[str, Any]:
        with conn_factory() as conn:
            rows = conn.execute(
                "SELECT id, urls, status, created_at, config_json, output_dir, runtime_seconds "
                "FROM scans WHERE id IN (SELECT id FROM scans ORDER BY id DESC LIMIT 50) "
                "OR status = 'running' ORDER BY id DESC"
            ).fetchall()
            scans_out: list[dict[str, Any]] = []
            for r in rows:
                rd = dict(r)
                try:
                    urls_list = json.loads(rd.get("urls") or "[]")
                    if not isinstance(urls_list, list):
                        urls_list = [str(urls_list)]
                except ValueError:
                    urls_list = [str(rd.get("urls") or "")]
                target_url = str(urls_list[0]) if urls_list else ""
                from a11y_audit.coverage.matrix import wcag_level_for_scan

                counts = _scan_summary_counts(conn, int(rd["id"]))
                status = rd.get("status") or "pending"
                if status == "running" and jobs.get(rd["id"]) is None:
                    status = "interrupted"
                options = {}
                if status == "running":
                    cfg = json.loads(rd["config_json"])
                    options = {
                        "enable_ai": bool(cfg.get("ai_analysis_enabled")),
                        "max_concurrent_pages": cfg.get("max_concurrent_pages"),
                        "compliance_profile": cfg.get("compliance_profile", "global_full"),
                    }
                scans_out.append({
                    **options,
                    "scan_id": int(rd["id"]),
                    "id": int(rd["id"]),
                    "target_url": target_url,
                    "wcag_level": wcag_level_for_scan(conn, int(rd["id"])),
                    "urls": rd.get("urls") or "[]",
                    "created_at": rd.get("created_at") or "",
                    "status": status,
                    "pass_count": counts["pass_count"],
                    "fail_count": counts["fail_count"],
                    "review_count": counts["review_count"],
                    "open_root_causes": counts["open_root_causes"],
                    "model_used": _extract_model_used(
                        rd.get("config_json"), conn, int(rd["id"])
                    ),
                    "runtime_seconds": rd.get("runtime_seconds"),
                })
            return {"scans": scans_out}

    @router.post("/start", dependencies=[Depends(require_api_key)])
    def api_start_scan(payload: StartScanIn) -> dict[str, Any]:
        target_url = payload.target_url.strip()
        authorized = load_authorized_domains("config/authorized_domains.txt")
        try:
            host = scan_target_host(target_url)
            if not is_domain_authorized(target_url, authorized):
                if not payload.authorize_target:
                    raise SafetyError(
                        f"Domain '{host}' is not listed. Confirm permission for this scan."
                    )
                authorized = authorize_scan_target(target_url)
        except SafetyError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        with conn_factory() as conn:
            db_path = conn.execute("PRAGMA database_list").fetchone()[2]
            cfg = load_config().model_copy()
            cfg.database_path = str(db_path)
            cfg.ai_analysis_enabled = bool(payload.enable_ai)
            if payload.max_concurrent_pages is not None:
                cfg.max_concurrent_pages = payload.max_concurrent_pages
            cfg.wcag_level = payload.wcag_level
            folder = host.replace(":", "_")
            if PureWindowsPath(folder).is_reserved():
                folder = f"_{folder}"
            root = Path(cfg.output_dir)
            out_dir = root / folder
            if out_dir.resolve().parent != root.resolve():
                raise HTTPException(status_code=400, detail="Invalid scan output directory.")
            out_dir.mkdir(parents=True, exist_ok=True)
            cfg_dict = cfg.model_dump()
            cfg_dict["compliance_profile"] = payload.compliance_profile
            cfg_dict["execution_mode"] = "full" if payload.enable_ai else "deterministic"
            cfg_dict["preallocated_api_scan"] = True

            # Predict/allocate next scan row cleanly so SSE stream starts immediately
            cur = conn.execute(
                "INSERT INTO scans (urls, status, config_json, output_dir) VALUES (?, ?, ?, ?)",
                (json.dumps([target_url]), "running", json.dumps(cfg_dict), str(out_dir)),
            )
            scan_id = int(cur.lastrowid)
            job = jobs.register(scan_id, target_url)
            conn.commit()

        job.push_event(f"Starting audit for {target_url}", status="running", stage="queued")

        def _worker() -> None:
            try:
                res = run_scan(
                    [target_url],
                    cfg,
                    authorized=authorized,
                    preallocated_scan_id=scan_id,
                    output_dir=out_dir,
                    report_path=out_dir / f"scan_{scan_id}_report.pdf",
                    no_ai=not payload.enable_ai,
                    progress=lambda msg: job.push_event(msg),
                )
                with conn_factory() as c2:
                    c2.execute(
                        "UPDATE scans SET status = 'completed', runtime_seconds = ? WHERE id = ?",
                        (getattr(res, "runtime_seconds", None), scan_id),
                    )
                    c2.commit()
                invalidate_scan_cache(scan_id)
                job.finish(status="completed", message="Audit scan and PDF export completed.")
            except Exception as exc:
                with conn_factory() as c2:
                    c2.execute("UPDATE scans SET status = 'failed' WHERE id = ?", (scan_id,))
                    c2.commit()
                invalidate_scan_cache(scan_id)
                job.finish(status="error", message=f"Scan error: {exc}")

        threading.Thread(target=_worker, daemon=True).start()
        return {"scan_id": scan_id, "status": "running", "wcag_level": payload.wcag_level}

    @router.get("/{scan_id}/stream", dependencies=[Depends(require_api_key)])
    async def api_stream_scan(scan_id: int) -> StreamingResponse:
        job = jobs.get(scan_id)
        scan_row: dict[str, Any] | None = None
        if job is None:
            with conn_factory() as conn:
                row = conn.execute(
                    "SELECT id, status, runtime_seconds FROM scans WHERE id = ?",
                    (scan_id,),
                ).fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail=f"Scan {scan_id} not found")
                scan_row = dict(row)

        return StreamingResponse(
            iter_sse_events(job, scan_row),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return router
