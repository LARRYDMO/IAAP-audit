"""Canonical presentation contracts; these never alter stored audit decisions."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from copy import deepcopy
from html.parser import HTMLParser
from typing import Any

from ..decision.fingerprint import extract_element_root_cause_key, normalize_selector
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


def _bind_card_ids(findings: list[dict[str, Any]]) -> None:
    """Keep established IDs unless distinct cards share the same presentation key."""
    counts = Counter(item["root_cause_id"] for item in findings)
    reserved = set(counts)
    variants: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in findings:
        base = item["root_cause_id"]
        if counts[base] > 1:
            # The grouping stage distinguishes rules, lifecycle and measured states
            # that can share a repair mechanism and normalized selector.
            variants[base, extract_element_root_cause_key(item)].append(item)

    for (base, group_key), cards in variants.items():
        for item in cards:
            key: list[Any] = [base, group_key]
            if len(cards) > 1:
                # Ungrouped or redacted records may still have identical group keys.
                key.extend([
                    sorted(map(str, item["source_finding_ids"])), _locations(item),
                    item["outcome"], item.get("after_code") or item.get("recommendation"),
                ])
            digest = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()
            candidate = f"A11Y-{digest[:10]}"
            suffix = 1
            while candidate in reserved:
                suffix += 1
                candidate = f"A11Y-{digest[:10]}-{suffix}"
            reserved.add(candidate)
            item["root_cause_id"] = candidate

    for item in findings:
        item["public_id"] = item["id"] = item["root_cause_id"]
        for occurrence in item.get("occurrences") or []:
            occurrence["root_cause_id"] = item["root_cause_id"]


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
    _bind_card_ids(merged)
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


def _norm_path(url: str | None) -> str:
    """Return lowercase path without trailing slash or query string."""
    if not url:
        return "/"
    from urllib.parse import urlparse

    parsed = urlparse(str(url).strip())
    path = (parsed.path or "/").rstrip("/") or "/"
    return path.lower()


def reconcile_register(issues: list[dict], checks: list[dict], pages: list[dict]) -> list[dict]:
    """Compare saved register with same-page/SC actual checks; never invent a retest."""
    rows = []
    failed_pages_by_path: dict[str, dict] = {}
    skipped_paths: set[str] = set()
    redirect_paths: dict[str, str] = {}
    for p in pages:
        p_url = p.get("url") or ""
        exec_info = p.get("execution") or {}
        final_url = exec_info.get("final_url") or p_url
        p_path = _norm_path(p_url)
        f_path = _norm_path(final_url)
        if p_path != f_path:
            redirect_paths[p_path] = f_path
        if exec_info.get("page_state") == "FAILED" or p.get("status") == "error":
            failed_pages_by_path[p_path] = p
            failed_pages_by_path[f_path] = p
        elif (
            p.get("status") == "skipped_template_cluster"
            or p.get("audit_completeness") == "SKIPPED"
        ):
            skipped_paths.add(p_path)
            skipped_paths.add(f_path)

    rank = {"FAIL": 0, "NEEDS_REVIEW": 1, "PASS": 2, "NOT_APPLICABLE": 3, "NOT_TESTED": 4}
    for issue in issues:
        url = issue.get("url") or issue.get("page_url")
        issue_path = redirect_paths.get(_norm_path(url), _norm_path(url))
        criteria = set(re.findall(r"\d\.\d\.\d+", str(issue.get("wcag_criterion") or "")))

        # Match on exact URL first, then fall back to normalized path (handles domain redirects)
        actual = [c for c in checks if c.get("url") == url and c.get("criterion") in criteria]
        if not actual and url:
            actual = [
                c
                for c in checks
                if _norm_path(c.get("url")) == issue_path and c.get("criterion") in criteria
            ]

        verdict = min(
            (outcome(c.get("result")) for c in actual), key=lambda v: rank[v], default="NOT_TESTED"
        )
        retest_method = "automated" if actual and verdict != "NOT_TESTED" else "requires_manual"
        tool_outcome = verdict

        if issue_path in failed_pages_by_path:
            failed_p = failed_pages_by_path[issue_path]
            http_code = (failed_p.get("execution") or {}).get("http_status")
            verdict = "NOT_TESTED"
            retest_method = "page_failed"
            tool_outcome = f"PAGE_FAILED (HTTP {http_code})" if http_code else "PAGE_FAILED"
        elif not actual and issue_path in skipped_paths:
            verdict = "NOT_TESTED"
            retest_method = "page_skipped"
            tool_outcome = "PAGE_SKIPPED"

        baseline = str(issue.get("baseline_status") or issue.get("status") or "Unknown")
        expected = (
            "FAIL"
            if baseline.upper().replace("_", " ") == "NOT FIXED"
            else "PASS"
            if baseline.upper() == "FIXED"
            else None
        )
        if retest_method == "page_skipped":
            agreement = "page_skipped"
        elif expected and verdict in {"PASS", "FAIL"}:
            agreement = "yes" if verdict == expected else "no"
        else:
            agreement = "not_assessable"
        rows.append(
            {
                "issue_number": issue.get("issue_number") or issue.get("id"),
                "sc": sorted(criteria),
                "url": url,
                "matched_path": issue_path,
                "baseline_status": baseline,
                "retest_status": verdict,
                "tool_outcome": tool_outcome,
                "retest_method": retest_method,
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
    scope_summary = context.get("scope_summary") or context.get("executive_summary_counts")
    if scope_summary:
        in_t = scope_summary["in_scope"]["total"]
        out_t = scope_summary["out_of_scope"]["total"]
        if in_t + out_t != scope_summary["total"]:
            raise ValueError("Scope summary in_scope + out_of_scope must equal total")
    criterion_results = context.get("criterion_results")
    if criterion_results is not None:
        expected_count = 86 if context.get("wcag_level") == "AAA" else 55
        if len(criterion_results) != expected_count:
            raise ValueError(
                f"Expected {expected_count} criterion results, got {len(criterion_results)}"
            )
        grid_counts = context.get("verdict_grid_counts") or {}
        actual_verdicts = Counter(cr["verdict"] for cr in criterion_results)
        for key in (
            "NOT_MET",
            "NEEDS_VERIFICATION",
            "NO_ISSUES_FOUND",
            "MET_CONFIRMED",
            "NOT_APPLICABLE",
            "NOT_TESTED",
        ):
            if key in grid_counts and grid_counts[key] != actual_verdicts.get(key, 0):
                raise ValueError(f"Verdict grid count mismatch for {key}")
        for cr in criterion_results:
            if cr.get("verdict") == "NOT_MET":
                for f in cr.get("findings") or []:
                    fix = f.get("fix") or {}
                    spec = str(fix.get("specific") or "")
                    if (
                        not spec
                        or "to satisfy requirements for" in spec
                        or spec.startswith("Update '")
                    ):
                        raise ValueError(
                            f"Generic or missing fix on {cr['sc']} ({f.get('root_cause_id')})"
                        )
                    if not str(fix.get("done_when") or "").strip():
                        raise ValueError(
                            f"Missing done_when on {cr['sc']} ({f.get('root_cause_id')})"
                        )
    cards = [f for group in context["section_a_journeys"] for f in group["findings"]]
    cards += context["section_b_findings"]
    expected = Counter(f["root_cause_id"] for f in context["findings"])
    if len(expected) != len(context["findings"]):
        raise ValueError("Distinct findings must have unique root-cause card IDs")
    if Counter(f["root_cause_id"] for f in cards) != expected:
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
