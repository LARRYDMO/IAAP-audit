"""Plain-language report sections derived from the canonical audit records."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..decision.occurrences import scope_occurrence_facts
from .action_guide import build_action_guide
from .occurrences import recorded_page_urls


def select_print_images(
    images: list[dict[str, Any]], rule_id: str = ""
) -> list[dict[str, Any]]:
    """Print one context view and one close-up without repeating two viewports."""
    def first(kinds: tuple[str, ...]) -> dict[str, Any] | None:
        return next(
            (image for kind in kinds for image in images if image.get("kind") == kind), None,
        )

    context = first((
        "viewport_highlight_screenshot", "viewport_screenshot", "full_page_screenshot",
    ))
    close_up = first(
        ("focused_state_screenshot", "element_screenshot", "screenshot_crop")
        if "focus" in rule_id else
        ("element_screenshot", "screenshot_crop", "focused_state_screenshot")
    )
    selected = []
    for image in (context, close_up):
        if image and all(existing.get("url") != image.get("url") for existing in selected):
            selected.append(image)
    return selected or images[:1]


def readable_report_sections(
    criteria: list[dict[str, Any]], findings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Group actionable criteria by level without duplicating root-cause cards.

    Presentation never changes a verdict or drops the remaining criterion
    inventory. The compact coverage appendix retains every selected criterion.
    """
    assigned: set[str] = set()
    current_ids = {str(finding.get("root_cause_id") or "") for finding in findings}
    levels = []
    for level in ("A", "AA", "AAA"):
        selected = [row for row in criteria if row["level"] == level]
        if not selected:
            continue
        actions = []
        for row in selected:
            unique = []
            for finding in row.get("findings") or []:
                identity = str(finding.get("root_cause_id") or finding.get("id") or "")
                if identity and identity in current_ids and identity not in assigned:
                    assigned.add(identity)
                    unique.append(finding)
            if unique or row["verdict"] in {"NOT_MET", "NEEDS_VERIFICATION"}:
                actions.append({**row, "findings": unique})
        levels.append({"level": level, "criteria": selected, "actions": actions})
    additional = [
        finding for finding in findings
        if str(finding.get("root_cause_id") or finding.get("id") or "") not in assigned
    ]
    locations = {}
    targets = {}
    action_guides = {}
    requirements = {
        str(row.get("sc") or ""): str(row.get("requires") or "") for row in criteria
    }
    for finding in findings:
        identity = str(finding.get("root_cause_id") or finding.get("id") or "")
        locations[identity] = recorded_page_urls(finding)
        rows = []
        seen_targets: set[tuple[str, str, str, str]] = set()
        for recorded in finding.get("occurrences") or []:
            occurrence = scope_occurrence_facts(recorded)
            detail = occurrence.get("detail") or {}
            detail = detail if isinstance(detail, dict) else {}
            row = {
                "url": str(occurrence.get("page_url") or occurrence.get("url") or ""),
                "selector": str(occurrence.get("display_selector") or occurrence.get("selector")
                                or "Target not recorded"),
                "observed": str(occurrence.get("observed_condition")
                                or detail.get("observed_condition") or "Not recorded"),
                "expected": str(occurrence.get("expected_condition")
                                or detail.get("expected_condition") or "Follow criterion guidance"),
            }
            key = (row["url"], row["selector"], row["observed"], row["expected"])
            if key not in seen_targets:
                seen_targets.add(key)
                rows.append(row)
        targets[identity] = rows
        criterion = str(finding.get("primary_criterion") or finding.get("wcag_criterion") or "")
        action_guides[identity] = build_action_guide(
            finding, requirements.get(criterion, ""),
            # The report loader has verified image bytes and recorded digests.
            # Never fall back to unvalidated inline content or a filesystem path.
            image_url=lambda record: str(record.get("data_uri") or ""),
        )
        for location in action_guides[identity]["locations"]:
            location["print_images"] = select_print_images(
                location["images"], str(finding.get("rule_id") or ""),
            )
    # A finding is printed in full once, under its primary criterion. Related
    # criteria still need a route to its actual locations and repair evidence.
    for group in levels:
        for action in group["actions"]:
            failed_keys = {
                (execution["kind"], str(execution["id"]))
                for execution in action.get("failed_executions") or []
                if execution.get("kind") in {"page", "scan"} and execution.get("id") is not None
            }
            action["related_findings"] = [
                finding for finding in findings
                if (action["sc"] in (finding.get("related_criteria") or []) or any(
                    (kind, str(record[field])) in failed_keys
                    for record in [finding, *(finding.get("occurrences") or [])]
                    for kind, field in (
                        ("page", "check_result_id"), ("scan", "scan_check_result_id"),
                    )
                    if record.get(field) is not None
                ))
                and "SUSPECTED_TEST_CONTENT" not in (finding.get("flags") or [])
                and finding not in action["findings"]
            ]
            action["related_locations"] = {}
            for finding in action["related_findings"]:
                identity = str(finding.get("root_cause_id") or finding.get("id") or "")
                records = [record for record in finding.get("occurrences") or []
                           if isinstance(record, Mapping)] or [finding]
                own_locations = action_guides[identity]["locations"]
                matching = [
                    own_locations[index] for index, record in enumerate(records)
                    if any(
                        (kind, str(record[field])) in failed_keys
                        for kind, field in (
                            ("page", "check_result_id"), ("scan", "scan_check_result_id"),
                        ) if record.get(field) is not None
                    )
                ]
                action["related_locations"][identity] = {
                    "locations": matching or own_locations,
                    "exact_execution_match": bool(matching),
                }
    return {
        "levels": levels, "additional_findings": additional,
        "locations": locations, "targets": targets, "action_guides": action_guides,
    }
