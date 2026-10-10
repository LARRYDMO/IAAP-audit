"""Deterministic WCAG checks powered by a pinned axe-core bundle."""

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..db import repo

AXE_SCRIPT = Path(__file__).with_name("axe.min.js")
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
CRITERIA_BY_RULE = {
    "color-contrast": "1.4.3",
    "image-alt": "1.1.1",
    "label": "1.3.1",
    "form-field-multiple-labels": "3.3.2",
}


def _criterion(result: dict[str, Any]) -> str | None:
    """Extract the first WCAG criterion from axe tags."""
    for tag in result.get("tags", []):
        if tag[:1].isdigit() and "." in tag:
            return tag
    return CRITERIA_BY_RULE.get(result.get("id"))


def _node_selector(node: dict[str, Any]) -> str:
    """Return a usable selector from an axe node target."""
    target = node.get("target", [])
    return str(target[0]) if target else ""


def run_axe(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
) -> list[dict[str, Any]]:
    """Run axe-core and persist violations/incomplete checks and findings."""
    script = AXE_SCRIPT.read_text(encoding="utf-8")
    page.add_script_tag(content=script)
    results = page.evaluate(
        """async (tags) => {
            const result = await axe.run(document, {runOnly: {type: "tag", values: tags}});
            return {violations: result.violations, incomplete: result.incomplete};
        }""",
        WCAG_TAGS,
    )
    persisted: list[dict[str, Any]] = []
    for result_state, key in (("FAIL", "violations"), ("INCONCLUSIVE", "incomplete")):
        for result in results[key]:
            criterion = _criterion(result)
            nodes = result.get("nodes", [])
            detail = json.dumps(result, sort_keys=True)
            check_id = repo.add_check_result(
                conn,
                page_id,
                result["id"],
                result_state,
                confidence=None if result_state == "INCONCLUSIVE" else 1.0,
                detail=detail,
            )
            for node in nodes:
                selector = _node_selector(node)
                title = result.get("help", result["id"])
                finding_id = repo.add_finding(
                    conn,
                    fingerprint=f"{result['id']}:{selector}",
                    title=title,
                    check_result_id=check_id,
                    severity="high" if result_state == "FAIL" else "medium",
                    description=result.get("description"),
                    recommendation=result.get("helpUrl"),
                    wcag_criterion=criterion,
                )
                persisted.append(
                    {
                        "check_result_id": check_id,
                        "finding_id": finding_id,
                        "rule_id": result["id"],
                        "result": result_state,
                        "selector": selector,
                        "html": node.get("html", ""),
                        "criterion": criterion,
                    }
                )
    return persisted


def audit_page(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    output_dir: str | Path,
    scan_id: int | str,
) -> list[dict[str, Any]]:
    """Capture page evidence, run axe, then attach element evidence to findings."""
    from ..evidence.capture import capture_page

    capture_page(page, output_dir, scan_id, page_id, conn)
    findings = run_axe(page, conn, page_id)
    capture_page(
        page,
        output_dir,
        scan_id,
        page_id,
        conn,
        findings,
        include_page_artifacts=False,
    )
    return findings
