"""Scan diff utility: compare two scans by stable finding ID."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def _extract_findings(data: Any) -> dict[str, dict[str, Any]]:
    """Extract a mapping of stable_id -> finding_dict from scan JSON."""
    findings_list: list[dict[str, Any]] = []
    if isinstance(data, list):
        findings_list = data
    elif isinstance(data, dict):
        if "findings" in data and isinstance(data["findings"], list):
            findings_list = data["findings"]
        elif "root_causes" in data and isinstance(data["root_causes"], list):
            findings_list = data["root_causes"]
        else:
            findings_list = [data]

    result: dict[str, dict[str, Any]] = {}
    for item in findings_list:
        if not isinstance(item, dict):
            continue
        fid = str(item.get("id") or item.get("public_id") or item.get("root_cause_id") or "")
        if fid:
            result[fid] = item
    return result


def diff_scans(
    scan_a_path: Path | str,
    scan_b_path: Path | str,
) -> dict[str, Any]:
    """Compare two scan JSON files and return new, fixed, unchanged findings."""
    p_a = Path(scan_a_path)
    p_b = Path(scan_b_path)

    if not p_a.exists():
        raise FileNotFoundError(f"Scan A file not found: {p_a}")
    if not p_b.exists():
        raise FileNotFoundError(f"Scan B file not found: {p_b}")

    data_a = json.loads(p_a.read_text(encoding="utf-8"))
    data_b = json.loads(p_b.read_text(encoding="utf-8"))

    findings_a = _extract_findings(data_a)
    findings_b = _extract_findings(data_b)

    ids_a = set(findings_a.keys())
    ids_b = set(findings_b.keys())

    new_ids = sorted(ids_b - ids_a)
    fixed_ids = sorted(ids_a - ids_b)
    unchanged_ids = sorted(ids_a & ids_b)

    return {
        "scan_a": str(p_a),
        "scan_b": str(p_b),
        "summary": {
            "total_a": len(ids_a),
            "total_b": len(ids_b),
            "new_count": len(new_ids),
            "fixed_count": len(fixed_ids),
            "unchanged_count": len(unchanged_ids),
        },
        "counts": {
            "total_a": len(ids_a),
            "total_b": len(ids_b),
            "new": len(new_ids),
            "fixed": len(fixed_ids),
            "unchanged": len(unchanged_ids),
        },
        "new": [findings_b[fid] for fid in new_ids],
        "fixed": [findings_a[fid] for fid in fixed_ids],
        "unchanged": [findings_b[fid] for fid in unchanged_ids],
        "new_ids": new_ids,
        "fixed_ids": fixed_ids,
        "unchanged_ids": unchanged_ids,
    }


def format_diff_report(diff_data: dict[str, Any]) -> str:
    """Format diff comparison as readable text for the CLI."""
    summary = diff_data["summary"]
    lines = [
        "Accessibility Scan Diff",
        f"  Baseline (A):   {diff_data['scan_a']} ({summary['total_a']} findings)",
        f"  Subsequent (B): {diff_data['scan_b']} ({summary['total_b']} findings)",
        "",
        f"  [+] New findings:       {summary['new_count']}",
        f"  [-] Fixed findings:     {summary['fixed_count']}",
        f"  [=] Unchanged findings: {summary['unchanged_count']}",
    ]

    if diff_data["new"]:
        lines.append("\nNew Findings (in B but not A):")
        for f in diff_data["new"]:
            fid = f.get("id") or f.get("public_id")
            crit = f.get("wcag_criterion") or "N/A"
            rule = f.get("rule_id") or "unknown"
            sel = f.get("selector") or ""
            lines.append(f"  + [{fid}] WCAG {crit} ({rule}): {sel}")

    if diff_data["fixed"]:
        lines.append("\nFixed Findings (resolved in B):")
        for f in diff_data["fixed"]:
            fid = f.get("id") or f.get("public_id")
            crit = f.get("wcag_criterion") or "N/A"
            rule = f.get("rule_id") or "unknown"
            sel = f.get("selector") or ""
            lines.append(f"  - [{fid}] WCAG {crit} ({rule}): {sel}")

    if diff_data["unchanged"]:
        lines.append("\nUnchanged Findings (present in both):")
        for f in diff_data["unchanged"]:
            fid = f.get("id") or f.get("public_id")
            crit = f.get("wcag_criterion") or "N/A"
            rule = f.get("rule_id") or "unknown"
            sel = f.get("selector") or ""
            lines.append(f"  = [{fid}] WCAG {crit} ({rule}): {sel}")

    return "\n".join(lines)
