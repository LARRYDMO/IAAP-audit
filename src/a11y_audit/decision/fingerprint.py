"""Stable finding fingerprints, component signatures, and root-cause clustering keys."""

from __future__ import annotations

import hashlib
import re
from typing import Any

# Match compiler-generated hash classes like svelte-xxxx, css-xxxx, etc.
VOLATILE_CLASS_PATTERN = re.compile(
    r"\b(?:svelte-[a-z0-9]+|css-[a-z0-9]+|jsx-[a-z0-9]+|_[a-z0-9]{5,12}|[a-z0-9]{8,12})\b",
    re.IGNORECASE,
)

SEMANTIC_LANDMARKS = frozenset(
    {"header", "nav", "footer", "main", "aside", "section", "article", "form"}
)


def normalize_selector(selector: str) -> str:
    """Normalize volatile selector details while preserving element identity."""
    if not selector:
        return ""
    normalized = selector.strip().lower()
    normalized = re.sub(r"\s+", " ", normalized)
    # Strip volatile framework class hashes
    normalized = VOLATILE_CLASS_PATTERN.sub("", normalized)
    # Strip volatile audit-injected index attributes (e.g. data-a11y-image-index, data-a11y-findex)
    normalized = re.sub(r"\[data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]\]", "", normalized)
    normalized = re.sub(r"data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]", "", normalized)
    # Normalize volatile nth-child/nth-of-type indexes
    normalized = re.sub(r":nth-(?:child|of-type)\(\d+\)", ":nth-*", normalized)
    # Clean up empty class dots like 'a..'
    normalized = re.sub(r"\.+", ".", normalized).rstrip(".")
    return normalized


def strip_volatile_classes(classes_str: str) -> str:
    """Remove framework-specific hash classes (e.g. svelte-xxxx) and sort stable classes."""
    if not classes_str:
        return ""
    raw_tokens = re.split(r"\s+", classes_str.strip())
    stable = [
        tok.lower() for tok in raw_tokens if tok and not VOLATILE_CLASS_PATTERN.fullmatch(tok)
    ]
    return ".".join(sorted(set(stable)))


def clean_ancestor_landmarks(ancestors: list[str] | str) -> str:
    """Extract key landmarks (header/nav/footer/main) from an ancestor chain."""
    if isinstance(ancestors, str):
        ancestors_list = [a.strip() for a in ancestors.split(">") if a.strip()]
    else:
        ancestors_list = list(ancestors)

    landmarks: list[str] = []
    for a in ancestors_list:
        a_clean = a.lower().split(".", 1)[0].split("#", 1)[0].split("[", 1)[0].strip()
        if a_clean in SEMANTIC_LANDMARKS and (not landmarks or landmarks[-1] != a_clean):
            landmarks.append(a_clean)
    return "/".join(landmarks) if landmarks else "body"


def component_fingerprint(
    tag: str,
    classes: str = "",
    ancestors: list[str] | str = "",
) -> str:
    """Compute component fingerprint = tag + stable classes + ancestor landmarks."""
    clean_tag = tag.strip().lower() if tag else "element"
    stable_classes = strip_volatile_classes(classes)
    landmarks = clean_ancestor_landmarks(ancestors)
    return f"{clean_tag}::{stable_classes}::{landmarks}"


def normalize_message(msg: str) -> str:
    """Normalize violation messages by removing dynamic element ids, values, and numbers."""
    if not msg:
        return ""
    cleaned = msg.strip().lower()
    cleaned = re.sub(r"#[a-zA-Z0-9_-]+", "#id", cleaned)
    cleaned = re.sub(r"\b\d+\b", "N", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:150]


def cluster_key(
    wcag_criterion: str,
    comp_fingerprint: str,
    message: str = "",
) -> str:
    """Generate cluster key = (wcag_criterion, component_fingerprint, normalized_message)."""
    norm_crit = (wcag_criterion or "wcag").strip().lower()
    norm_fp = comp_fingerprint.strip().lower()
    norm_msg = normalize_message(message)
    key_str = f"{norm_crit}:::{norm_fp}:::{norm_msg}"
    return hashlib.sha256(key_str.encode("utf-8")).hexdigest()


