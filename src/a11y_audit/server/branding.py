"""Agency white-labeling and branding profile persistence (Phase 4)."""

from __future__ import annotations

import sqlite3
from typing import Any
from uuid import uuid4

DEFAULT_BRANDING: dict[str, Any] = {
    "id": "default",
    "organization_name": "A11Y Audit Pre-Audit Tool",
    "logo_file": "",
    "primary_hex_color": "#0284c7",
    "secondary_hex_color": "#0f172a",
    "footer_disclaimer_text": (
        "Automated accessibility pre-audit report. Not a formal WCAG 2.2 conformance certificate."
    ),
    "contact_email": "",
    "auditor_signature_block": "",
}


def list_branding_profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Return all saved agency branding profiles."""
    rows = conn.execute(
        "SELECT * FROM branding_profiles ORDER BY updated_at DESC, organization_name"
    ).fetchall()
    return [dict(r) for r in rows]


def get_branding_profile(conn: sqlite3.Connection, profile_id: str | None) -> dict[str, Any]:
    """Return a branding profile by ID, falling back to DEFAULT_BRANDING."""
    if not profile_id or profile_id == "default":
        return dict(DEFAULT_BRANDING)
    row = conn.execute("SELECT * FROM branding_profiles WHERE id = ?", (profile_id,)).fetchone()
    return dict(row) if row else dict(DEFAULT_BRANDING)


def upsert_branding_profile(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """Create or update an agency branding profile."""
    pid = str(payload.get("id") or f"brand_{uuid4().hex[:10]}")
    org = str(payload.get("organization_name") or "").strip() or "Accessibility Consultancy"
    logo_file = str(payload.get("logo_file") or "")
    primary = str(payload.get("primary_hex_color") or "#0284c7")
    secondary = str(payload.get("secondary_hex_color") or "#0f172a")
    footer = str(payload.get("footer_disclaimer_text") or "")
    email = str(payload.get("contact_email") or "")
    sig = str(payload.get("auditor_signature_block") or "")
    conn.execute(
        """
        INSERT INTO branding_profiles (
            id, organization_name, logo_file, primary_hex_color, secondary_hex_color,
            footer_disclaimer_text, contact_email, auditor_signature_block, updated_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))
        ON CONFLICT(id) DO UPDATE SET
            organization_name = excluded.organization_name,
            logo_file = excluded.logo_file,
            primary_hex_color = excluded.primary_hex_color,
            secondary_hex_color = excluded.secondary_hex_color,
            footer_disclaimer_text = excluded.footer_disclaimer_text,
            contact_email = excluded.contact_email,
            auditor_signature_block = excluded.auditor_signature_block,
            updated_at = datetime('now')
        """,
        (pid, org, logo_file, primary, secondary, footer, email, sig),
    )
    conn.commit()
    return get_branding_profile(conn, pid)
