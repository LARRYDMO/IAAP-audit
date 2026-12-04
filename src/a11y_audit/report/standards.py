"""Regulatory standards mapping (IS 17802, GIGW 3.0, EN 301 549) and compliance profiles."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[3]
_MAPPING_PATH = _REPO_ROOT / "catalogue" / "standards_mapping.json"

COMPLIANCE_PROFILES: dict[str, dict[str, Any]] = {
    "wcag22_aa": {
        "id": "wcag22_aa",
        "label": "WCAG 2.2 AA Only",
        "show_is_17802": False,
        "show_gigw": False,
        "show_en_301_549": False,
        "show_sebi_summary": False,
    },
    "india_sebi": {
        "id": "india_sebi",
        "label": "India SEBI / IS 17802 + GIGW 3.0",
        "show_is_17802": True,
        "show_gigw": True,
        "show_en_301_549": False,
        "show_sebi_summary": True,
    },
    "eu_eaa": {
        "id": "eu_eaa",
        "label": "EU EAA / EN 301 549",
        "show_is_17802": False,
        "show_gigw": False,
        "show_en_301_549": True,
        "show_sebi_summary": False,
    },
    "global_full": {
        "id": "global_full",
        "label": "Global Full Matrix",
        "show_is_17802": True,
        "show_gigw": True,
        "show_en_301_549": True,
        "show_sebi_summary": True,
    },
}


def resolve_compliance_profile(profile: str | None) -> dict[str, Any]:
    """Normalize a compliance profile key or display label to its config dict."""
    raw = (profile or "wcag22_aa").strip().lower()
    aliases = {
        "wcag 2.2 aa only": "wcag22_aa",
        "wcag22_aa": "wcag22_aa",
        "india sebi / is 17802 + gigw 3.0": "india_sebi",
        "india_sebi": "india_sebi",
        "sebi": "india_sebi",
        "eu eaa / en 301 549": "eu_eaa",
        "eu_eaa": "eu_eaa",
        "global full matrix": "global_full",
        "global_full": "global_full",
    }
    key = aliases.get(raw, "wcag22_aa")
    return dict(COMPLIANCE_PROFILES[key])


@lru_cache(maxsize=1)
def load_standards_mapping() -> dict[str, dict[str, Any]]:
    """Load all 55 WCAG 2.2 criteria mappings from catalogue/standards_mapping.json."""
    data = json.loads(_MAPPING_PATH.read_text(encoding="utf-8"))
    return dict(data.get("criteria") or {})


def build_sebi_readiness_summary(
    criterion_results: list[dict[str, Any]],
    fix_plan: list[dict[str, Any]],
    auditor_verified: bool = False,
) -> dict[str, Any]:
    """Build the Page 2 SEBI Compliance Readiness Summary block."""
    not_met = sum(1 for cr in criterion_results if cr.get("verdict") == "NOT_MET")
    needs_ver = sum(1 for cr in criterion_results if cr.get("verdict") == "NEEDS_VERIFICATION")
    not_tested = sum(1 for cr in criterion_results if cr.get("verdict") == "NOT_TESTED")
    p1_p2 = sum(1 for row in fix_plan if row.get("priority") in {"P1", "P2"})
    return {
        "automated_preaudit_status": (
            f"{not_met} criteria NOT MET; {needs_ver} criteria awaiting manual verification"
        ),
        "manual_verification_status": (
            "AUDITOR VERIFIED"
            if auditor_verified
            else f"Pending IAAP auditor review ({needs_ver + not_tested} criteria)"
        ),
        "usability_testing_signoff": (
            "Pending Persons with Disabilities (PwD) assistive-tech testing"
        ),
        "remediation_target_note": (
            f"{len(fix_plan)} open remediation item(s) ({p1_p2} P1/P2 high priority); "
            "assign target dates per SEBI circular remediation timeline."
        ),
    }
