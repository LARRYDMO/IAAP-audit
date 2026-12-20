"""Stable finding fingerprints, component signatures, and root-cause clustering keys."""

from __future__ import annotations

import hashlib
import json
import re
from copy import deepcopy
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin

from .lifecycle import get_finding_lifecycle
from .occurrences import occurrence_identity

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
    {"color-contrast", "contextual-contrast"},
    {"target-size", "target-size-minimum"},
    {"valid-lang", "html-lang-valid"},
    {"select-name", "form-field-no-name", "label", "form-field-instructions"},
]

AUTHORITATIVE_RULES = {
    "button-name",
    "input-button-name",
    "link-name",
    "image-alt",
    "label",
    "select-name",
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
    # A WCAG criterion contains multiple independent failure/fix mechanisms.
    return any(clean_a in family and clean_b in family for family in SHARED_ROOT_CAUSE_FAMILIES)


def _details(finding: dict[str, Any]) -> dict[str, Any]:
    detail = (finding.get("detail") or finding.get("finding_detail")
              or finding.get("raw_detail") or {})
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = {}
    return detail if isinstance(detail, dict) else {}


def _mechanism(finding: dict[str, Any]) -> str:
    explicit = finding.get("root_cause_mechanism") or _details(finding).get("root_cause_mechanism")
    if explicit:
        return str(explicit)
    rule = str(finding.get("rule_id") or finding.get("cr_rule_id") or "").lower()
    if rule in {"button-name", "input-button-name", "link-name", "link-button-clarity"}:
        return "missing_control_name"
    if rule in {"image-alt", "alt-text-quality", "input-image-alt"}:
        text = str(finding.get("title") or "") + " " + str(finding.get("description") or "")
        if re.search(r"filename|redundant|poor|unhelpful", text, re.I):
            return "poor_image_alt"
        return "missing_image_alt"
    for family in SHARED_ROOT_CAUSE_FAMILIES:
        if rule in family:
            return sorted(family)[0]
    return rule


def _root_selector(finding: dict[str, Any]) -> str:
    return str(
        finding.get("root_cause_selector")
        or _details(finding).get("root_cause_selector")
        or finding.get("selector")
        or ""
    ).strip()


def _lifecycle_key(finding: dict[str, Any]) -> tuple[str, str, str]:
    state = get_finding_lifecycle(finding)
    return tuple(
        state[key] for key in ("finding_status", "remediation_status", "verification_status")
    )


def _evidence_union(*collections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result, seen = [], set()
    for collection in collections:
        for item in collection:
            key = (
                ("id", item["id"])
                if item.get("id") is not None
                else ("content", json.dumps(item, sort_keys=True, default=str))
            )
            if key not in seen:
                result.append(deepcopy(item))
                seen.add(key)
    return result


class _TargetTag(HTMLParser):
    """Read only the first element's own ID, never a descendant or data attribute."""

    target: tuple[str, str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Reject duplicate or empty ID attributes as identity evidence."""
        if self.target is None:
            ids = [value for name, value in attrs if name == "id"]
            self.target = tag, (ids[0] or "") if len(ids) == 1 else ""


def _target_id(finding: dict[str, Any]) -> tuple[str, str] | None:
    snippet = str(finding.get("dom_snippet") or finding.get("before_code") or "")
    if not re.match(r"\s*<[a-zA-Z]", snippet) or not re.search(r"\sid\s*=", snippet, re.I):
        return None
    parser = _TargetTag()
    try:
        parser.feed(snippet)
    except AssertionError:  # Malformed HTML declarations cannot prove a match.
        return None
    return parser.target if parser.target and parser.target[1].strip() else None


def _member_ids(*findings: dict[str, Any]) -> list[str]:
    """Keep each source identifier once, including members of earlier merges."""
    ids: dict[str, None] = {}
    for finding in findings:
        primary = finding.get("public_id") or finding.get("id")
        if primary:
            ids[str(primary)] = None
        for field in ("related_finding_ids", "source_finding_ids"):
            values = finding.get(field)
            if isinstance(values, (list, tuple)):
                ids.update(dict.fromkeys(str(value) for value in values if value))
    return list(ids)


_NAME_SELECTOR = re.compile(r"(?:[\w-]+|\*)?\[\s*name\s*=[^\]]+\]", re.I)


def _item_occurrences(finding: dict[str, Any]) -> list[dict[str, Any]]:
    existing = finding.get("occurrences")
    if isinstance(existing, list) and existing:
        return deepcopy(existing)
    urls = finding.get("affected_urls_list") or []
    if not urls and finding.get("affected_urls"):
        try:
            urls = json.loads(finding["affected_urls"])
        except (TypeError, ValueError):
            urls = [finding["affected_urls"]]
    if not isinstance(urls, list):
        urls = [urls]
    measured_url = finding.get("url") or finding.get("page_url") or ""
    root = _root_selector(finding)
    # Historical affected URLs may include uninspected template siblings. Keep
    # their coverage list, but only the measured location becomes an occurrence.
    return [
        {
            "page_url": measured_url,
            "selector": finding.get("selector") or "",
            "root_cause_selector": "" if _NAME_SELECTOR.fullmatch(root) else root,
            "public_id": finding.get("public_id") or str(finding.get("id") or ""),
            "finding_id": finding.get("id"),
            "page_id": finding.get("page_id"),
            "rule_id": finding.get("rule_id"),
            "criterion": finding.get("wcag_criterion"),
            "html": finding.get("dom_snippet") or finding.get("before_code") or "",
            "evidence": deepcopy(finding.get("evidence") or []),
            "recommendation": finding.get("recommendation"),
            **get_finding_lifecycle(finding),
            "legacy_affected_urls": urls,
        }
    ]


def _combine_occurrences(
    occurrences: list[dict[str, Any]],
    *,
    same_element: bool = False,
) -> list[dict[str, Any]]:
    locations: dict[tuple[str, str, str], dict[str, Any]] = {}
    for raw in occurrences:
        occurrence = deepcopy(raw)
        url = str(occurrence.get("page_url") or occurrence.get("url") or "")
        key = occurrence_identity(occurrence, same_element=same_element)
        if key not in locations:
            occurrence["page_url"] = url
            occurrence["observations"] = deepcopy(raw.get("observations") or [raw])
            occurrence["selectors"] = sorted(
                set(raw.get("selectors") or [str(raw.get("selector") or "")])
            )
            locations[key] = occurrence
        else:
            retained = locations[key]
            retained["observations"].extend(deepcopy(raw.get("observations") or [raw]))
            retained["evidence"] = _evidence_union(
                retained.get("evidence") or [], raw.get("evidence") or []
            )
            retained["selectors"] = sorted(
                set(
                    retained["selectors"]
                    + (raw.get("selectors") or [str(raw.get("selector") or "")])
                )
            )
    return list(locations.values())


def merge_same_element_duplicates(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge findings that point to the same element hierarchy and share root cause."""
    findings = deepcopy(findings)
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
            is_dup = False

            for prev in retained:
                prev_sel = str(prev.get("selector") or "").strip()
                prev_rule = str(prev.get("rule_id") or "").strip()

                if _mechanism(item) != _mechanism(prev) or _lifecycle_key(item) != _lifecycle_key(
                    prev
                ):
                    continue

                root_sel, prev_root_sel = _root_selector(item), _root_selector(prev)
                # nth/index normalization is for shared components across pages,
                # never proof that distinct nodes on one page are the same node.
                same_element = (
                    bool(root_sel and root_sel == prev_root_sel)
                    and not re.fullmatch(r"[\w-]+", root_sel)
                    and not _NAME_SELECTOR.fullmatch(root_sel)
                )
                if not same_element:
                    # A form name identifies a group, not an individual radio or checkbox.
                    target = _target_id(item)
                    same_element = target is not None and target == _target_id(prev)

                if not same_element:
                    continue

                if item_rule == prev_rule:
                    same_msg = normalize_message(item.get("description", "")) == normalize_message(
                        prev.get("description", "")
                    )
                    if not (same_msg or sel == prev_sel):
                        continue

                # Merge item into prev
                prev["related_finding_ids"] = _member_ids(prev, item)
                prev["occurrences"] = _combine_occurrences(
                    _item_occurrences(prev) + _item_occurrences(item),
                    same_element=True,
                )
                # These reports describe the same underlying element occurrence.
                prev["occurrence_count"] = len(prev["occurrences"])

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
                            'detail': deepcopy(prev.get('detail')),
                            'result': prev.get('result'),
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
                        'detail': deepcopy(item.get('detail')),
                        'result': item.get('result'),
                    }
                )
                prev["evidence"] = _evidence_union(
                    prev.get("evidence") or [], item.get("evidence") or []
                )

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
                    # Rule, target and measured observation must remain one packet.
                    # All other observations remain in related_checks/occurrences.
                    for field in ('detail', 'finding_detail', 'description', 'observed_condition',
                                  'expected_condition', 'reproduction_steps', 'check_result_id',
                                  'dom_snippet', 'before_code', 'after_code', 'recommendation'):
                        if field in item:
                            prev[field] = deepcopy(item[field])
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


def _extract_tag_name(finding: dict[str, Any], sel: str, snippet: str) -> str:
    """Extract the target element tag name so distinct element types never merge."""
    tag_m = re.search(r"<([a-zA-Z0-9_-]+)", snippet)
    if tag_m:
        return tag_m.group(1).lower()
    detail_tag = _details(finding).get("tag") or _details(finding).get("tag_name")
    if detail_tag:
        return str(detail_tag).strip().lower()
    last_seg = re.split(r"\s*>\s*", sel.strip())[-1] if sel else ""
    seg_tag = re.match(r"^([a-zA-Z][a-zA-Z0-9_-]*)", last_seg)
    return seg_tag.group(1).lower() if seg_tag else "elem"


def extract_element_root_cause_key(finding: dict[str, Any]) -> str:
    """Extract a canonical cross-page root cause key for grouping identical defects."""
    mechanism = _mechanism(finding)
    rule_id = str(finding.get("rule_id") or "").strip().lower()
    sel = _root_selector(finding)
    norm_sel = normalize_selector(sel)
    state_key = "::".join(_lifecycle_key(finding))
    explicit_selector = finding.get("root_cause_selector") or _details(finding).get(
        "root_cause_selector"
    )
    snippet = str(
        finding.get("dom_snippet") or finding.get("html") or finding.get("before_code") or ""
    )
    tag = _extract_tag_name(finding, sel, snippet)
    prefix = f"{mechanism}::{rule_id}::{tag}::{state_key}"
    if mechanism == 'color-contrast':
        from ..remediation.colors import parse_color

        detail = _details(finding)
        # A shared CSS ID does not prove identical colors, state or required threshold.
        # Unknown historical measurements stay unknown and cannot generate numeric fixes.
        variant = [parse_color(detail.get('fg_color')), parse_color(detail.get('bg_color')),
                   detail.get('background_kind'), detail.get('required_ratio'), detail.get('state')]
        prefix += '::measurement::' + json.dumps(variant, separators=(',', ':'))
    if explicit_selector:
        return f"{prefix}::component::{norm_sel}"

    # Keep full resource identity; identical basenames can be unrelated assets.
    src_m = re.search(r'src=["\']([^"\']+)["\']', snippet, re.IGNORECASE)
    if src_m:
        src_path = src_m.group(1).split("?")[0].split("#")[0].strip()
        page_url = str(finding.get("url") or finding.get("page_url") or "")
        resource = urljoin(page_url, src_path)
        return f"{prefix}::img::{resource}::{norm_sel}"

    # 2. Interactive controls with destination (links)
    href_m = re.search(r'href=["\']([^"\']+)["\']', snippet, re.IGNORECASE)
    if href_m and mechanism == "missing_control_name":
        href_path = href_m.group(1).split("?")[0].split("#")[0].strip()
        resource = urljoin(str(finding.get("url") or finding.get("page_url") or ""), href_path)
        return f"{prefix}::link::{resource}::{norm_sel}"

    # 3. Explicit ID if present in selector or snippet
    # Match IDs on the actual selected element, not an ancestor container.
    id_m = re.search(r"#([a-zA-Z0-9_-]+)", re.split(r"\s+|>", sel)[-1])
    if id_m:
        return f"{prefix}::id::{id_m.group(1)}"

    # 4. Fallback to tag + clean normalized selector
    return f"{prefix}::{tag}::{norm_sel}"


def group_findings_by_root_cause(
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Group duplicate findings across pages that share the exact same root cause defect.

    Collapses identical cross-page component failures into a single authoritative finding
    card with representative evidence, while preserving every affected URL, selector, and
    occurrence detail in occurrences and the companion JSON artifact.
    """
    groups: dict[str, list[dict[str, Any]]] = {}
    for f in findings:
        key = extract_element_root_cause_key(f)
        groups.setdefault(key, []).append(f)

    consolidated: list[dict[str, Any]] = []
    prio_order = {"P1": 1, "P2": 2, "P3": 3, "P4": 4}
    sev_order = {"CRITICAL": 1, "HIGH": 2, "MEDIUM": 3, "LOW": 4}

    for _key, group in groups.items():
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

        canonical = deepcopy(best)

        # Aggregate occurrence details
        occurrences: list[dict[str, Any]] = []
        affected_urls: set[str] = set()
        evidence_collections: list[list[dict[str, Any]]] = []
        related_checks: list[dict[str, Any]] = []

        for item in group:
            occurrences.extend(_item_occurrences(item))
            evidence_collections.extend((
                item.get("all_evidence") or [],
                item.get("evidence") or [],
            ))
            related_checks.extend(deepcopy(item.get("related_checks") or []))

        occurrences = _combine_occurrences(occurrences)
        for occurrence in occurrences:
            if occurrence.get("page_url"):
                affected_urls.add(str(occurrence["page_url"]))
            evidence_collections.append(occurrence.get("evidence") or [])
        # Retain first-seen order and independent copies without copying the
        # growing union again for every occurrence. Grouping inputs above
        # are read-only; _combine_occurrences works on its own deep copies.
        all_evidence = _evidence_union(*evidence_collections)

        canonical["occurrences"] = occurrences
        canonical["occurrence_count"] = len(occurrences)
        canonical["affected_urls_list"] = sorted(affected_urls)
        canonical["related_finding_ids"] = _member_ids(*group)
        canonical["all_evidence"] = all_evidence
        canonical["total_evidence_count"] = len(all_evidence)
        canonical["related_checks"] = related_checks
        canonical["is_root_cause_group"] = len(group) > 1 or len(occurrences) > 1
        canonical["root_cause_mechanism"] = _mechanism(best)
        canonical["affected_selectors"] = sorted(
            {
                selector
                for occurrence in occurrences
                for selector in occurrence.get("selectors", [])
                if selector
            }
        )
        canonical["page_count"] = len(
            {
                f"page:{occurrence['page_id']}"
                if occurrence.get("page_id") is not None
                else str(occurrence.get("page_url") or "")
                for occurrence in occurrences
            }
            - {""}
        )
        canonical["unique_display_url_count"] = len(affected_urls)
        canonical["reported_occurrence_count"] = sum(
            int(item.get("occurrence_count") or 1) for item in group
        )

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
                if not (
                    ev.get("evidence_type") == "check_detail"
                    and txt.lstrip().startswith("{")
                    and len(txt) > 80
                ):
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
