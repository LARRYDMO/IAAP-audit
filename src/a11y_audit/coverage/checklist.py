"""Evidence-linked manual review checklist generation."""

import csv
from pathlib import Path
from typing import Any


def build_checklist(
    matrix: list[dict[str, Any]], pages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Create actionable checklist rows for partial and manual criteria.

    Avoids Cartesian product explosion by producing one consolidated entry
    per criterion with sampled page scope.
    """
    rows: list[dict[str, Any]] = []
    urls = [str(page.get("url", "")) for page in pages if page.get("url")]
    page_count = len(urls)
    page_scope = (
        f"{page_count} page(s) sampled"
        if page_count > 1
        else (urls[0] if urls else "1 page sampled")
    )

    for item in matrix:
        if item["status"] == "TESTED_AUTOMATED":
            continue

        ev_ids = item.get("evidence_ids", [])
        ev_paths = item.get("evidence_paths", [])
        if ev_paths and isinstance(ev_paths, list) and len(ev_paths) > 0:
            ev_summary = (
                f"{len(ev_paths)} artifact(s) captured"
                if len(ev_paths) > 1
                else "DOM artifact captured"
            )
            path_summary = ev_summary
        elif ev_ids and isinstance(ev_ids, list) and len(ev_ids) > 0:
            ev_summary = (
                f"{len(ev_ids)} evidence record(s)" if len(ev_ids) > 1 else "1 evidence record"
            )
            path_summary = ev_summary
        else:
            ev_summary = "Artifacts captured in audit run"
            path_summary = "Audit run artifacts"

        steps = item.get("manual_steps", [])
        manual_steps_str = " ".join(steps) if isinstance(steps, list) else str(steps)

        rows.append(
            {
                "criterion": item["criterion"],
                "title": item["title"],
                "status": item["status"],
                "page_count": page_count,
                "scope": page_scope,
                "page_scope": page_scope,
                "url": page_scope,
                "selector": "",
                "evidence_ids": ev_summary or "None",
                "evidence_paths": path_summary,
                "manual_steps": manual_steps_str,
                "priority": "high" if item["status"] == "TESTED_PARTIAL" else "normal",
            }
        )
    return rows


def export_checklist_csv(items: list[dict[str, Any]], output_path: str | Path) -> Path:
    """Export the manual checklist as CSV."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "criterion",
        "title",
        "status",
        "url",
        "selector",
        "evidence_ids",
        "evidence_paths",
        "manual_steps",
        "priority",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(items)
    return path