def finding_fingerprint(
    rule_id: str,
    selector: str,
    template_or_component_id: str = "",
    state: str = "",
) -> str:
    """Hash the rule, normalized selector, template/component identity, and state."""
    clean_rule = rule_id.strip().lower()
    clean_sel = normalize_selector(selector)
    clean_tmpl = (template_or_component_id or "").strip().lower()
    clean_state = (state or "").strip().lower()

    parts = [clean_rule, clean_sel, clean_tmpl]
    if clean_state:
        parts.append(clean_state)

    value = "|".join(parts)
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_stable_finding_id(
    rule_id: str,
    selector: str,
    url: str,
    criterion: str | None = None,
) -> str:
    """Compute stable finding ID based on rule, selector, sanitized URL path, and criterion.

    Formula: "A11Y-" + first 10 hex chars of sha1(
        rule_id + normalized selector + sanitized URL path + criterion
    ).
    """
    from urllib.parse import urlparse

    from ..url_utils import sanitize_url

    sanitized = sanitize_url(url)
    sanitized_path = urlparse(sanitized).path or sanitized
    norm_sel = normalize_selector(selector)
    crit = str(criterion or "")
    key = f"{rule_id}{norm_sel}{sanitized_path}{crit}"
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:10]
    return f"A11Y-{digest}"


SHARED_ROOT_CAUSE_FAMILIES: list[set[str]] = [
    {"button-name", "input-button-name", "link-name", "link-button-clarity"},
    {"image-alt", "alt-text-quality", "input-image-alt"},
    {"label", "label-in-name", "form-field-multiple-labels", "label-title-only"},
    {"keyboard-reachable", "keyboard-trap"},
    {"color-contrast", "contextual-contrast"},
    {"target-size", "target-size-minimum"},
    {"heading-order", "heading-label-quality"},
    {"html-has-lang", "valid-lang", "html-lang-valid", "page-language"},
]

AUTHORITATIVE_RULES = {
    "button-name",
    "input-button-name",
    "link-name",
    "image-alt",
    "label",
    "color-contrast",
    "target-size",
}


def share_root_cause(
    rule_a: str, rule_b: str, criterion_a: str = "", criterion_b: str = ""
) -> bool:
    """Return True if two rules share the same root accessibility cause."""
    clean_a = (rule_a or "").strip().lower()
    clean_b = (rule_b or "").strip().lower()
    if clean_a == clean_b:
        return True
    if any(clean_a in family and clean_b in family for family in SHARED_ROOT_CAUSE_FAMILIES):
        return True
    return bool(
        criterion_a
        and criterion_b
        and criterion_a == criterion_b
        and any((clean_a in family or clean_b in family) for family in SHARED_ROOT_CAUSE_FAMILIES)
    )


