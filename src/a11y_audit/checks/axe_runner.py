"""Deterministic WCAG checks powered by a pinned axe-core bundle with impact preservation."""

import json
import sqlite3
from pathlib import Path
from typing import Any

from ..criteria_map import get_criteria_for_rule
from ..db import repo
from ..decision.severity import map_engine_impact
from ._common import _get_page_context, register_finding
from .rules import COLOR_CONTRAST, FORM_FIELD_MULTIPLE_LABELS, IMAGE_ALT, LABEL

AXE_SCRIPT = Path(__file__).with_name("axe.min.js")
WCAG_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"]
CRITERIA_BY_RULE = {
    COLOR_CONTRAST: "1.4.3",
    IMAGE_ALT: "1.1.1",
    LABEL: "1.3.1",
    FORM_FIELD_MULTIPLE_LABELS: "3.3.2",
    "button-name": "4.1.2",
    "input-button-name": "4.1.2",
    "link-name": "2.4.4",
}


def _criteria(result: dict[str, Any]) -> list[str]:
    """Extract all WCAG criteria mapped to the rule or encoded in axe tags.

    Excludes obsolete 4.1.1.
    """
    tag_criteria: list[str] = []
    for tag in result.get("tags", []):
        if tag.startswith("wcag") and tag[4:].isdigit():
            digits = tag[4:]
            if len(digits) >= 3:
                c = f"{digits[0]}.{digits[1]}.{digits[2:]}"
                if c != "4.1.1":
                    tag_criteria.append(c)
        elif tag[:1].isdigit() and "." in tag and tag != "4.1.1":
            tag_criteria.append(tag)

    rule_id = result.get("id", "")
    mapped = get_criteria_for_rule(rule_id)
    if mapped:
        mapped_list = [str(m["criterion"]) for m in mapped if str(m["criterion"]) != "4.1.1"]
        if tag_criteria:
            filtered = [c for c in mapped_list if c in tag_criteria]
            if filtered:
                return sorted(set(filtered))
        return sorted(set(mapped_list))

    if not tag_criteria and rule_id in CRITERIA_BY_RULE:
        c = CRITERIA_BY_RULE[rule_id]
        if c != "4.1.1":
            tag_criteria.append(c)
    return sorted(set(tag_criteria))


def _node_selector(node: dict[str, Any]) -> str:
    """Return CSS only for a single top-document target, preserving nested paths."""
    target = node.get("target", [])
    return target[0] if len(target) == 1 and isinstance(target[0], str) else ""


def _extract_axe_contrast_evidence(node: dict[str, Any]) -> dict[str, Any]:
    """Extract foreground/background colors, ratio, and threshold from an axe contrast node."""
    checks = node.get("any", []) + node.get("all", []) + node.get("none", [])
    for check in checks:
        if check.get("id") == "color-contrast":
            data = check.get("data") or {}
            fg = data.get("fgColor")
            bg = data.get("bgColor")
            ratio = data.get("contrastRatio")
            font_size = data.get("fontSize")
            font_weight = data.get("fontWeight")
            expected_ratio = data.get("expectedContrastRatio")
            is_large = "3:1" in str(expected_ratio)
            classification = "large text" if is_large else "normal text"
            return {
                "fg_color": fg,
                "bg_color": bg,
                "contrast_ratio": ratio,
                "required_ratio": 3.0 if is_large else 4.5,
                "font_size": font_size,
                "font_weight": font_weight,
                "text_classification": classification,
                "state": "default",
                "expected_condition": (
                    f"Contrast ratio >= {expected_ratio or ('3:1' if is_large else '4.5:1')} "
                    f"({classification})"
                ),
                "observed_condition": (
                    f"Measured contrast ratio {ratio}:1 "
                    f"(fg: {fg}, bg: {bg}, size: {font_size}, weight: {font_weight})"
                ),
            }
    return {}


