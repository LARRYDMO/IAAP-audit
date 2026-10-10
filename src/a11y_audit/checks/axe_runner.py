"""Deterministic WCAG checks powered by a pinned axe-core bundle."""

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..db import repo
from .rules import COLOR_CONTRAST, FORM_FIELD_MULTIPLE_LABELS, IMAGE_ALT, LABEL

AXE_SCRIPT = Path(__file__).with_name("axe.min.js")
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
CRITERIA_BY_RULE = {
    COLOR_CONTRAST: "1.4.3",
    IMAGE_ALT: "1.1.1",
    LABEL: "1.3.1",
    FORM_FIELD_MULTIPLE_LABELS: "3.3.2",
}


def _criteria(result: dict[str, Any]) -> list[str]:
    """Extract all WCAG criteria encoded in axe tags."""
    criteria: list[str] = []
    for tag in result.get("tags", []):
        if tag.startswith("wcag") and tag[4:].isdigit():
            digits = tag[4:]
            if len(digits) >= 3:
                criteria.append(f"{digits[0]}.{digits[1]}.{digits[2:]}")
        elif tag[:1].isdigit() and "." in tag:
            criteria.append(tag)
    if not criteria and result.get("id") in CRITERIA_BY_RULE:
        criteria.append(CRITERIA_BY_RULE[result["id"]])
    return sorted(set(criteria))


def _node_selector(node: dict[str, Any]) -> str:
    """Return a usable selector from an axe node target."""
    target = node.get("target", [])
    return str(target[0]) if target else ""


def run_axe(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
) -> list[dict[str, Any]]:
    """Run axe-core and persist every applicable, pass, and inapplicable result."""
    script = AXE_SCRIPT.read_text(encoding="utf-8")
    page.add_script_tag(content=script)
    results = page.evaluate(
        """async (tags) => {
            const result = await axe.run(document, {runOnly: {type: "tag", values: tags}});
            return {
              violations: result.violations,
              incomplete: result.incomplete,
              passes: result.passes,
              inapplicable: result.inapplicable
            };
        }""",
        WCAG_TAGS,
    )
    persisted: list[dict[str, Any]] = []
    for result_state, key in (
        ("FAIL", "violations"),
        ("INCONCLUSIVE", "incomplete"),
        ("PASS", "passes"),
        ("NOT_APPLICABLE", "inapplicable"),
    ):
        for result in results[key]:
            criteria = _criteria(result)
            nodes = result.get("nodes", [])
            detail = json.dumps(result, sort_keys=True)
            for criterion in criteria or [None]:
                check_id = repo.add_check_result(
                    conn,
                    page_id,
                    result["id"],
                    result_state,
                    confidence=None if result_state == "INCONCLUSIVE" else 1.0,
                    detail=detail,
                    criterion=criterion,
                )
                if result_state in {"PASS", "NOT_APPLICABLE"}:
                    persisted.append(
                        {
                            "check_result_id": check_id,
                            "finding_id": None,
                            "rule_id": result["id"],
                            "result": result_state,
                            "selector": "",
                            "html": "",
                            "criterion": criterion,
                        }
                    )
                    continue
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
