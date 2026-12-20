"""Persist canonical findings once and reference them from derived JSON lists."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_REFERENCE_FIELDS = (
    "root_cause_id", "id", "public_id", "source_finding_ids", "title", "rule_id",
    "criterion", "primary_criterion", "wcag_criterion", "related_criteria", "sc",
    "severity", "priority", "outcome", "result", "status", "finding_status",
    "remediation_status", "verification_status", "in_scope", "journeys",
    "url", "page_url", "selector", "display_selector", "occurrence_count", "page_count",
)
_DERIVED_LISTS = (
    "in_scope_findings", "out_of_scope_findings", "section_b_findings",
    "other_findings", "excluded_test_findings",
)


def project_report_json(context: Mapping[str, Any]) -> dict[str, Any]:
    """Project only known derived lists before the public privacy boundary.

    Canonical arrays, own occurrences/evidence and target action guides retain
    their complete original values. Only the exact canonical object can become
    a reference; an equal ID, copied record or ambiguous membership is not proof.
    The in-memory rendering context is never modified.
    """
    canonical: dict[int, tuple[dict, str] | None] = {}
    for collection in ("findings", "resolved_findings"):
        for index, row in enumerate(context.get(collection) or []):
            if type(row) is not dict or not row.get("root_cause_id"):
                continue
            identity = id(row)
            if identity in canonical:
                canonical[identity] = None
            else:
                canonical[identity] = (row, f"#/{collection}/{index}")
    created = 0

    def references(value):
        nonlocal created
        if type(value) is not list:
            return value
        result = []
        for row in value:
            bound = canonical.get(id(row))
            if bound is None or bound[0] is not row:
                result.append(row)
                continue
            reference = {"finding_ref": bound[1]}
            reference.update({field: row[field] for field in _REFERENCE_FIELDS if field in row})
            if "fix" in row:
                fix = row["fix"]
                reference["fix"] = (
                    {field: fix[field] for field in ("specific", "done_when") if field in fix}
                    if type(fix) is dict else fix
                )
            result.append(reference)
            created += 1
        return result

    def criterion(row):
        if type(row) is not dict:
            return row
        result = dict(row)
        for field in ("findings", "related_findings"):
            if field in row:
                result[field] = references(row[field])
        return result

    result = dict(context)
    if type(context.get("criterion_results")) is list:
        result["criterion_results"] = [criterion(row) for row in context["criterion_results"]]
    if type(context.get("criterion_principles")) is list:
        groups = []
        for group in context["criterion_principles"]:
            if type(group) is dict and type(group.get("criteria")) is list:
                groups.append({**group, "criteria": [criterion(row) for row in group["criteria"]]})
            else:
                groups.append(group)
        result["criterion_principles"] = groups
    for field in _DERIVED_LISTS:
        if field in context:
            result[field] = references(context[field])
    if type(context.get("section_a_journeys")) is list:
        result["section_a_journeys"] = [
            {**group, "findings": references(group["findings"])}
            if type(group) is dict and "findings" in group else group
            for group in context["section_a_journeys"]
        ]
    if created:
        result["json_export_schema"] = {
            "version": 2,
            "finding_reference_key": "finding_ref",
            "reference_format": "JSON Pointer fragment into findings or resolved_findings",
            "canonical_collections": ["findings", "resolved_findings"],
            "canonical_records_unchanged": True,
            "derived_lists": [
                "criterion_results[].findings", "criterion_results[].related_findings",
                "criterion_principles[].criteria[].findings",
                "criterion_principles[].criteria[].related_findings",
                *_DERIVED_LISTS, "section_a_journeys[].findings",
            ],
        }
    return result
