"""Static WCAG 2.2 AA, rule, and remediation catalogues plus Part B verdict/card builders."""

from __future__ import annotations

import re
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_CATALOGUE_DIR = _REPO_ROOT / "catalogue"

_EFFORT_ORDER = {"S": 0, "M": 1, "L": 2}
_PRIORITY_ORDER = {"P1": 0, "P2": 1, "P3": 2, "P4": 3}

_VERDICT_MEANINGS = {
    "NOT_MET": (
        "Automated testing found at least one failure. "
        "The rule is not met until the issues below are fixed."
    ),
    "NEEDS_VERIFICATION": (
        "The tool found content this rule applies to but cannot decide on its own. "
        "An auditor must check the items listed."
    ),
    "NO_ISSUES_FOUND": (
        "Automated checks passed on {pages_checked} inspected page(s). "
        "Automated checks cover part of this rule; see What a human must still check."
    ),
    "MET_CONFIRMED": "An auditor confirmed this criterion is met.",
    "NOT_APPLICABLE": "No content of this type was found on the inspected pages.",
    "NOT_TESTED": "This rule was not evaluated.",
}

_VERDICT_LABELS = {
    "NOT_MET": "NOT MET",
    "NEEDS_VERIFICATION": "NEEDS VERIFICATION",
    "NO_ISSUES_FOUND": "NO ISSUES FOUND (automated)",
    "MET_CONFIRMED": "MET (auditor confirmed)",
    "NOT_APPLICABLE": "NOT APPLICABLE",
    "NOT_TESTED": "NOT TESTED",
}

_VERDICT_BADGE_CLASS = {
    "NOT_MET": "verdict-not-met",
    "NEEDS_VERIFICATION": "verdict-review",
    "NO_ISSUES_FOUND": "verdict-no-issues",
    "MET_CONFIRMED": "verdict-met",
    "NOT_APPLICABLE": "verdict-na",
    "NOT_TESTED": "verdict-not-tested",
}

_HASHED_CLASS_RE = re.compile(r"\.(svelte-|css-|sc-|jsx-|a11y-)[A-Za-z0-9_-]+")


@lru_cache(maxsize=1)
def load_criteria_catalogue() -> list[dict[str, Any]]:
    """Load the 55 WCAG 2.2 Level A/AA criteria from catalogue/wcag22_aa.yaml."""
    path = _CATALOGUE_DIR / "wcag22_aa.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("criteria") or [])


@lru_cache(maxsize=1)
def load_rules_catalogue() -> dict[str, dict[str, Any]]:
    """Load automated rule definitions keyed by rule id from catalogue/rules.yaml."""
    path = _CATALOGUE_DIR / "rules.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(r["id"]): dict(r) for r in (data.get("rules") or []) if r.get("id")}


@lru_cache(maxsize=1)
def load_remediation_catalogue() -> dict[str, dict[str, Any]]:
    """Load remediation templates keyed by template key from catalogue/remediation.yaml."""
    path = _CATALOGUE_DIR / "remediation.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {str(k): dict(v) for k, v in (data.get("templates") or {}).items()}


def shorten_selector_for_display(selector: str) -> str:
    """Shorten brittle full DOM paths and strip scanner data-a11y-* attributes (N13, #6)."""
    sel = (selector or "").strip()
    sel = re.sub(r"\[data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]\]", "", sel).strip()
    if not sel or sel.startswith("#"):
        return sel
    parts = [p.strip() for p in sel.split(" > ") if p.strip()]
    if len(parts) <= 3:
        return sel
    anchor_idx = 0
    for idx in range(len(parts) - 1, -1, -1):
        part = parts[idx]
        if "#" in part:
            anchor_idx = idx
            break
        cleaned = _HASHED_CLASS_RE.sub("", part)
        if "." in cleaned and not cleaned.endswith("."):
            anchor_idx = idx
            break
    if anchor_idx > 0:
        tail = " > ".join(_HASHED_CLASS_RE.sub("", p) for p in parts[anchor_idx:])
        return tail
    return " > ".join(parts[-3:])


