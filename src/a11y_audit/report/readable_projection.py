"""Limit readable HTML sanitization to the fields its template actually reads."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from jinja2 import Environment, meta, nodes

from ..language_dates import is_date_label

_CARD_FIELDS = frozenset({
    "outcome", "result", "status", "root_cause_id", "title", "priority", "severity",
    "occurrence_count", "in_scope", "flags", "rule_id", "scope_known", "document_count",
    "host_reference_count", "display_selector", "selector", "url", "description",
    "expected_condition", "observed_condition", "quality_warning", "ai_error",
    "capture_qualifications", "fix", "recommendation", "duplicate_title_proposals",
    "before_code", "after_code", "reproduction_steps", "finding_status",
    "remediation_status", "verification_status", "preview_verification", "rule_engine",
    "source_finding_ids", "severity_rationale", "rubric_factors", "pixels_captured",
    "capture_method", "capture_failure_reason", "occurrences", "ai_distribution",
})
_OCCURRENCE_FIELDS = frozenset({
    "occurrence_id", "page_url", "url", "display_selector", "selector",
})
_COVERAGE_FIELDS = frozenset({
    "sc", "understanding_url", "title", "requires", "fix_pattern", "automation_limits",
    "verdict_label", "elements_checked", "verdict",
})
_ACTION_FIELDS = _COVERAGE_FIELDS | frozenset({
    "anchor_id", "level", "impact", "incomplete", "incomplete_summary", "coverage",
    "findings", "related_findings", "related_locations", "verdict_meaning", "manual_checks",
})
_RELATED_FIELDS = frozenset({"root_cause_id", "title", "primary_criterion"})
_LOCATION_FIELDS = frozenset({"selector", "url"})


def _fields(value: Any, selected: frozenset[str]) -> Any:
    # Unknown/custom records keep their original mapping and ownership behavior.
    if type(value) is not dict:
        return value
    return {key: item for key, item in value.items() if key in selected}


def _card(value: Any) -> Any:
    result = _fields(value, _CARD_FIELDS)
    if type(value) is dict and type(value.get("occurrences")) is list:
        result["occurrences"] = [
            _fields(row, _OCCURRENCE_FIELDS) for row in value["occurrences"]
        ]
    return result


def _action(value: Any) -> Any:
    result = _fields(value, _ACTION_FIELDS)
    if type(value) is not dict:
        return result
    if type(value.get("findings")) is list:
        result["findings"] = [_card(row) for row in value["findings"]]
    if type(value.get("related_findings")) is list:
        result["related_findings"] = [
            _fields(row, _RELATED_FIELDS) for row in value["related_findings"]
        ]
    if type(value.get("related_locations")) is dict:
        related = {}
        for identity, binding in value["related_locations"].items():
            projected = _fields(binding, frozenset({"locations", "exact_execution_match"}))
            if type(binding) is dict and type(binding.get("locations")) is list:
                projected["locations"] = [
                    _fields(row, _LOCATION_FIELDS) for row in binding["locations"]
                ]
            related[identity] = projected
        result["related_locations"] = related
    return result


def _sections(value: Any) -> Any:
    if type(value) is not dict:
        return value
    # Action guides retain every own location, measurement and image. Review tasks
    # remain complete at their separate root; neither is rebuilt or shortened here.
    result = _fields(value, frozenset({
        "levels", "additional_findings", "locations", "action_guides",
    }))
    if type(value.get("levels")) is list:
        groups = []
        for group in value["levels"]:
            projected = _fields(group, frozenset({"level", "criteria", "actions"}))
            if type(group) is dict:
                if type(group.get("criteria")) is list:
                    projected["criteria"] = [
                        _fields(row, _COVERAGE_FIELDS) for row in group["criteria"]
                    ]
                if type(group.get("actions")) is list:
                    projected["actions"] = [_action(row) for row in group["actions"]]
            groups.append(projected)
        result["levels"] = groups
    if type(value.get("additional_findings")) is list:
        result["additional_findings"] = [_card(row) for row in value["additional_findings"]]
    return result


def _date_review(item: Any, environment: Environment) -> Any:
    """Qualify historical date guesses in print without changing recorded evidence."""
    if not isinstance(item, Mapping) or item.get("rule_id") != "language-of-parts":
        return item
    occurrences = item.get("occurrences")
    if not isinstance(occurrences, list):
        return item
    updated = occurrences
    for index, occurrence in enumerate(occurrences):
        if not isinstance(occurrence, Mapping):
            continue
        evidence = occurrence.get("evidence") or {}
        if not isinstance(evidence, Mapping):
            continue
        source = evidence.get("html") or evidence.get("dom_snippet") or occurrence.get("html")
        if not isinstance(source, str):
            continue
        if not is_date_label(environment.filters["striptags"](source)):
            continue
        if updated is occurrences:
            updated = list(occurrences)
        updated[index] = {
            **occurrence,
            "evidence": {
                **evidence,
                "observed_condition": "A date alone does not establish a language change.",
                "expected_condition": (
                    "Check the surrounding passage. Add a language tag only for a confirmed "
                    "change of language."
                ),
            },
        }
    return item if updated is occurrences else {**item, "occurrences": updated}


def project_readable_presentation(
    context: Mapping[str, Any], environment: Environment, template_name: str,
) -> dict[str, Any]:
    """Select readable template inputs before the unchanged public privacy pass.

    This is a disposable view only. The canonical findings, all export inventories,
    evidence, action guides, review tasks and criterion verdicts are not modified.
    Technical templates and templates with dependencies retain their full context.
    """
    if template_name != "report_readable.html" or environment.loader is None:
        return dict(context)
    source, _, _ = environment.loader.get_source(environment, template_name)
    syntax = environment.parse(source)
    if environment.extensions or any(syntax.find_all((
        nodes.Extends, nodes.Include, nodes.Import, nodes.FromImport,
    ))):
        return dict(context)
    required = meta.find_undeclared_variables(syntax)
    result = {key: value for key, value in context.items() if key in required}
    if type(result.get("criterion_results")) is list:
        result["criterion_results"] = [
            _fields(row, frozenset({"sc"})) for row in result["criterion_results"]
        ]
    queue = result.get("manual_review_queue")
    if type(queue) is list:
        # Keep the canonical queue by reference unless a date needs display-only guidance.
        for index, item in enumerate(queue):
            reviewed = _date_review(item, environment)
            if reviewed is item:
                continue
            if result["manual_review_queue"] is queue:
                result["manual_review_queue"] = list(queue)
            result["manual_review_queue"][index] = reviewed
    if "readable_report" in result:
        result["readable_report"] = _sections(result["readable_report"])
    return result