def run_axe(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    incomplete_cap: int = 20,
) -> list[dict[str, Any]]:
    """Run axe-core and persist results with preserved engine impact and root-cause grouping."""
    script = AXE_SCRIPT.read_text(encoding="utf-8")
    page.add_script_tag(content=script)
    results = page.evaluate(
        """async (tags) => {
            const result = await axe.run(document, {runOnly: {type: "tag", values: tags}});
            for (const category of ['violations', 'incomplete', 'passes']) {
                for (const rule of result[category]) {
                    for (const node of rule.nodes || []) {
                        const target = node.target || [];
                        node.selector_match_count = null;
                        node.selector_supported = target.length === 1 &&
                            typeof target[0] === 'string';
                        if (node.selector_supported) {
                            try {
                                node.selector_match_count =
                                    document.querySelectorAll(target[0]).length;
                            } catch (_) { node.selector_supported = false; }
                        }
                    }
                }
            }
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
    scan_id, page_url, template_id = _get_page_context(conn, page_id)

    for result_state, key in (
        ("FAIL", "violations"),
        ("NEEDS_REVIEW", "incomplete"),
        ("PASS", "passes"),
        ("NOT_APPLICABLE", "inapplicable"),
    ):
        for result in results[key]:
            criteria = _criteria(result)
            nodes = result.get("nodes", [])
            stored_result = dict(result)
            stored_result['validation_scope'] = 'live_page'
            if result_state == "NEEDS_REVIEW":
                stored_result["occurrence_count"] = len(nodes)
                stored_result["occurrence_cap"] = incomplete_cap
                stored_result["nodes"] = nodes[:incomplete_cap]
                stored_result["omitted_occurrence_count"] = max(0, len(nodes) - incomplete_cap)
            detail = json.dumps(stored_result, sort_keys=True)

            for criterion in criteria or [None]:
                if result_state != "FAIL":
                    check_id = repo.add_check_result(
                        conn,
                        page_id,
                        result["id"],
                        result_state,
                        confidence=None if result_state == "NEEDS_REVIEW" else 1.0,
                        detail=detail,
                        criterion=criterion,
                    )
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

                # Violations (FAIL)
                if not nodes:
                    check_id = repo.add_check_result(
                        conn,
                        page_id,
                        result["id"],
                        result_state,
                        confidence=1.0,
                        detail=detail,
                        criterion=criterion,
                    )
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

                # A review display limit must never truncate confirmed violations.
                # Axe already applies its rule-specific applicability/exemption logic.
                for node in nodes:
                    selector = _node_selector(node)
                    target_path = node.get('target', [])
                    selector_supported = bool(selector) and node.get('selector_supported', True)
                    title = result.get("help", result["id"])
                    raw_impact = node.get("impact") or result.get("impact")
                    severity = map_engine_impact(raw_impact, engine="axe-core")
                    contrast_info = (
                        _extract_axe_contrast_evidence(node)
                        if result["id"] == "color-contrast"
                        else {}
                    )

                    node_detail = dict(stored_result)
                    node_detail["nodes"] = [node]
                    node_detail["target_node"] = node

                    finding_detail = {
                        "title": title,
                        "description": result.get("description"),
                        "recommendation": result.get("helpUrl"),
                        "impact": raw_impact,
                        "severity": severity,
                        "html": node.get("html", ""),
                        "expected_condition": contrast_info.get("expected_condition")
                        or f"Element must satisfy requirement: {title}",
                        "observed_condition": contrast_info.get("observed_condition")
                        or f"Violation of rule '{result['id']}' detected on element.",
                        **contrast_info,
                        **node_detail,
                        'target_path': target_path,
                        'selector_supported': selector_supported,
                        'selector_match_count': node.get('selector_match_count'),
                        'validation_scope': 'live_page',
                    }

                    node_check_id = repo.add_check_result(
                        conn,
                        page_id,
                        result["id"],
                        result_state,
                        confidence=1.0,
                        detail=json.dumps(finding_detail, sort_keys=True),
                        criterion=criterion,
                    )

                    finding_id = register_finding(
                        conn,
                        scan_id=scan_id,
                        page_id=page_id,
                        check_result_id=node_check_id,
                        rule_id=result["id"],
                        selector=selector,
                        title=title,
                        detail=finding_detail,
                        criterion=criterion,
                        rule_engine="axe-core",
                        template_id=template_id,
                        dom_snippet=node.get("html", ""),
                        page_url=page_url,
                    )

                    persisted.append(
                        {
                            "check_result_id": node_check_id,
                            "finding_id": finding_id,
                            "rule_id": result["id"],
                            "result": result_state,
                            "selector": selector,
                            "html": node.get("html", ""),
                            "criterion": criterion,
                            "target_path": target_path,
                            "selector_supported": selector_supported,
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
