"""Root-cause duplicate finding clustering and evidence deduplication.

Pre-groups findings in code by (rule, ancestor component, element tag/shape),
then uses LLM contextual reasoning to group findings sharing an underlying
architectural root cause and single fix.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any

from ..ai.call_wrapper import AICallWrapper
from ..ai.schemas import ClusterRootCauseResult, FindingClusterGroup

LOGGER = logging.getLogger(__name__)

CLUSTER_PROMPT_TEMPLATE = """Here are {count} findings with their selectors, HTML and URLs:
{findings_json}

Group findings that share one root cause (same component, same missing attribute).
For each group give one fix that resolves all members.

Return ONLY JSON matching the schema."""


def _html_shape(snippet: str) -> str:
    """Extract tag name and sorted attribute names to capture element DOM shape."""
    if not snippet:
        return "empty"
    tag_match = re.search(r"<([a-zA-Z0-9_-]+)", snippet)
    tag = tag_match.group(1).lower() if tag_match else "unknown"
    attr_names = re.findall(r"([a-zA-Z0-9_-]+)\s*=", snippet[:150])
    sorted_attrs = ",".join(sorted(set(attr_names[:4])))
    return f"{tag}[{sorted_attrs}]"


def precluster_in_code(findings: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Group findings in code by rule, component/template, and HTML shape."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        rule = str(f.get("rule_id") or f.get("rule") or "rule")
        component = str(f.get("component_id") or f.get("template_id") or "")
        snippet = str(f.get("dom_snippet") or f.get("html") or f.get("target_html") or "")
        shape = _html_shape(snippet)

        group_key = f"{rule}::{component}::{shape}"
        groups.setdefault(group_key, []).append(f)
    return groups


def cluster_findings_by_root_cause(
    caller: AICallWrapper,
    findings: list[dict[str, Any]],
) -> ClusterRootCauseResult:
    """Group duplicate findings by root cause with single unified fixes."""
    if not findings:
        return ClusterRootCauseResult(groups=[])

    # If small single finding, return immediate single-item group
    if len(findings) == 1:
        f = findings[0]
        fid = str(f.get("public_id") or f.get("id") or "1")
        criterion = str(f.get("wcag_criterion") or f.get("criterion") or "")
        return ClusterRootCauseResult(
            groups=[
                FindingClusterGroup(
                    title=str(f.get("title") or "Accessibility finding"),
                    finding_ids=[fid],
                    root_cause=str(f.get("description") or "Accessibility rule violation"),
                    single_fix=str(f.get("recommendation") or "Apply accessible attribute"),
                    related_wcag=[criterion] if criterion else [],
                )
            ]
        )

    # Prepare compact payload for the model
    findings_summary = []
    for f in findings:
        fid = str(f.get("public_id") or f.get("id") or "")
        findings_summary.append(
            {
                "finding_id": fid,
                "selector": f.get("selector", ""),
                "html": str(f.get("dom_snippet") or f.get("html") or "")[:200],
                "url": f.get("url") or f.get("page_url") or "",
                "rule": f.get("rule_id") or f.get("rule") or "",
                "wcag": f.get("wcag_criterion") or f.get("criterion") or "",
            }
        )

    user_text = CLUSTER_PROMPT_TEMPLATE.format(
        count=len(findings_summary),
        findings_json=json.dumps(findings_summary, indent=2),
    )

    system_instruction = (
        "You are an accessibility systems engineer analyzing duplicate findings. "
        "Group defects that stem from the exact same component or code template bug. "
        "Provide a clear root-cause diagnosis and a single canonical fix for each cluster."
    )

    call_res = caller.ask(
        system=system_instruction,
        user_text=user_text,
        schema_cls=ClusterRootCauseResult,
        prompt_version="cluster-v1",
        task_name="cluster_findings",
    )
    return call_res.data


def deduplicate_evidence_rows(evidence_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate identical evidence rows by sha256 or content hash while preserving order."""
    seen: set[str] = set()
    deduped: list[dict[str, Any]] = []

    for ev in evidence_rows:
        sha = ev.get("sha256")
        if not sha:
            content_str = f"{ev.get('evidence_type')}::{ev.get('content')}::{ev.get('file_path')}"
            sha = hashlib.sha256(content_str.encode("utf-8")).hexdigest()

        if sha not in seen:
            seen.add(sha)
            deduped.append(ev)

    return deduped