def criterion_verdict(
    outcomes: list[str],
    coverage: dict[str, Any],
    auditor_decisions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Derive the §B2 criterion verdict mechanically from stored outcomes and coverage.

    Precedence: NOT_MET > NEEDS_VERIFICATION > NO_ISSUES_FOUND > NOT_APPLICABLE > NOT_TESTED.
    An auditor decision overrides automated verdicts.
    """
    normalized = [str(o or "").upper() for o in outcomes if o]
    pages_skipped = int(coverage.get("pages_skipped") or 0)
    pages_failed = int(coverage.get("pages_failed") or 0)
    docs_failed = int(coverage.get("docs_failed") or 0)
    pages_checked = int(coverage.get("pages_checked") or 0)
    incomplete = bool(
        coverage.get("incomplete") or pages_skipped > 0 or pages_failed > 0 or docs_failed > 0
    )

    reasons: list[str] = list(coverage.get("reasons") or [])
    if pages_skipped > 0 and not any("skipped" in r.lower() for r in reasons):
        reasons.append(f"{pages_skipped} page(s) skipped")
    if pages_failed > 0 and not any("failed" in r.lower() for r in reasons):
        reasons.append(f"{pages_failed} page(s) failed to load")
    if docs_failed > 0 and not any("document" in r.lower() for r in reasons):
        reasons.append(f"{docs_failed} document(s) unavailable")

    if auditor_decisions and auditor_decisions.get("verdict"):
        verdict = str(auditor_decisions["verdict"])
    elif "FAIL" in normalized:
        verdict = "NOT_MET"
    elif "NEEDS_REVIEW" in normalized:
        verdict = "NEEDS_VERIFICATION"
    elif "PASS" in normalized:
        verdict = "NO_ISSUES_FOUND"
    elif normalized and all(o == "NOT_APPLICABLE" for o in normalized):
        verdict = "NOT_APPLICABLE"
    else:
        verdict = "NOT_TESTED"

    meaning = _VERDICT_MEANINGS.get(verdict, "").format(pages_checked=pages_checked)
    if verdict == "NOT_TESTED" and reasons:
        meaning = f"This rule was not evaluated ({'; '.join(reasons)})."

    return {
        "verdict": verdict,
        "label": _VERDICT_LABELS.get(verdict, verdict),
        "badge_class": _VERDICT_BADGE_CLASS.get(verdict, "verdict-not-tested"),
        "meaning": meaning,
        "incomplete": incomplete,
        "incomplete_summary": "; ".join(reasons) if incomplete and reasons else "",
        "reasons": reasons,
    }


class _SafeFormatDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _safe_format(template: str, mapping: _SafeFormatDict) -> str:
    """Format a remediation template string without crashing on literal CSS braces."""
    try:
        return template.format_map(mapping)
    except (ValueError, KeyError):
        out = template
        for k, v in mapping.items():
            out = out.replace("{" + str(k) + "}", str(v))
        return out


def resolve_finding_fix(finding: dict[str, Any]) -> dict[str, Any]:
    """Build structured fix object from catalogue/remediation.yaml (B6 & N12)."""
    rules = load_rules_catalogue()
    templates = load_remediation_catalogue()
    rule_id = str(finding.get("rule_id") or "")
    rule_meta = rules.get(rule_id) or {}
    template_key = rule_meta.get("fix_template")

    # Infer template from rule_id or criterion when not explicitly mapped
    if not template_key:
        crit = str(finding.get("wcag_criterion") or "")
        if "contrast" in rule_id and "contextual" in rule_id:
            template_key = "contrast_over_image"
        elif "contrast" in rule_id:
            template_key = "contrast_solid"
        elif "link-in-text" in rule_id or "color-alone" in rule_id:
            template_key = "inline_link_cue"
        elif "duplicate-link" in rule_id:
            template_key = "link_distinct_names"
        elif "link-name" in rule_id:
            template_key = "link_name"
        elif "select-name" in rule_id or "form-field" in rule_id:
            template_key = "form_label"
        elif "error" in rule_id:
            template_key = "error_text"
        elif "pause" in rule_id or "animation" in rule_id:
            template_key = "pause_control"
        elif "caption" in rule_id:
            template_key = "captions_track"
        elif "media-prerecorded" in rule_id:
            template_key = "video_text_alternative"
        elif "list" in rule_id:
            template_key = "list_markup"
        elif "h1" in rule_id or "heading" in rule_id:
            template_key = "single_h1"
        elif "aria" in rule_id:
            template_key = "aria_on_trigger"
        elif "target-size" in rule_id or crit == "2.5.8":
            template_key = "target_size"
        elif "focus-not-obscured" in rule_id or crit == "2.4.11":
            template_key = "scroll_padding"
        elif "focus-visible" in rule_id or crit == "2.4.7":
            template_key = "focus_style"
        elif "bypass" in rule_id or "skip-link" in rule_id or crit == "2.4.1":
            template_key = "skip_link"
        elif "title" in rule_id or crit == "2.4.2":
            template_key = "page_title"
        elif "lang" in rule_id or crit in ("3.1.1", "3.1.2"):
            template_key = "lang_attr"

    tpl = templates.get(str(template_key or ""))
    detail = finding.get("detail") if isinstance(finding.get("detail"), dict) else {}
    snippet = str(finding.get("dom_snippet") or finding.get("before_code") or "")
    display_sel = shorten_selector_for_display(str(finding.get("selector") or "target element"))
    component = str(finding.get("component_label") or finding.get("component") or display_sel)
    if not display_sel and snippet:
        cls_m = re.search(r'\bclass=["\']([^"\']+)["\']', snippet)
        tag_m = re.search(r"<([a-zA-Z0-9_-]+)", snippet)
        if cls_m:
            first_cls = cls_m.group(1).split()[0]
            display_sel = f".{first_cls}"
        elif tag_m:
            display_sel = tag_m.group(1).lower()

    src_m = re.search(r'\bsrc=["\']([^"\']+)["\']', snippet, re.I)
    observed_src = detail.get("src") or (src_m.group(1) if src_m else "") or "/media/video.mp4"
    href_matches = re.findall(r'\bhref=["\']([^"\']+)["\']', snippet, re.I)
    observed_href_a = detail.get("href_a") or (href_matches[0] if href_matches else "#")
    observed_href_b = detail.get("href_b") or (
        href_matches[1] if len(href_matches) > 1 else observed_href_a
    )
    text_m = re.sub(r"<[^>]+>", " ", snippet).strip()
    observed_link_name = (
        detail.get("link_text") or (text_m[:60] if text_m else "") or "Link text"
    )
    req_ratio = detail.get("required_ratio") or (
        "3.00" if detail.get("is_large_text") else "4.50"
    )
    old_color = detail.get("fg_color") or detail.get("old_color") or "#777777"
    new_color = detail.get("suggested_fg") or detail.get("new_color") or "#1f2937"

    fmt = _SafeFormatDict(
        selector=display_sel,
        stable_selector=display_sel,
        component=component,
        video=display_sel,
        element=display_sel,
        property=detail.get("property") or "color",
        old=old_color,
        new=new_color,
        old_ratio=detail.get("ratio") or detail.get("contrast_ratio") or "below threshold",
        new_ratio=req_ratio,
        required_ratio=req_ratio,
        token=detail.get("token") or "design token",
        bg_max=detail.get("bg_max") or "background",
        threshold=req_ratio,
        name=observed_link_name,
        href_a=observed_href_a,
        href_b=observed_href_b,
        person=detail.get("person") or "team member",
        id=detail.get("field_id") or "field",
        suggested_label=detail.get("suggested_label") or "Field label",
        required_suffix=" (required)" if detail.get("required") else "",
        message=detail.get("error_message") or "Please enter a valid value.",
        n=detail.get("count") or finding.get("occurrence_count") or 2,
        submenu_id=detail.get("submenu_id") or "submenu",
        src=observed_src,
        lang=detail.get("lang") or "en",
    )

    if tpl:
        specific = _safe_format(str(tpl.get("specific") or ""), fmt)
        before = finding.get("before_code") or _safe_format(str(tpl.get("before") or ""), fmt)
        after = finding.get("after_code") or _safe_format(str(tpl.get("after") or ""), fmt)
        effort = str(tpl.get("effort") or "S")
        done_when = _safe_format(
            str(tpl.get("done_when") or rule_meta.get("done_when") or ""), fmt
        )
        general = str(tpl.get("general") or "")
        title = str(tpl.get("title") or "")
    else:
        # Fallback: never emit generic "Update '...' to satisfy requirements for ..."
        existing_fix = str(finding.get("remediation") or "").strip()
        if (
            "to satisfy requirements for" in existing_fix
            or existing_fix.startswith("Manual fix required: Update '")
        ):
            existing_fix = ""
        specific = (
            existing_fix
            or "No element-specific fix generated; follow the general criterion fix pattern above."
        )
        before = finding.get("before_code") or ""
        after = finding.get("after_code") or ""
        effort = "M" if int(finding.get("affected_pages") or 1) > 2 else "S"
        done_when = str(
            rule_meta.get("done_when")
            or f"Re-scan confirms {rule_id or 'criterion'} passes."
        )
        general = ""
        title = str(finding.get("title") or "Fix accessibility barrier")

    return {
        "template": template_key,
        "title": title,
        "general": general,
        "specific": specific,
        "before": before,
        "after": after,
        "effort": effort,
        "done_when": done_when,
        "component": component,
    }


def _assign_primary_and_related_criteria(
    finding: dict[str, Any],
    valid_criteria: set[str],
) -> tuple[str, list[str]]:
    """Return (primary_criterion, related_criteria) so no finding is ever unmapped."""
    raw_list: list[str] = []
    if isinstance(finding.get("sc"), list):
        raw_list.extend(str(x).strip() for x in finding["sc"] if str(x).strip())
    raw_str = str(finding.get("wcag_criterion") or "")
    for sc in re.findall(r"\d+\.\d+\.\d+", raw_str):
        if sc not in raw_list:
            raw_list.append(sc)
    raw_list = [sc for sc in raw_list if sc in valid_criteria]
    if not raw_list:
        return "", []
    rule_id = str(finding.get("rule_id") or "").lower()
    primary = str(finding.get("primary_criterion") or "")
    if primary not in valid_criteria:
        if rule_id in {"form-field-no-name", "form-field-instructions"} and "3.3.2" in raw_list:
            primary = "3.3.2"
        elif rule_id == "select-name" and "4.1.2" in raw_list:
            primary = "4.1.2"
        else:
            primary = raw_list[0]
    related = [sc for sc in raw_list if sc != primary]
    finding["primary_criterion"] = primary
    finding["related_criteria"] = related
    return primary, related


def build_criterion_results(
    *,
    findings: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    pages: list[dict[str, Any]],
    document_audits: list[dict[str, Any]],
    manual_review_queue: list[dict[str, Any]],
    reconciliation_rows: list[dict[str, Any]],
    coverage_matrix: list[dict[str, Any]] | None = None,
    exclude_suspected_test_content: bool = True,
) -> list[dict[str, Any]]:
    """Build all 55 CriterionResult objects in WCAG order by looping over wcag22_aa.yaml."""
    criteria = load_criteria_catalogue()
    valid_criteria = {str(entry["id"]) for entry in criteria}
    rules_cat = load_rules_catalogue()
    matrix_by_sc = {
        str(row.get("criterion") or ""): row
        for row in (coverage_matrix or [])
        if row.get("criterion")
    }

    inspected_pages = [
        p for p in pages
        if p.get("status") != "skipped_template_cluster"
        and p.get("audit_completeness") not in {"SKIPPED", "NOT_ATTEMPTED"}
        and p.get("audit_completeness") != "FAILED"
        and p.get("status") != "error"
    ]
    skipped_pages = [
        p for p in pages
        if p.get("status") == "skipped_template_cluster"
        or p.get("audit_completeness") == "SKIPPED"
    ]
    failed_pages = [
        p for p in pages
        if p.get("audit_completeness") == "FAILED" or p.get("status") == "error"
    ]
    docs_failed = sum(1 for d in document_audits if d.get("audit_outcome") == "NOT_TESTED")
    docs_checked = len(document_audits) - docs_failed

    checks_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in checks:
        sc = str(c.get("criterion") or "")
        if sc:
            checks_by_sc[sc].append(c)

    findings_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in findings:
        if exclude_suspected_test_content and "SUSPECTED_TEST_CONTENT" in (f.get("flags") or []):
            continue
        primary, _related = _assign_primary_and_related_criteria(f, valid_criteria)
        if primary:
            findings_by_sc[primary].append(f)

    review_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in manual_review_queue:
        sc = str(item.get("criterion") or "")
        if sc:
            review_by_sc[sc].append(item)

    reg_by_sc: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in reconciliation_rows:
        for sc in row.get("sc") or []:
            reg_by_sc[str(sc)].append(row)

    results: list[dict[str, Any]] = []
    for entry in criteria:
        sc = str(entry["id"])
        sc_checks = checks_by_sc.get(sc, [])
        sc_findings = findings_by_sc.get(sc, [])
        sc_reviews = review_by_sc.get(sc, [])
        sc_reg = reg_by_sc.get(sc, [])

        # Per-rule aggregation
        rule_stats: dict[str, dict[str, Any]] = {}
        for c in sc_checks:
            rid = str(c.get("rule_id") or "")
            if not rid:
                continue
            rs = rule_stats.setdefault(rid, {
                "rule_id": rid,
                "checks_desc": (rules_cat.get(rid) or {}).get("checks") or "",
                "checked": 0,
                "passed": 0,
                "failed": 0,
                "review": 0,
                "na": 0,
            })
            res = str(c.get("result") or "").upper()
            rs["checked"] += 1
            if res == "PASS":
                rs["passed"] += 1
            elif res == "FAIL":
                rs["failed"] += 1
            elif res == "NEEDS_REVIEW":
                rs["review"] += 1
            elif res == "NOT_APPLICABLE":
                rs["na"] += 1

        # Per-page outcome mini-table
        page_outcomes: list[dict[str, Any]] = []
        pages_flagged = 0
        for p in pages:
            p_url = p.get("url") or ""
            if p in skipped_pages:
                page_outcomes.append({"url": p_url, "outcome": "SKIPPED", "symbol": "–"})
                continue
            if p in failed_pages:
                page_outcomes.append({"url": p_url, "outcome": "FAILED_LOAD", "symbol": "!"})
                continue
            p_checks = [c for c in sc_checks if c.get("url") == p_url]
            p_results = {str(c.get("result") or "").upper() for c in p_checks}
            if "FAIL" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "FAIL", "symbol": "✗"})
                pages_flagged += 1
            elif "NEEDS_REVIEW" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "REVIEW", "symbol": "?"})
                pages_flagged += 1
            elif "PASS" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "PASS", "symbol": "✓"})
            elif "NOT_APPLICABLE" in p_results:
                page_outcomes.append({"url": p_url, "outcome": "NA", "symbol": "–"})

        outcomes = [str(c.get("result") or "") for c in sc_checks]
        # Also include findings' outcomes (e.g. if a finding exists without raw check row)
        for f in sc_findings:
            if f.get("outcome"):
                outcomes.append(str(f["outcome"]))
        # Reconcile with coverage_matrix (single source of truth across header, grid, and matrix)
        matrix_row = matrix_by_sc.get(sc)
        if matrix_row and not outcomes:
            m_outcome = str(matrix_row.get("audit_outcome") or "")
            if m_outcome in {"PASS", "FAIL", "NEEDS_REVIEW", "NOT_APPLICABLE"}:
                outcomes.append(m_outcome)

        coverage = {
            "pages_checked": len(inspected_pages),
            "pages_flagged": pages_flagged,
            "pages_skipped": len(skipped_pages),
            "pages_failed": len(failed_pages),
            "docs_checked": docs_checked,
            "docs_failed": docs_failed,
            "incomplete": bool(skipped_pages or failed_pages or docs_failed),
            "reasons": [],
        }
        verdict_info = criterion_verdict(outcomes, coverage)

        # Attach resolved fix objects to findings
        for f in sc_findings:
            if "fix" not in f:
                f["fix"] = resolve_finding_fix(f)

        elements_checked = sum(r["checked"] for r in rule_stats.values())
        elements_failed = sum(r["failed"] for r in rule_stats.values())
        elements_review = sum(r["review"] for r in rule_stats.values())

        results.append({
            "sc": sc,
            "anchor_id": f"sc-{sc.replace('.', '-')}",
            "title": entry["title"],
            "level": entry["level"],
            "principle": entry["principle"],
            "guideline": entry["guideline"],
            "requires": entry["requires"],
            "applies_to": entry.get("applies_to") or [],
            "not_applicable_when": entry.get("not_applicable_when") or "",
            "users_affected": entry.get("users_affected") or [],
            "impact": entry.get("impact") or "",
            "automation_limits": entry.get("automation_limits") or "",
            "manual_checks": entry.get("manual_checks") or [],
            "fix_pattern": entry.get("fix_pattern") or "",
            "understanding_url": entry.get("understanding_url") or "",
            "verdict": verdict_info["verdict"],
            "verdict_label": verdict_info["label"],
            "verdict_badge_class": verdict_info["badge_class"],
            "verdict_meaning": verdict_info["meaning"],
            "incomplete": verdict_info["incomplete"],
            "incomplete_summary": verdict_info["incomplete_summary"],
            "coverage": coverage,
            "rules": list(rule_stats.values()),
            "elements_checked": elements_checked,
            "elements_failed": elements_failed,
            "elements_review": elements_review,
            "page_outcomes": page_outcomes,
            "findings": sc_findings,
            "root_cause_ids": [
                f.get("root_cause_id") for f in sc_findings if f.get("root_cause_id")
            ],
            "review_items": sc_reviews[:5],
            "review_items_total": len(sc_reviews),
            "register_issues": sc_reg,
            "auditor_decision": None,
            "is_expanded_default": verdict_info["verdict"]
            in {"NOT_MET", "NEEDS_VERIFICATION", "NOT_TESTED"},
        })
    return results


def build_fix_plan(
    findings: list[dict[str, Any]],
    *,
    exclude_suspected_test_content: bool = True,
) -> list[dict[str, Any]]:
    """Build §B7 flat, ordered developer fix plan (priority -> pages affected -> effort)."""
    open_fail = [
        f
        for f in findings
        if f.get("outcome") == "FAIL"
        and (
            not exclude_suspected_test_content
            or "SUSPECTED_TEST_CONTENT" not in (f.get("flags") or [])
        )
    ]
    rows: list[dict[str, Any]] = []
    for f in open_fail:
        fix = f.get("fix") or resolve_finding_fix(f)
        pages_count = int(f.get("affected_pages") or len(f.get("affected_urls_list") or []) or 1)
        prio = str(f.get("priority") or "P4")
        effort = str(fix.get("effort") or "S")
        sc = str(f.get("wcag_criterion") or "")
        rows.append({
            "root_cause_id": f.get("root_cause_id") or "",
            "title": fix.get("title") or f.get("title") or "",
            "specific": fix.get("specific") or "",
            "criteria": sc,
            "sc_anchor": f"sc-{sc.replace('.', '-')}" if sc else "",
            "where": (
                fix.get("component")
                or shorten_selector_for_display(str(f.get("selector") or ""))
            ),
            "pages": pages_count,
            "priority": prio,
            "effort": effort,
            "done_when": fix.get("done_when") or "",
            "_sort_key": (
                _PRIORITY_ORDER.get(prio, 9),
                -pages_count,
                _EFFORT_ORDER.get(effort, 9),
                sc,
            ),
        })
    rows.sort(key=lambda r: r["_sort_key"])
    for idx, row in enumerate(rows, 1):
        row["rank"] = idx
        row.pop("_sort_key", None)
    return rows