def merge_same_element_duplicates(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge findings that point to the same element hierarchy and share root cause."""
    if len(findings) <= 1:
        return findings

    # Group by page_id / url
    grouped: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        p_key = str(f.get("page_id") or f.get("url") or "")
        grouped.setdefault(p_key, []).append(f)

    merged: list[dict[str, Any]] = []
    for _p_key, items in grouped.items():
        if len(items) == 1:
            merged.append(items[0])
            continue

        retained: list[dict[str, Any]] = []
        for item in items:
            sel = str(item.get("selector") or "").strip()
            item_rule = str(item.get("rule_id") or "").strip()
            item_dom = str(item.get("dom_snippet") or "").strip()
            is_dup = False

            for prev in retained:
                prev_sel = str(prev.get("selector") or "").strip()
                prev_rule = str(prev.get("rule_id") or "").strip()
                prev_dom = str(prev.get("dom_snippet") or "").strip()

                if not share_root_cause(
                    item_rule,
                    prev_rule,
                    str(item.get("wcag_criterion") or ""),
                    str(prev.get("wcag_criterion") or ""),
                ):
                    continue

                item_id = re.search(r"#([\w-]+)", sel) or re.search(
                    r"\bid=[\"']([^\"']+)[\"']", item_dom, re.IGNORECASE
                )
                prev_id = re.search(r"#([\w-]+)", prev_sel) or re.search(
                    r"\bid=[\"']([^\"']+)[\"']", prev_dom, re.IGNORECASE
                )
                norm_sel = normalize_selector(sel)
                norm_prev_sel = normalize_selector(prev_sel)
                normalized_item_dom = re.sub(
                    r"\sdata-a11y-findex=[\"'][^\"']*[\"']", "", item_dom, flags=re.I
                )
                normalized_prev_dom = re.sub(
                    r"\sdata-a11y-findex=[\"'][^\"']*[\"']", "", prev_dom, flags=re.I
                )
                normalized_item_dom = re.sub(r"\s+", " ", normalized_item_dom).strip().lower()
                normalized_prev_dom = re.sub(r"\s+", " ", normalized_prev_dom).strip().lower()
                same_element = (
                    (bool(sel and prev_sel) and sel == prev_sel)
                    or (bool(norm_sel and norm_prev_sel) and norm_sel == norm_prev_sel)
                    or (bool(item_id and prev_id) and item_id.group(1) == prev_id.group(1))
                    or (
                        bool(normalized_item_dom and normalized_prev_dom)
                        and normalized_item_dom == normalized_prev_dom
                    )
                )

                if not same_element:
                    continue

                if item_rule == prev_rule:
                    same_msg = normalize_message(item.get("description", "")) == normalize_message(
                        prev.get("description", "")
                    )
                    if not (same_msg or sel == prev_sel):
                        continue

                # Merge item into prev
                count_item = int(item.get("occurrence_count") or 1)
                count_prev = int(prev.get("occurrence_count") or 1)
                # These reports describe the same underlying element occurrence.
                prev["occurrence_count"] = max(count_prev, count_item)

                checks = prev.setdefault("related_checks", [])
                if not checks:
                    checks.append(
                        {
                            "rule_id": prev_rule,
                            "source": prev.get("source") or prev.get("rule_engine"),
                            "page_url": prev.get("url"),
                            "page_id": prev.get("page_id"),
                            "selector": prev_sel,
                            "criterion": prev.get("wcag_criterion"),
                            "evidence": prev.get("evidence", []),
                        }
                    )
                checks.append(
                    {
                        "rule_id": item_rule,
                        "source": item.get("source") or item.get("rule_engine"),
                        "page_url": item.get("url"),
                        "page_id": item.get("page_id"),
                        "selector": sel,
                        "criterion": item.get("wcag_criterion"),
                        "evidence": item.get("evidence", []),
                    }
                )
                all_evidence = list(prev.get("evidence", []))
                known_evidence_ids = {entry.get("id") for entry in all_evidence}
                all_evidence.extend(
                    entry
                    for entry in item.get("evidence", [])
                    if entry.get("id") not in known_evidence_ids
                )
                prev["evidence"] = all_evidence

                # Track merged rule IDs
                existing_rules = prev.get("merged_rules") or [prev_rule]
                if item_rule not in existing_rules:
                    existing_rules.append(item_rule)
                prev["merged_rules"] = existing_rules

                sources = {c.get("source") for c in checks if c.get("source")}
                has_axe = any("axe" in str(s).lower() for s in sources)
                has_custom = any(
                    "custom" in str(s).lower() or "heuristic" in str(s).lower() for s in sources
                )
                if has_axe and has_custom:
                    prev["rule_engine"] = "axe-core + custom"

                # Prefer authoritative rule as primary
                if item_rule in AUTHORITATIVE_RULES and prev_rule not in AUTHORITATIVE_RULES:
                    prev["rule_id"] = item_rule
                    prev["title"] = item.get("title") or prev.get("title")
                    if item.get("wcag_criterion"):
                        prev["wcag_criterion"] = item["wcag_criterion"]

                # Promote higher priority
                prio_item = str(item.get("priority") or "P4").upper()
                prio_prev = str(prev.get("priority") or "P4").upper()
                if prio_item < prio_prev:
                    prev["priority"] = item.get("priority")
                    prev["severity"] = item.get("severity")

                # Keep more specific selector
                if len(sel) > len(prev_sel):
                    prev["selector"] = sel

                is_dup = True
                break

            if not is_dup:
                retained.append(item)

        merged.extend(retained)

    return merged


def extract_element_root_cause_key(finding: dict[str, Any]) -> str:
    """Extract a canonical cross-page root cause key for grouping identical defects."""
    rule_id = str(finding.get("rule_id") or finding.get("cr_rule_id") or "").strip().lower()
    for family in SHARED_ROOT_CAUSE_FAMILIES:
        if rule_id in family:
            rule_id = sorted(family)[0]
            break

    sel = str(finding.get("selector") or "").strip()
    norm_sel = normalize_selector(sel)
    snippet = str(
        finding.get("dom_snippet") or finding.get("html") or finding.get("before_code") or ""
    )

    # 1. Image elements with src
    src_m = re.search(r'src=["\']([^"\']+)["\']', snippet, re.IGNORECASE)
    if src_m:
        src_path = src_m.group(1).split("?")[0].split("#")[0].strip()
        src_clean = src_path.rstrip("/").split("/")[-1] if "/" in src_path else src_path
        return f"{rule_id}::img::{src_clean.lower()}"

    # 2. Interactive controls with destination (links)
    href_m = re.search(r'href=["\']([^"\']+)["\']', snippet, re.IGNORECASE)
    if href_m and rule_id in {"link-name", "link-button-clarity"}:
        href_path = href_m.group(1).split("?")[0].split("#")[0].strip()
        href_clean = href_path.rstrip("/").split("/")[-1] if "/" in href_path else href_path
        return f"{rule_id}::link::{href_clean.lower()}"

    # 3. Explicit ID if present in selector or snippet
    id_m = re.search(r"#([a-zA-Z0-9_-]+)", sel) or re.search(
        r'\bid=["\']([^"\']+)["\']', snippet, re.IGNORECASE
    )
    if id_m:
        return f"{rule_id}::id::{id_m.group(1).lower()}"

    # 4. Fallback to tag + clean normalized selector
    tag_m = re.search(r"<([a-zA-Z0-9_-]+)", snippet)
    tag = tag_m.group(1).lower() if tag_m else "elem"
    return f"{rule_id}::{tag}::{norm_sel}"


def group_findings_by_root_cause(
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group duplicate findings across pages that share the exact same root cause defect.

    Collapses identical cross-page component failures into a single authoritative finding
    card with representative evidence, while preserving every affected URL, selector, and
    occurrence detail in occurrences and the companion JSON artifact.
    """
    if len(findings) <= 1:
        return findings

    groups: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        key = extract_element_root_cause_key(f)
        groups.setdefault(key, []).append(f)

    consolidated: list[dict[str, Any]] = []
    prio_order = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
    sev_order = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}

    for _key, group in groups.items():
        if len(group) == 1:
            item = group[0]
            if not item.get("occurrences"):
                item["occurrences"] = [
                    {
                        "page_url": item.get("url") or item.get("page_url") or "",
                        "selector": item.get("selector") or "",
                        "public_id": item.get("public_id") or str(item.get("id") or ""),
                        "evidence_id": item.get("id"),
                    }
                ]
            item["occurrence_count"] = int(
                item.get("occurrence_count") or len(item["occurrences"]) or 1
            )
            consolidated.append(item)
            continue

        # Choose the best representative finding (one with screenshots or longest snippet)
        best = group[0]
        best_score = -1
        for item in group:
            score = 0
            ev_list = item.get("evidence") or []
            if any(
                e.get("data_uri") or "screenshot" in str(e.get("evidence_type", "")).lower()
                for e in ev_list
            ):
                score += 10
            if item.get("before_code") or item.get("dom_snippet"):
                score += len(str(item.get("before_code") or item.get("dom_snippet") or ""))
            if score > best_score:
                best_score = score
                best = item

        canonical = dict(best)

        # Aggregate occurrence details
        occurrences: list[dict[str, Any]] = []
        affected_urls: set[str] = set()
        related_ids: list[str] = []
        total_ev_count = 0

        for item in group:
            url = str(item.get("url") or item.get("page_url") or "")
            if url:
                affected_urls.add(url)
            pid = str(item.get("public_id") or item.get("id") or "")
            if pid and pid not in related_ids:
                related_ids.append(pid)
            item_ev_len = len(item.get("evidence") or [])
            total_ev_count += int(item.get("total_evidence_count") or item_ev_len)

            # If item already had occurrences, unpack them
            existing_occs = item.get("occurrences")
            if existing_occs and isinstance(existing_occs, list):
                occurrences.extend(existing_occs)
            else:
                occurrences.append(
                    {
                        "page_url": url,
                        "selector": item.get("selector") or "",
                        "public_id": pid,
                        "evidence_id": item.get("id"),
                    }
                )

        canonical["occurrences"] = occurrences
        canonical["occurrence_count"] = len(occurrences)
        canonical["affected_urls_list"] = sorted(affected_urls)
        canonical["related_finding_ids"] = related_ids
        canonical_ev_len = len(canonical.get("evidence") or [])
        canonical["total_evidence_count"] = max(total_ev_count, canonical_ev_len)
        canonical["is_root_cause_group"] = True

        # Keep representative evidence (max 1 screenshot crop, max 2 text items)
        ev_items = list(canonical.get("evidence") or [])
        clean_ev: list[dict[str, Any]] = []
        has_img = False
        for ev in ev_items:
            is_img = bool(
                ev.get("data_uri")
                or "screenshot" in str(ev.get("evidence_type", "")).lower()
                or str(ev.get("content", "")).startswith("data:image")
            )
            if is_img and not has_img:
                clean_ev.append(ev)
                has_img = True
            elif not is_img and len(clean_ev) < 3:
                # Omit raw JSON blobs from check_detail
                txt = str(ev.get("content") or "")
                if not (txt.startswith("{") and len(txt) > 80):
                    clean_ev.append(ev)
        canonical["evidence"] = clean_ev

        # Promote priority & severity if any item in the group is higher
        for item in group:
            i_prio = str(item.get("priority") or "P4").upper()
            c_prio = str(canonical.get("priority") or "P4").upper()
            if prio_order.get(i_prio, 4) < prio_order.get(c_prio, 4):
                canonical["priority"] = item.get("priority")
            i_sev = str(item.get("severity") or "LOW").upper()
            c_sev = str(canonical.get("severity") or "LOW").upper()
            if sev_order.get(i_sev, 4) < sev_order.get(c_sev, 4):
                canonical["severity"] = item.get("severity")

        consolidated.append(canonical)

    return consolidated
