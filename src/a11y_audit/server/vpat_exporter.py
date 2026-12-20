"""VPAT 2.5 (INT) / Accessibility Conformance Report (ACR) DOCX & HTML exporter (Phase 4)."""

from __future__ import annotations

import io
from html import escape
from typing import Any


def map_vpat_conformance_level(cr: dict[str, Any]) -> str:
    """Map post-HITL criterion result to official VPAT 2.5 Conformance Level."""
    verdict = str(cr.get("verdict") or "NOT_TESTED").upper()
    if verdict in {"MET_CONFIRMED", "NO_ISSUES_FOUND"}:
        return "Supports"
    if verdict == "NOT_APPLICABLE":
        return "Not Applicable"
    if verdict in {"NOT_TESTED", "NEEDS_VERIFICATION"}:
        return "Not Evaluated"
    if verdict == "NOT_MET":
        findings = cr.get("findings") or []
        is_widespread = any(
            str(f.get("priority") or "").upper() == "P1"
            or int(f.get("affected_pages") or 1) >= 3
            for f in findings
        )
        return "Does Not Support" if is_widespread else "Partially Supports"
    return "Not Evaluated"


def build_vpat_remarks(cr: dict[str, Any]) -> str:
    """Auto-populate VPAT 'Remarks and Explanations' from findings, journeys, and auditor notes."""
    parts: list[str] = []
    auditor_dec = cr.get("auditor_decision")
    if isinstance(auditor_dec, dict) and auditor_dec.get("auditor_notes"):
        who = auditor_dec.get("auditor_name") or "Auditor"
        parts.append(f"[{who}] {auditor_dec['auditor_notes']}")
    findings = cr.get("findings") or []
    for f in findings[:3]:
        rc_id = f.get("root_cause_id") or ""
        title = f.get("title") or ""
        journeys = ", ".join(f.get("journeys") or [])
        j_note = f" (Journeys: {journeys})" if journeys else ""
        parts.append(f"{rc_id}: {title}{j_note}")
    if len(findings) > 3:
        parts.append(f"+ {len(findings) - 3} additional root-cause finding(s).")
    if not parts:
        parts.append(str(cr.get("verdict_meaning") or ""))
    return " ".join(p for p in parts if p).strip()


def export_vpat_docx_bytes(
    ctx: dict[str, Any],
    *,
    edition: str = "INT",
) -> bytes:
    """Generate an editable VPAT 2.5 INT Word (.docx) document with Table 1 (A) & Table 2 (AA)."""
    from docx import Document

    doc = Document()
    branding = ctx.get("branding") or {}
    org_name = branding.get("organization_name") or "Accessibility Pre-Audit Report"
    scan_info = ctx.get("scan") or {}
    target_urls = scan_info.get("urls_list") or scan_info.get("urls") or []
    if isinstance(target_urls, str):
        target_urls = [target_urls]
    auditor_ver = ctx.get("auditor_verification") or {}

    doc.add_heading(f"{org_name} — Accessibility Conformance Report", level=0)
    doc.add_paragraph(
        f"VPAT Edition: VPAT 2.5 {edition.upper()} (WCAG 2.2, Revised 508, EN 301 549)"
    )
    if target_urls:
        doc.add_paragraph(f"Evaluated Product / URL(s): {', '.join(target_urls[:5])}")
    doc.add_paragraph(
        f"Verification Status: {auditor_ver.get('status', 'AUTOMATED_PREAUDIT')}"
        + (
            f" — {auditor_ver.get('auditor_name')} ({auditor_ver.get('auditor_certification_id')})"
            if auditor_ver.get("auditor_name")
            else ""
        )
    )
    if branding.get("contact_email"):
        doc.add_paragraph(f"Contact: {branding['contact_email']}")

    criteria = ctx.get("criterion_results") or []
    levels = ("A", "AA", "AAA") if ctx.get("wcag_level") == "AAA" else ("A", "AA")
    for table_num, level in enumerate(levels, 1):
        doc.add_heading(f"Table {table_num}: Success Criteria, Level {level}", level=1)
        level_rows = [cr for cr in criteria if str(cr.get("level") or "").upper() == level]
        table = doc.add_table(rows=1, cols=3)
        table.style = "Table Grid"
        hdr = table.rows[0].cells
        hdr[0].text = "Criteria"
        hdr[1].text = "Conformance Level"
        hdr[2].text = "Remarks and Explanations"
        for cr in level_rows:
            row_cells = table.add_row().cells
            en_clause = cr.get("en_301_549_clause") or (f"9.{cr['sc']}" if level != "AAA" else "")
            mapping_note = f"; EN {en_clause}" if en_clause else ""
            row_cells[0].text = f"{cr['sc']} {cr['title']} (Level {level}{mapping_note})"
            row_cells[1].text = map_vpat_conformance_level(cr)
            row_cells[2].text = build_vpat_remarks(cr)

    if branding.get("footer_disclaimer_text"):
        doc.add_paragraph(branding["footer_disclaimer_text"])

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def export_vpat_html(ctx: dict[str, Any], *, edition: str = "INT") -> str:
    """Render an HTML version of the VPAT 2.5 INT tables."""
    branding = ctx.get("branding") or {}
    org_name = escape(str(branding.get("organization_name") or "Accessibility Pre-Audit Report"))
    criteria = ctx.get("criterion_results") or []
    sections = []
    levels = ("A", "AA", "AAA") if ctx.get("wcag_level") == "AAA" else ("A", "AA")
    for table_num, level in enumerate(levels, 1):
        rows_html = []
        for cr in criteria:
            if str(cr.get("level") or "").upper() != level:
                continue
            conf = map_vpat_conformance_level(cr)
            rem = escape(build_vpat_remarks(cr))
            rows_html.append(
                f"<tr><td>{escape(str(cr['sc']))} {escape(str(cr['title']))}</td>"
                f"<td>{conf}</td><td>{rem}</td></tr>"
            )
        sections.append(
            f"<h2>Table {table_num}: Success Criteria, Level {level}</h2>"
            "<table><thead><tr><th>Criteria</th><th>Conformance Level</th>"
            "<th>Remarks and Explanations</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>"
        )
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{org_name} - VPAT 2.5 {escape(edition.upper())}</title>"
        "<style>body{font-family:sans-serif;margin:24px;}table{width:100%;border-collapse:collapse;}"
        "th,td{border:1px solid #cbd5e1;padding:6px 8px;text-align:left;vertical-align:top;}"
        "th{background:#f1f5f9;}</style></head><body>"
        f"<h1>{org_name} — VPAT 2.5 {escape(edition.upper())} ACR</h1>"
        f"{''.join(sections)}</body></html>"
    )
