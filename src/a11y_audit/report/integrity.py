"""Canonical presentation contracts; these never alter stored audit decisions."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from html.parser import HTMLParser
from typing import Any

from ..decision.fingerprint import normalize_selector
from ..decision.severity_rubric import (
    PRIORITY_TO_SEVERITY,
    evaluate_element_rubric,
    priority_from_rubric,
)
from ..evidence.packet import strip_tool_attributes
from ..remediation.colors import parse_color

OUTCOMES = {"PASS", "FAIL", "NEEDS_REVIEW", "NOT_APPLICABLE", "NOT_TESTED"}
OUTCOME_ALIASES = {
    "REVIEW": "NEEDS_REVIEW",
    "INCONCLUSIVE": "NEEDS_REVIEW",
    "N/A": "NOT_APPLICABLE",
    "NOT TESTED": "NOT_TESTED",
}
USER_GROUPS = {
    "screen_reader": ("blind", "screen reader", "screen_reader"),
    "low_vision": ("low vision", "low_vision", "colour", "color blind"),
    "motor": ("mobility", "motor", "keyboard", "speech input"),
    "cognitive": ("cognitive", "adhd", "learning"),
    "deaf_hoh": ("deaf", "hearing", "deaf_hoh"),
    "vestibular": ("vestibular", "motion", "seizure"),
}


def outcome(value: Any) -> str:
    clean = str(value or "").upper()
    return clean if clean in OUTCOMES else OUTCOME_ALIASES.get(clean, "NOT_TESTED")


def user_groups(value: Any) -> list[str]:
    text = str(value or "").lower().replace("_", " ")
    result = []
    for group, tokens in USER_GROUPS.items():
        candidate = (
            re.sub(r"\bcolou?r\s*blind(?:ness)?\b", "", text) if group == "screen_reader" else text
        )
        if any(
            re.search(r"\b" + re.escape(token.replace("_", " ")) + r"\b", candidate)
            for token in tokens
        ):
            result.append(group)
    return result


def _detail(item: dict) -> dict:
    value = item.get("finding_detail") or item.get("raw_detail") or item.get("detail") or {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = {}
    return value if isinstance(value, dict) else {}


def _locations(item: dict) -> tuple:
    return tuple(
        sorted(
            (
                str(o.get("page_url_key") or o.get("page_id") or o.get("page_url") or ""),
                str(o.get("selector") or ""),
            )
            for o in item.get("occurrences", [])
        )
    )


def _source_criteria(item: dict) -> list[str]:
    """Union explicit criterion metadata retained behind a representative finding.

    Persistence can group one rule's multiple criterion checks before rendering.
    Read their declared metadata, never infer criteria from prose or reference URLs.
    """
    values: list[Any] = []

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, list):
            for member in value:
                visit(member, depth + 1)
        elif isinstance(value, dict):
            values.extend(value.get(key) for key in ("sc", "criterion", "wcag_criterion"))
            detail = _detail(value)
            values.append(detail.get("source_criteria"))
            for key in ("related_checks", "occurrences", "observations"):
                visit(value.get(key), depth + 1)
                if detail is not value:
                    visit(detail.get(key), depth + 1)

    visit(item)
    return sorted(set(re.findall(r"\d\.\d\.\d+", str(values))))


def finalize_findings(findings: list[dict], pages: list[dict], scope: Any) -> list[dict]:
    """One final object drives IDs, scope, rubric, counts and every rendered card.

    Same-element merges require identical measured location sets, nonempty identical
    fixes and equal lifecycle/outcome. Original observations/evidence remain attached.
    Root ID hashes the canonical rule/fix mechanism, normalized selector pattern,
    measured colors and stable component/template or resource identity. Adding a
    measured occurrence never renames a root; locations have separate occurrence IDs.
    """
    page_journeys = {p.get("url"): p.get("journeys") or [] for p in pages}
    merged: list[dict] = []
    by_fix: dict[tuple, dict] = {}
    for original in findings:
        item = deepcopy(original)
        item["source_finding_ids"] = list(
            dict.fromkeys(
                (item.get("related_finding_ids") or [])
                + [str(item.get("public_id") or item.get("id") or "")]
            )
        )
        item["sc"] = _source_criteria(item)
        item["sources"] = sorted(
            set(
                item.get("sources")
                or [
                    f"{item.get('rule_engine') or item.get('source') or 'check'}:"
                    f"{item.get('rule_id') or ''}"
                ]
            )
        )
        item["outcome"] = outcome(item.get("result") or item.get("status") or "FAIL")
        fix = str(item.get("after_code") or item.get("recommendation") or "").strip()
        if item.get("rule_id") in {"select-name", "form-field-no-name", "label"}:
            # These rules denote the same missing-name condition on the exact
            # measured control. Conflicting/multiple labels need a different fix.
            fix = "add_control_accessible_name"
        locations = _locations(item)
        key = (
            locations,
            fix,
            item["outcome"],
            item.get("finding_status"),
            item.get("remediation_status"),
            item.get("verification_status"),
        )
        if locations and all(selector for _, selector in locations) and fix and key in by_fix:
            target = by_fix[key]
            target["sc"] = sorted(set(target["sc"] + item["sc"]))
            target["sources"] = sorted(set(target["sources"] + item["sources"]))
            target["source_finding_ids"] = list(
                dict.fromkeys(target["source_finding_ids"] + item["source_finding_ids"])
            )
            target.setdefault("merged_findings", []).append(item)
            target.setdefault("all_evidence", []).extend(
                item.get("all_evidence") or item.get("evidence") or []
            )
            for kept, extra in zip(
                sorted(
                    target["occurrences"],
                    key=lambda o: str(o.get("page_url")) + str(o.get("selector")),
                ),
                sorted(
                    item["occurrences"],
                    key=lambda o: str(o.get("page_url")) + str(o.get("selector")),
                ),
                strict=True,
            ):
                kept.setdefault("observations", []).extend(
                    deepcopy(extra.get("observations") or [extra])
                )
                kept.setdefault("evidence", []).extend(deepcopy(extra.get("evidence") or []))
            continue
        merged.append(item)
        if locations and fix:
            by_fix[key] = item
    for item in merged:
        occurrences = item.get("occurrences") or []
        urls = list(dict.fromkeys(o.get("page_url") for o in occurrences if o.get("page_url")))
        if urls:
            item["affected_urls_list"] = urls
            item["url"] = urls[0]
            item["page_count"] = len(urls)
            item["occurrence_count"] = len(occurrences)
        journeys = list(item.get("journeys") or [])
        for url in urls:
            for name in page_journeys.get(url, []):
                if name not in journeys:
                    journeys.append(name)
        item["journeys"] = journeys
        if any(name != "unscoped" for name in journeys):
            item["journeys"] = journeys = [name for name in journeys if name != "unscoped"]
            item["in_scope"] = True
        item["critical_journeys"] = [
            j.name
            for j in (scope.journeys if scope else [])
            if j.name in journeys and j.priority.lower() in {"critical", "high"}
        ]
        item["critical_flow"] = bool(item["critical_journeys"])
        _, _, factors = evaluate_element_rubric(
            str(item.get("rule_id") or ""),
            str(item.get("before_code") or item.get("dom_snippet") or ""),
            str(item.get("selector") or ""),
            item,
            page_count=len(urls),
        )
        item["priority"] = priority_from_rubric(factors["score"], factors)
        item["severity"] = PRIORITY_TO_SEVERITY[item["priority"]]
        factors["journeys"] = item["critical_journeys"]
        item["rubric_factors"] = factors
        item["severity_rationale"] = (
            f"Priority {item['priority']} ({item['severity']}) — {factors.get('rationale', '')}"
        )
        description = re.sub(
            r"\s*\(?affects\s+\d+\s+URLs?\)?", "", str(item.get("description") or ""), flags=re.I
        )
        item["description"] = description.strip()
        recommendation = str(item.get("recommendation") or "")
        if "Update 'element' to satisfy requirements for" in recommendation:
            item["recommendation"] = (
                f"Review the captured target {item.get('selector') or 'in the evidence'} "
                f"under SC {', '.join(item['sc'])}; {item.get('title') or item.get('rule_id')}."
            )
        for field in ("before_code", "dom_snippet", "after_code"):
            if item.get(field):
                item[field] = strip_tool_attributes(str(item[field]))
        steps = str(item.get("reproduction_steps") or "")
        if urls:
            reproduction_url = urls[0]
            steps = re.sub(
                r"(?im)(\b(?:open|navigate to|visit|load)\s+)https?://[^\s<>\"']+",
                lambda match, target=reproduction_url: match[1] + target,
                steps,
                count=1,
            )
        item["reproduction_steps"] = steps
        detail = _detail(item)
        item["ai_status"] = item.get("ai_status") or detail.get("ai_status")
        item["ai_error"] = item.get("ai_error") or detail.get("ai_error")
        colors = {"fg": detail.get("fg_color"), "bg": detail.get("bg_color")}
        for node in detail.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            for check in node.get("any") or []:
                data = check.get("data") or {}
                colors["fg"] = colors["fg"] or data.get("fgColor")
                colors["bg"] = colors["bg"] or data.get("bgColor")
        colors = {
            key: ("#" + "".join(f"{c:02x}" for c in rgb)) if (rgb := parse_color(value)) else value
            for key, value in colors.items()
        }
        snippet = str(item.get("before_code") or item.get("dom_snippet") or "")
        resource = re.search(r"\b(?:src|href)=[\"']([^\"']+)", snippet)
        component = (
            item.get("component_id")
            or item.get("component_fingerprint")
            or item.get("template_id")
            or item.get("template_fingerprint")
            or (resource[1] if resource else "")
        )
        mechanism = (
            "add_control_accessible_name"
            if item.get("rule_id")
            in {
                "select-name",
                "form-field-no-name",
                "label",
            }
            else item.get("root_cause_mechanism") or item.get("rule_id")
        )
        root_key = [
            mechanism,
            normalize_selector(str(item.get("root_cause_selector") or item.get("selector") or "")),
            colors,
            component,
        ]
        item["root_cause_id"] = (
            "A11Y-" + hashlib.sha256(json.dumps(root_key, sort_keys=True).encode()).hexdigest()[:10]
        )
        item["public_id"] = item["id"] = item["root_cause_id"]
        item["wcag_criterion"] = ", ".join(item["sc"])
        item["users_affected"] = user_groups(
            item.get("users_affected") or factors.get("affects_assistive_tech")
        )
        for occurrence in occurrences:
            occurrence_detail = _detail(occurrence)
            for key in ("ai_classification", "ai_reason", "ai_status", "ai_error"):
                if key not in occurrence and key in occurrence_detail:
                    occurrence[key] = occurrence_detail[key]
            if occurrence.get("html"):
                occurrence["html"] = strip_tool_attributes(str(occurrence["html"]))
            occurrence["root_cause_id"] = item["root_cause_id"]
            occurrence["occurrence_id"] = (
                occurrence.get("occurrence_id")
                or occurrence.get("id")
                or (
                    "OCC-"
                    + hashlib.sha256(
                        json.dumps(
                            [
                                occurrence.get("page_url"),
                                occurrence.get("selector"),
                                occurrence.get("rule_id"),
                            ],
                            sort_keys=True,
                        ).encode()
                    ).hexdigest()[:16]
                )
            )
        item["ai_distribution"] = ai_distribution(occurrences)
    return merged


def ai_distribution(occurrences: list[dict]) -> dict:
    """Per-occurrence verdicts only; absent verdicts remain explicitly unclassified."""
    counts = Counter()
    for occurrence in occurrences:
        detail = _detail(occurrence)
        if occurrence.get("ai_status") in {"ERROR", "BLOCKED", "NOT_ATTEMPTED"}:
            continue
        value = occurrence.get("ai_classification") or detail.get("ai_classification")
        if value:
            counts[str(value)] += 1
    return {
        "sample_size": sum(counts.values()),
        "total_occurrences": len(occurrences),
        "counts": dict(counts),
        "unclassified": len(occurrences) - sum(counts.values()),
    }


def reconcile_register(issues: list[dict], checks: list[dict], pages: list[dict]) -> list[dict]:
    """Compare saved register with same-page/SC actual checks; never invent a retest."""
    rows = []
    failed_urls = {
        p.get("url") for p in pages if p.get("execution", {}).get("page_state") == "FAILED"
    }
    rank = {"FAIL": 0, "NEEDS_REVIEW": 1, "PASS": 2, "NOT_APPLICABLE": 3, "NOT_TESTED": 4}
    for issue in issues:
        url = issue.get("url") or issue.get("page_url")
        criteria = set(re.findall(r"\d\.\d\.\d+", str(issue.get("wcag_criterion") or "")))
        actual = [c for c in checks if c.get("url") == url and c.get("criterion") in criteria]
        verdict = min(
            (outcome(c.get("result")) for c in actual), key=lambda v: rank[v], default="NOT_TESTED"
        )
        if url in failed_urls:
            verdict = "NOT_TESTED"
        baseline = str(issue.get("baseline_status") or issue.get("status") or "Unknown")
        expected = (
            "FAIL"
            if baseline.upper().replace("_", " ") == "NOT FIXED"
            else "PASS"
            if baseline.upper() == "FIXED"
            else None
        )
        agreement = (
            ("yes" if verdict == expected else "no")
            if expected and verdict in {"PASS", "FAIL"}
            else "not_assessable"
        )
        rows.append(
            {
                "issue_number": issue.get("issue_number") or issue.get("id"),
                "sc": sorted(criteria),
                "url": url,
                "baseline_status": baseline,
                "retest_status": verdict,
                "retest_method": "automated"
                if actual and verdict != "NOT_TESTED"
                else "requires_manual",
                "agreement": agreement,
                "heuristic_gap": expected == "FAIL" and verdict == "PASS",
                "check_ids": [c.get("id") for c in actual],
                "limitation": (
                    "Same-page criterion signals do not prove every baseline element "
                    "or site-wide instance was retested."
                ),
            }
        )
    return rows


def canonical_metrics(context: dict) -> dict:
    """Denominators: findings=merged root cards; screenshots=real capture attempts;
    image_pixels=unique DOM image items; documents=discovered resources, not host links.
    Historical unknown counts remain unknown rather than becoming invented zeros.
    """
    findings = context["findings"]
    capture = context["screenshot_accounting"]
    image = context["image_pixel_summary"]
    documents = context["document_stage_counts"]
    return {
        "root_causes": len(findings),
        "open_fail_root_causes": sum(f.get("outcome") == "FAIL" for f in findings),
        "review_tasks": len(context["manual_review_queue"]),
        "pages": context["page_execution_summary"],
        "criteria": dict(Counter(r["audit_outcome"] for r in context["coverage_matrix"])),
        "screenshots": {
            k: capture.get(k)
            for k in (
                "attempted",
                "captured",
                "failed_attempts",
                "not_attempted",
                "record_count",
                "historical_accounting",
            )
        },
        "image_pixels": image,
        "documents": documents,
        "advisories": len(context.get("displayed_ai_advisories") or []),
        "advisory_breakdown": dict(
            Counter(item["kind"] for item in context.get("displayed_ai_advisories") or [])
        ),
        "suggestions": sum(bool(f.get("after_code")) for f in findings),
        "triage": context["ai_triage_summary"],
        "priority": dict(Counter(f["priority"] for f in findings)),
        "severity": dict(Counter(f["severity"] for f in findings)),
    }


def validate_metrics(context: dict) -> None:
    metrics = context["report_metrics"]
    captures = metrics["screenshots"]
    if captures["attempted"] != captures["captured"] + captures["failed_attempts"]:
        raise ValueError("Screenshot attempted must equal captured plus failed attempts")
    if captures["record_count"] != captures["attempted"] + captures["not_attempted"]:
        raise ValueError("Screenshot records do not reconcile")
    images = metrics["image_pixels"]
    if images["total"] != images["pixels_captured"] + images["no_pixels_captured"] + images.get(
        "not_attempted", 0
    ):
        raise ValueError("Image pixel inventory does not reconcile")
    if metrics["root_causes"] != sum(metrics["priority"].values()) or metrics["root_causes"] != sum(
        metrics["severity"].values()
    ):
        raise ValueError("Root cause priority/severity counts do not reconcile")
    for item in context["findings"]:
        if item["priority"] != priority_from_rubric(
            item["rubric_factors"]["score"], item["rubric_factors"]
        ):
            raise ValueError("Finding priority disagrees with final rubric")
    documents = metrics["documents"]
    if documents["total"] != documents["fetched"] + documents["failed_fetch"] + documents.get(
        "fetch_unknown", 0
    ):
        raise ValueError("Discovered document transport stages do not reconcile")
    if context["summary"]["finding_count"] != metrics["root_causes"]:
        raise ValueError("Executive summary root causes do not reconcile")
    cards = [f for group in context["section_a_journeys"] for f in group["findings"]]
    cards += context["section_b_findings"]
    if Counter(f["root_cause_id"] for f in cards) != Counter(
        f["root_cause_id"] for f in context["findings"]
    ):
        raise ValueError("Each root-cause card must appear exactly once across report sections")


class _PresentationText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.excluded = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in {"pre", "code", "script", "style"}:
            self.excluded += 1

    def handle_endtag(self, tag):
        if tag in {"pre", "code", "script", "style"}:
            self.excluded = max(0, self.excluded - 1)

    def handle_data(self, data):
        if not self.excluded:
            self.parts.append(data)


def lint_presentation(rendered: str) -> None:
    """Reject template leaks in generated prose, preserving legitimate source-code evidence."""
    parser = _PresentationText()
    parser.feed(rendered)
    text = " ".join(parser.parts)
    if re.search(r"'element'|\b(?:undefined|null|NaN)\b|\[object Object\]|\{\{", text):
        raise ValueError("Report presentation contains an unresolved template value")
