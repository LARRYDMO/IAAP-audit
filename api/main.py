"""Single-port FastAPI application serving REST/SSE /api/* and React SPA at /."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from a11y_audit.report.standards import COMPLIANCE_PROFILES
from a11y_audit.server.branding import (
    get_branding_profile,
    list_branding_profiles,
    upsert_branding_profile,
)
from api.routes.exports import build_exports_router
from api.routes.findings import build_findings_router
from api.routes.review import build_review_router
from api.routes.scans import build_scans_router
from api.state import get_db_path, open_conn, require_api_key

_REPO_ROOT = Path(__file__).resolve().parents[1]
_FRONTEND_DIST = _REPO_ROOT / "frontend" / "dist"
_LEGACY_WORKBENCH = _REPO_ROOT / "src" / "a11y_audit" / "server" / "static" / "workbench.html"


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


def create_app(db_path: str | Path | None = None) -> FastAPI:
    """Create the unified A11Y Audit Enterprise Web Dashboard & API app."""
    resolved_db = get_db_path(db_path)

    def _conn() -> sqlite3.Connection:
        return open_conn(resolved_db)

    app = FastAPI(title="A11Y Audit Enterprise Workbench", version="1.0.0")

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

    @app.get("/api/compliance-profiles", dependencies=[Depends(require_api_key)])
    def api_compliance_profiles() -> dict[str, Any]:
        return {"profiles": list(COMPLIANCE_PROFILES.values())}

    @app.get("/api/branding-profiles", dependencies=[Depends(require_api_key)])
    def api_list_branding() -> dict[str, Any]:
        with _conn() as conn:
            return {"profiles": list_branding_profiles(conn)}

    @app.post("/api/branding-profiles", dependencies=[Depends(require_api_key)])
    def api_upsert_branding(payload: BrandingProfileIn) -> dict[str, Any]:
        with _conn() as conn:
            return {"profile": upsert_branding_profile(conn, payload.model_dump())}

    @app.get("/api/branding-profiles/{profile_id}", dependencies=[Depends(require_api_key)])
    def api_get_branding(profile_id: str) -> dict[str, Any]:
        with _conn() as conn:
            return {"profile": get_branding_profile(conn, profile_id)}

    app.include_router(build_scans_router(_conn))
    app.include_router(build_findings_router(_conn))
    app.include_router(build_review_router(_conn))
    app.include_router(build_exports_router(_conn))

    @app.get("/workbench", response_class=HTMLResponse)
    def legacy_workbench() -> HTMLResponse:
        if _LEGACY_WORKBENCH.exists():
            return HTMLResponse(_LEGACY_WORKBENCH.read_text(encoding="utf-8"))
        dist_index = _FRONTEND_DIST / "index.html"
        if dist_index.exists():
            return HTMLResponse(dist_index.read_text(encoding="utf-8"))
        raise HTTPException(status_code=404, detail="Workbench UI not found")

    assets_dir = _FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

    @app.get("/", response_class=HTMLResponse)
    @app.get("/{full_path:path}", response_class=HTMLResponse)
    def spa_fallback(full_path: str = "") -> Any:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API route not found")
        if _FRONTEND_DIST.exists():
            candidate = (_FRONTEND_DIST / full_path).resolve()
            if (
                full_path
                and candidate.is_relative_to(_FRONTEND_DIST.resolve())
                and candidate.is_file()
            ):
                return FileResponse(str(candidate))
            dist_index = _FRONTEND_DIST / "index.html"
            if dist_index.exists():
                return HTMLResponse(dist_index.read_text(encoding="utf-8"))
        if _LEGACY_WORKBENCH.exists():
            return HTMLResponse(_LEGACY_WORKBENCH.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>A11Y Audit API Running</h1><p>Build frontend/dist to view UI.</p>")

    return app


app = create_app()
