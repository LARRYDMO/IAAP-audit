"""Authoritative WCAG criterion coverage calculation."""

import csv
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from ..db import repo

_STATES = {"PASS", "FAIL", "INCONCLUSIVE"}
# Empty until measured precision is established on reviewed labels.
AUTOMATED_ALLOWLIST: set[str] = set()
EMITTED_RULE_IDS = {
    "color-contrast",
    "image-alt",
    "label",
    "form-field-multiple-labels",
    "contextual-contrast",
    "keyboard-reachable",
    "keyboard-trap",
    "focus-visible",
    "focus-not-obscured",
    "target-size",
    "reflow",
    "resize-text",
    "text-spacing",
    "consistent-navigation",
    "consistent-identification",
    "consistent-help",
    "page-title",
    "unique-page-title",
    "skip-link",
    "alt-text-quality",
    "link-button-clarity",
    "form-error-helpfulness",
    "images-of-text",
    "heading-label-quality",
    "label-in-name",
    "page-language",
    "color-alone",
}


def load_criteria(path: str | Path = "config/wcag22_criteria.yaml") -> list[dict[str, Any]]:
    """Load and validate the WCAG A/AA inventory."""
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    meta = data.get("meta", {})
    if meta.get("human_verified") is not False:
        raise ValueError("WCAG criteria inventory must declare meta.human_verified: false.")
    criteria = list(data.get("criteria", []))
    if len({item.get("id") for item in criteria}) != len(criteria):
        raise ValueError("WCAG criteria inventory contains duplicate IDs.")
    if any(item.get("id") == "4.1.1" for item in criteria):
        raise ValueError("WCAG 4.1.1 is obsolete and must not be in the criteria inventory.")
    for item in criteria:
        if not item.get("source_url", "").startswith("https://www.w3.org/TR/WCAG22/#"):
            raise ValueError(f"Criterion {item.get('id')} must have an official W3C source_url.")
        if "vision_required" not in item:
            item["vision_required"] = False
        for check_id in item.get("checks", []):
            if check_id not in EMITTED_RULE_IDS and not re.fullmatch(r"axe-tag:wcag\d+", check_id):
                raise ValueError(f"Criterion {item.get('id')} has unknown check ID {check_id}.")
    return criteria


def build_matrix(
    conn: sqlite3.Connection,
    scan_id: int,
    criteria_path: str | Path = "config/wcag22_criteria.yaml",
) -> list[dict[str, Any]]:
    """Compute one honest status for every criterion in the inventory."""
    criteria = load_criteria(criteria_path)
    executed: dict[str, list[sqlite3.Row]] = {}
    for row in conn.execute(
        """
        SELECT cr.criterion, cr.rule_id, cr.result, cr.detail
        FROM check_results cr JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.criterion IS NOT NULL
        """,
        (scan_id,),
    ).fetchall():
        if row["result"] in _STATES | {"NOT_APPLICABLE"}:
            executed.setdefault(row["criterion"], []).append(row)
    matrix: list[dict[str, Any]] = []
    for criterion in criteria:
        criterion_id = criterion["id"]
        rows = executed.get(criterion_id, [])
        configured = set(criterion.get("checks", []))
        rows = [
            row for row in rows
            if row["rule_id"] in configured
            or any(
                check_id.startswith("axe-tag:")
                and check_id[8:] in (json.loads(row["detail"] or "{}").get("tags", []))
                for check_id in configured
            )
        ]
        results = {row["result"] for row in rows}
        check_ids = sorted({row["rule_id"] for row in rows})
        evidence_ids = [
            evidence["id"]
            for evidence in conn.execute(
                """
                SELECT DISTINCT e.id FROM evidence e
                JOIN check_results cr ON e.page_id = cr.page_id
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ? AND cr.criterion = ?
                """,
                (scan_id, criterion_id),
            ).fetchall()
        ]
        if not rows:
            status = "NEEDS_MANUAL_REVIEW"
            notes = "No check for this criterion executed on this scan."
        elif "INCONCLUSIVE" in results:
            status = "TESTED_PARTIAL"
            notes = "A check executed but could not fully decide the criterion."
        elif (
            criterion_id in AUTOMATED_ALLOWLIST
            and criterion.get("automation") == "AUTOMATED"
            and not criterion.get("vision_required")
        ):
            status = "TESTED_AUTOMATED"
            notes = "An allowlisted configured check executed and decided."
        elif criterion.get("automation") == "MANUAL_REVIEW":
            status = "TESTED_PARTIAL"
            notes = "Automated signals exist, but human review is still required."
        else:
            status = "TESTED_PARTIAL"
            notes = "The configured automation is partial or requires additional review."
        matrix.append(
            {
                "criterion": criterion_id,
                "title": criterion["title"],
                "level": criterion["level"],
                "principle": criterion["principle"],
                "default_automation": criterion.get("automation", "MANUAL_REVIEW"),
                "status": status,
                "check_ids": check_ids,
                "evidence_ids": evidence_ids,
                "manual_steps": criterion.get("steps", []),
                "notes": notes,
            }
        )
    repo.replace_criterion_coverage(conn, scan_id, matrix)
    return matrix


def matrix_counts(matrix: list[dict[str, Any]]) -> dict[str, int]:
    """Return raw counts for the three coverage states."""
    return {
        state: sum(item["status"] == state for item in matrix)
        for state in ("TESTED_AUTOMATED", "TESTED_PARTIAL", "NEEDS_MANUAL_REVIEW")
    }


def export_matrix_csv(matrix: list[dict[str, Any]], output_path: str | Path) -> Path:
    """Export the matrix as a portable CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = ["criterion", "title", "level", "principle", "status", "check_ids", "notes"]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in matrix:
            writer.writerow(
                {
                    field: json.dumps(row[field]) if isinstance(row[field], list) else row[field]
                    for field in fields
                }
            )
    return path
