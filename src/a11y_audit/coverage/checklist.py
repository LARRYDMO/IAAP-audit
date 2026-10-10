"""Evidence-linked manual review checklist generation."""

import csv
from pathlib import Path
from typing import Any


def build_checklist(
    matrix: list[dict[str, Any]], pages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Create actionable checklist rows for partial and manual criteria."""
    rows: list[dict[str, Any]] = []
    urls = [str(page.get("url", "")) for page in pages]
    for item in matrix:
        if item["status"] == "TESTED_AUTOMATED":
            continue
        for url in urls or [""]:
            rows.append(
                {
                    "criterion": item["criterion"],
                    "title": item["title"],
                    "status": item["status"],
                    "url": url,
                    "selector": "",
                    "evidence_ids": ", ".join(str(value) for value in item["evidence_ids"]),
                    "manual_steps": " ".join(item["manual_steps"]),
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
        "manual_steps",
        "priority",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(items)
    return path
