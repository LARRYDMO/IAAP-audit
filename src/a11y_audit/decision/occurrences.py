"""Persist exact observed locations before representative finding deduplication."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from ..url_utils import sanitize_html_snippet, sanitize_url
from .lifecycle import _savepoint, get_finding_lifecycle

_LOCATION_COLLECTIONS = ("focus_occurrences", "occurrences", "locations")
_SHARED_DETAIL_FIELDS = frozenset({
    "title", "expected_condition", "criterion", "wcag_criterion", "rule_id",
    "sampling_limit", "screenshot_comparison_limit", "aaa_focus_appearance",
    "tested_page_count", "tested_element_count", "occurrence_count", "validation_scope",
})
_NODE_FIELDS = frozenset({
    "html", "dom_snippet", "element_html", "before_code", "after_code", "source_change",
    "observed_condition", "observation", "description", "recommendation", "remediation",
    "remediation_verification", "computed_styles", "computed_style", "computed_outline",
    "style", "styles", "focus_bounds", "bounding_box", "bounds", "target_measurements",
    "measurements", "width", "height", "font_size", "font_weight", "fontSize", "fontWeight",
    "is_large_text", "text_classification", "fg_color", "bg_color", "contrast_ratio",
    "required_ratio", "hit_test", "visible", "fix_eligible", "selector_match_count",
    "locator_match_count", "remediation_selector", "measurement_limitation", "background_kind",
    "pixel_focus_comparison", "focus_style_comparisons", "focus_comparisons", "frame_focus_scope",
    "focus_state_screenshot_b64", "unfocused_state_screenshot_b64", "screenshot_crop_b64",
    "focused_screenshot_b64", "unfocused_screenshot_b64", "screenshot_bounds", "screenshot_capture",
    "reproduction_steps", "nodes", "target_path", "root_cause_selector", "root_cause_mechanism",
})
_DIRECT_NODE_FACTS = frozenset({
    "html", "dom_snippet", "element_html", "observed_condition", "computed_styles",
    "computed_style", "computed_outline", "focus_bounds", "bounding_box", "target_measurements",
    "measurements", "focus_style_comparisons", "pixel_focus_comparison",
})
_UNAVAILABLE_OBSERVATION = (
    "Location-specific observation unavailable: the aggregate record's representative "
    "node facts are not bound to this target."
)


def _fact_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return deepcopy(dict(value)) if isinstance(value, Mapping) else {}


def _recorded_selectors(value: Mapping[str, Any]) -> set[str]:
    return {str(value[key]).strip() for key in ("selector", "stable_locator", "locator")
            if isinstance(value.get(key), str) and value[key].strip()}


def _image_selectors(value: Mapping[str, Any]) -> set[str]:
    selectors = _recorded_selectors(value)
    for key in ("metadata", "capture_metadata", "state", "state_json", "content", "evidence"):
        nested = _fact_mapping(value.get(key))
        selectors.update(_recorded_selectors(nested))
        selectors.update(
            str(nested[name]).strip() for name in ("target_selector", "resolved_selector")
            if isinstance(nested.get(name), str) and nested[name].strip())
    return selectors


def _scope_occurrence_images(
    result: dict[str, Any], target: str, parents: set[str], contradicts: bool,
    source: dict[str, Any], limitations: list[str],
) -> None:
    excluded = source.setdefault("excluded_images", {})
    dropped_ids = set()
    for key in ("evidence", "screenshots", "images", "context_images"):
        if not isinstance(result.get(key), list):
            continue
        kept, dropped = [], []
        for record in result[key]:
            if not isinstance(record, Mapping):
                dropped.append(record)
                continue
            image = (key != "evidence" or "screenshot" in str(record.get("evidence_type") or "")
                     or str(record.get("mime_type") or "").startswith("image/"))
            selectors = _image_selectors(record)
            bound = selectors == {target} or (
                not selectors and not contradicts and parents == {target})
            if image and not bound:
                dropped.append(record)
                if record.get("id") is not None:
                    dropped_ids.add(record["id"])
            else:
                kept.append(record)
        result[key] = kept
        if dropped:
            previous = excluded.setdefault(key, [])
            previous.extend(record for record in dropped if record not in previous)
    if excluded:
        limitation = "Aggregate screenshots without this target's selector were withheld."
        if limitation not in limitations:
            limitations.append(limitation)
        if isinstance(result.get("evidence_ids"), list):
            result["evidence_ids"] = [value for value in result["evidence_ids"]
                                      if value not in dropped_ids]
    else:
        source.pop("excluded_images", None)


def scope_occurrence_facts(occurrence: Mapping[str, Any]) -> dict[str, Any]:
    """Copy only facts explicitly bound to an expanded occurrence's actual target.

    Legacy aggregate records can repeat their representative HTML, measurements
    and screenshots across siblings. Preserve that source as nested provenance,
    while withholding unsupported node-specific claims. Ordinary unqualified
    legacy findings are returned without inventing an availability verdict.
    """
    result = deepcopy(dict(occurrence))
    detail = _fact_mapping(result.get("detail") or result.get("finding_detail")
                           or result.get("check_detail"))
    target = str(result.get("selector") or result.get("stable_locator") or "").strip()
    if detail.get("node_facts_scoped") is True:
        source = deepcopy(detail.get("aggregate_fact_provenance") or {})
        limitations = deepcopy(detail.get("location_fact_limitations") or [])
        parents = set(source.get("source_selectors") or [])
        result.update(detail=detail, aggregate_fact_provenance=source, node_facts_scoped=True,
                      node_facts_available=detail.get("node_facts_available", False),
                      location_fact_limitations=limitations)
        if result["node_facts_available"] is False:
            for key in _NODE_FIELDS:
                result.pop(key, None)
            result["html"] = ""
            result["observed_condition"] = str(detail.get("observed_condition")
                                                or _UNAVAILABLE_OBSERVATION)
        _scope_occurrence_images(result, target, parents, parents != {target}, source, limitations)
        detail.update(aggregate_fact_provenance=source, location_fact_limitations=limitations)
        return result
    if not target:
        return result
    entries = [entry for container in (detail, result) for key in _LOCATION_COLLECTIONS
               for entry in (container[key] if isinstance(container.get(key), list) else [])
               if isinstance(entry, Mapping)]
    parents = {str(detail[key]).strip() for key in ("selector", "stable_locator")
               if isinstance(detail.get(key), str) and detail[key].strip()}
    if result.get("fact_source_selector"):
        parents.add(str(result["fact_source_selector"]).strip())
    target_url = str(result.get("page_url") or result.get("url") or "")
    parent_url = str(result.get("fact_source_page_url") or detail.get("page_url") or "")
    contradicts = bool(parents and parents != {target}) or bool(
        target_url and parent_url and target_url != parent_url)
    aggregate = len({str(entry.get("selector") or entry.get("stable_locator")
                         or entry.get("locator") or "") for entry in entries}) > 1
    if not contradicts and not aggregate:
        return result
    matches = [entry for entry in entries if target in _recorded_selectors(entry)
               and (not target_url or not (entry.get("page_url") or entry.get("url"))
                    or str(entry.get("page_url") or entry.get("url")) == target_url)]
    local: dict[str, Any] = {}
    # Multiple matching observations may describe different states. Do not
    # collapse them into one invented combination of measurements.
    if len(matches) == 1:
        entry = matches[0]
        nested = _fact_mapping(entry.get("detail") or entry.get("finding_detail")
                               or entry.get("check_detail"))
        if not _recorded_selectors(nested) or target in _recorded_selectors(nested):
            local.update({key: value for key, value in nested.items()
                          if key not in _LOCATION_COLLECTIONS})
        local.update({key: deepcopy(value) for key, value in entry.items()
                      if key not in {*_LOCATION_COLLECTIONS, "detail", "finding_detail",
                                     "check_detail"}})
    # A known matching representative can retain its own measured facts even
    # when a legacy list contains only sibling selectors and traversal flags.
    if not contradicts and parents == {target}:
        local = {**{key: deepcopy(value) for key, value in detail.items()
                    if key in _NODE_FIELDS}, **local}
        for key in ("html", "dom_snippet", "element_html"):
            if not local.get(key) and result.get(key):
                local[key] = deepcopy(result[key])
    available = any(key in local and local[key] is not None and local[key] not in ("", {}, [])
                    for key in _DIRECT_NODE_FACTS)
    limitations = [] if available else [_UNAVAILABLE_OBSERVATION]
    source = {
        "source_detail": detail,
        "source_node_fields": {key: deepcopy(value) for key, value in result.items()
                               if key in _NODE_FIELDS},
        "source_selectors": sorted(parents), "source_page_url": parent_url,
    }
    scoped = {key: deepcopy(value) for key, value in detail.items() if key in _SHARED_DETAIL_FIELDS}
    scoped.update(local)
    scoped["selector"] = target
    if not available:
        scoped["observed_condition"] = _UNAVAILABLE_OBSERVATION
        scoped["description"] = _UNAVAILABLE_OBSERVATION
    scoped.update(node_facts_scoped=True, node_facts_available=available,
                  location_fact_limitations=limitations, aggregate_fact_provenance=source)
    for key in _NODE_FIELDS:
        result.pop(key, None)
    for key in ("finding_detail", "check_detail"):
        result.pop(key, None)
    result.update(detail=scoped, html=str(local.get("html") or local.get("dom_snippet") or ""),
                  observed_condition=str(scoped.get("observed_condition") or ""),
                  node_facts_scoped=True, node_facts_available=available,
                  location_fact_limitations=limitations, aggregate_fact_provenance=source)
    _scope_occurrence_images(result, target, parents, contradicts, source, limitations)
    return result


def record_finding_occurrences(
    conn: sqlite3.Connection,
    finding_id: int,
    *,
    check_result_id: int | None = None,
    scan_check_result_id: int | None = None,
    page_id: int | None = None,
    page_url: str = "",
    selector: str = "",
    html: str = "",
    detail: dict[str, Any] | None = None,
    affected_urls: list[str] | None = None,
    evidence_ids: list[int] | None = None,
) -> list[str]:
    """Record measured occurrences, never extrapolating from template coverage.

    Precise focus/occurrence lists and cross-page affected URLs are expanded;
    otherwise the measured page/selector is retained, together with all detail.
    Repeated writes for one execution/location update evidence rather than count
    another occurrence. The caller controls the transaction.
    """
    if check_result_id is not None:
        page = conn.execute(
            "SELECT p.id, p.url FROM pages p JOIN check_results cr ON cr.page_id = p.id "
            "WHERE cr.id = ?",
            (check_result_id,),
        ).fetchone()
        if page:
            page_id, page_url = page["id"], page_url or page["url"]
    detail = detail or {}
    locations = detail.get("focus_occurrences") or detail.get("occurrences")
    if not isinstance(locations, list) or not any(isinstance(item, dict) for item in locations):
        locations = (
            [{"page_url": url, "selector": selector} for url in affected_urls]
            if affected_urls
            else [{"page_url": page_url, "selector": selector}]
        )
    ids = []
    for location in locations:
        if not isinstance(location, dict):
            continue
        raw_url = str(location.get("page_url") or location.get("url") or page_url)
        url = sanitize_url(raw_url)
        location_page_id = location.get("page_id") or page_id
        if scan_check_result_id is not None or (page_url and raw_url != page_url):
            matching_pages = conn.execute(
                "SELECT p.id FROM pages p WHERE p.url = ? AND p.scan_id = COALESCE("
                "(SELECT scan_id FROM scan_check_results WHERE id = ?), "
                "(SELECT p2.scan_id FROM pages p2 JOIN check_results cr ON cr.page_id = p2.id "
                "WHERE cr.id = ?))",
                (raw_url, scan_check_result_id, check_result_id),
            ).fetchall()
            location_page_id = matching_pages[0]["id"] if len(matching_pages) == 1 else None
        exact_selector = str(location.get("selector") or location.get("locator") or selector)
        scoped = scope_occurrence_facts({
            "selector": exact_selector, "page_url": raw_url, "html": html, "detail": detail,
            "fact_source_selector": selector, "fact_source_page_url": page_url,
        })
        key = json.dumps(
            [
                finding_id,
                check_result_id,
                scan_check_result_id,
                location_page_id if location_page_id is not None else raw_url,
                exact_selector,
            ]
        )
        occurrence_id = "OCC-" + hashlib.sha256(key.encode()).hexdigest()[:20]
        old = conn.execute(
            "SELECT evidence_ids FROM finding_occurrences WHERE id = ?", (occurrence_id,)
        ).fetchone()
        combined = sorted(
            set(json.loads(old["evidence_ids"]) if old else []) | set(evidence_ids or [])
        )
        conn.execute(
            "INSERT INTO finding_occurrences (id, finding_id, check_result_id, "
            "scan_check_result_id, page_id, page_url, selector, html, detail, evidence_ids) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET html = "
            "CASE WHEN ? OR excluded.html != '' THEN excluded.html ELSE html END, "
            "detail = CASE WHEN excluded.detail != '{}' THEN excluded.detail ELSE detail END, "
            "evidence_ids = excluded.evidence_ids",
            (
                occurrence_id,
                finding_id,
                check_result_id,
                scan_check_result_id,
                location_page_id,
                url,
                exact_selector,
                sanitize_html_snippet(scoped.get("html") or ""),
                json.dumps(scoped.get("detail") or {}),
                json.dumps(combined),
                scoped.get("node_facts_available") is False,
            ),
        )
        ids.append(occurrence_id)
    return ids


def attach_occurrence_evidence(
    conn: sqlite3.Connection,
    finding_id: int,
    evidence_ids: list[int],
    *,
    check_result_id: int | None = None,
    scan_check_result_id: int | None = None,
    page_url: str | None = None,
) -> None:
    """Attach evidence to its exact execution's occurrences without losing earlier proof."""
    rows = conn.execute(
        "SELECT id, evidence_ids FROM finding_occurrences WHERE finding_id = ? "
        "AND (check_result_id = ? OR scan_check_result_id = ?)",
        (finding_id, check_result_id, scan_check_result_id),
    ).fetchall()
    for row in rows:
        if page_url is not None:
            location = conn.execute(
                "SELECT page_url FROM finding_occurrences WHERE id = ?", (row["id"],)
            ).fetchone()
            if location["page_url"] != sanitize_url(page_url):
                continue
        combined = sorted(set(json.loads(row["evidence_ids"])) | set(evidence_ids))
        conn.execute(
            "UPDATE finding_occurrences SET evidence_ids = ? WHERE id = ?",
            (json.dumps(combined), row["id"]),
        )


def observed_occurrence_summary(conn: sqlite3.Connection, finding_id: int) -> tuple[int, list[str]]:
    """Count observed occurrences without asserting that ambiguous selectors are one node."""
    rows = conn.execute(
        "SELECT * FROM finding_occurrences WHERE finding_id = ?",
        (finding_id,),
    ).fetchall()
    return len({occurrence_identity(dict(row)) for row in rows}), sorted(
        {row["page_url"] for row in rows if row["page_url"]}
    )


def occurrence_identity(
    occurrence: dict[str, Any],
    *,
    same_element: bool = False,
) -> tuple[str, str, str]:
    """Identify a measured node, retaining separate observations when identity is uncertain.

    A class selector can match multiple nodes. Separate executions of such a
    locator cannot prove one occurrence. Captured IDs, indexes, root context or
    explicitly merged same-element checks can establish that proof. Scan checks
    describe page-level occurrences and may overlap across executions.
    """
    detail = occurrence.get("detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = {}
    if not isinstance(detail, dict):
        detail = {}
    explicit_selector = occurrence.get("root_cause_selector") or detail.get("root_cause_selector")
    selector = str(explicit_selector or occurrence.get("selector") or "")
    page = (
        f"page:{occurrence['page_id']}"
        if occurrence.get("page_id") is not None
        else str(occurrence.get("page_url") or occurrence.get("url") or "")
    )
    document = occurrence.get("document_resource_key") or detail.get("document_resource_key")
    if document:
        return page, selector, f"document:{document}"
    last_part = re.split(r"\s+|>", selector)[-1]
    proven_node = bool(
        same_element
        or explicit_selector
        or occurrence.get("scan_check_result_id") is not None
        or selector in {":root", "html", "body"}
        or re.search(r"#[\w-]+", last_part)
        or re.search(r":nth-(?:child|of-type)\(\d+\)", selector)
        or re.search(r"\[data-a11y-[\w-]+=[\"'][^\"']+[\"']\]", selector)
        or detail.get("selector_match_count") == 1
        or detail.get("locator_match_count") == 1
    )
    if proven_node and page and selector:
        return page, selector, "node"
    observation = (
        occurrence.get("check_result_id") or occurrence.get("id") or occurrence.get("finding_id")
    )
    return page, selector, str(observation or json.dumps(occurrence, sort_keys=True, default=str))


def load_finding_occurrences(conn: sqlite3.Connection, finding_id: int) -> list[dict[str, Any]]:
    """Report hook: full URL/selector/HTML/evidence and lifecycle for every observation.

    Older findings lacking occurrence rows remain untouched and return an empty
    list, allowing conservative legacy fallback in fingerprint grouping.
    """
    finding = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    if finding is None:
        return []
    lifecycle = get_finding_lifecycle(finding)
    result = []
    for row in conn.execute(
        "SELECT * FROM finding_occurrences WHERE finding_id = ? ORDER BY created_at, id",
        (finding_id,),
    ):
        item = dict(row)
        item["evidence_ids"] = json.loads(item["evidence_ids"])
        item["detail"] = json.loads(item["detail"])
        if item.get('page_id'):
            actual_page = conn.execute('SELECT url FROM pages WHERE id=?',
                                       (item['page_id'],)).fetchone()
            if actual_page:
                from ..crawler.execution import url_identity

                item['page_url_key'] = url_identity(actual_page[0])
        if item['detail'].get('selector_supported') is False:
            item['frame_context'] = {'unsupported_target_path': item['detail'].get('target_path')}
        elif finding['rule_engine'] in {'custom-heuristic', 'axe-core'}:
            item['frame_context'] = 'top'
        item.update(lifecycle)
        item.update(
            public_id=finding["public_id"] or str(finding_id),
            rule_id=finding["rule_id"],
            criterion=finding["wcag_criterion"],
            recommendation=finding["recommendation"],
            root_cause_mechanism=item["detail"].get("root_cause_mechanism"),
            root_cause_selector=item["detail"].get("root_cause_selector"),
        )
        evidence = []
        for evidence_id in item["evidence_ids"]:
            evidence_row = conn.execute(
                "SELECT * FROM evidence WHERE id = ? AND finding_id = ?", (evidence_id, finding_id)
            ).fetchone()
            if evidence_row:
                evidence.append(dict(evidence_row))
        item["evidence"] = evidence
        item["screenshots"] = [
            entry for entry in evidence if "screenshot" in entry["evidence_type"]
        ]
        result.append(item)
    # Recover exact locations recorded by older callers after their aggregate
    # finding was created. This read path never rewrites historical data.
    precise_focus_locations: set[tuple[str, str]] = set()
    for row in conn.execute(
        "SELECT e.*, p.url AS evidence_page_url FROM evidence e "
        "LEFT JOIN pages p ON p.id = e.page_id "
        "WHERE e.finding_id = ? AND e.evidence_type = 'check_detail' ORDER BY e.id",
        (finding_id,),
    ):
        try:
            detail = json.loads(row["content"] or "{}")
        except (TypeError, ValueError):
            continue
        if not isinstance(detail, dict):
            continue
        focus_locations = detail.get("focus_occurrences")
        locations = (
            focus_locations
            or detail.get("occurrences")
            or ([{"selector": detail["selector"]}] if detail.get("selector") else [])
        )
        if not isinstance(locations, list):
            continue
        for location in locations:
            if not isinstance(location, dict):
                continue
            url = sanitize_url(
                str(
                    location.get("page_url")
                    or location.get("url")
                    or row["evidence_page_url"]
                    or detail.get("page_url")
                    or ""
                )
            )
            selector = str(location.get("selector") or location.get("locator") or "")
            if not url or not selector:
                continue
            if focus_locations:
                precise_focus_locations.add((url, selector))
            item = next(
                (
                    entry
                    for entry in result
                    if entry["page_url"] == url and entry["selector"] == selector
                ),
                None,
            )
            if item is None:
                digest = hashlib.sha256((url + selector).encode()).hexdigest()[:8]
                item = {
                    "id": f"OCC-EVIDENCE-{row['id']}-{digest}",
                    "finding_id": finding_id,
                    "page_id": row["page_id"],
                    "page_url": url,
                    "selector": selector,
                    "html": detail.get("html") or "",
                    "detail": detail,
                    "evidence_ids": [],
                    "evidence": [],
                    "screenshots": [],
                    "public_id": finding["public_id"] or str(finding_id),
                    "rule_id": finding["rule_id"],
                    "criterion": finding["wcag_criterion"],
                    "recommendation": finding["recommendation"],
                    "root_cause_mechanism": detail.get("root_cause_mechanism"),
                    "root_cause_selector": detail.get("root_cause_selector"),
                    **lifecycle,
                }
                result.append(item)
            if row["id"] not in item["evidence_ids"]:
                item["evidence_ids"].append(row["id"])
                evidence_item = dict(row)
                evidence_item.pop("evidence_page_url", None)
                item["evidence"].append(evidence_item)
    if finding["rule_id"] == "focus-visible" and precise_focus_locations:
        result = [
            entry
            for entry in result
            if (entry["page_url"], entry["selector"]) in precise_focus_locations
        ]
    return result


def load_finding_occurrence_data(conn: sqlite3.Connection, finding_id: int) -> dict[str, Any]:
    """One-call report integration: ``item.update(load_finding_occurrence_data(...))``.

    All evidence is retained separately from the report's compact representative
    evidence. Unattributed historical/capture evidence stays available without
    pretending that its originating selector is known.
    """
    occurrences = load_finding_occurrences(conn, finding_id)
    evidence = [
        dict(row)
        for row in conn.execute(
            "SELECT * FROM evidence WHERE finding_id = ? ORDER BY id",
            (finding_id,),
        )
    ]
    result: dict[str, Any] = {"all_evidence": evidence}
    if occurrences:
        result["occurrences"] = occurrences
        mechanisms = {
            item["root_cause_mechanism"] for item in occurrences if item["root_cause_mechanism"]
        }
        selectors = {
            item["root_cause_selector"] for item in occurrences if item["root_cause_selector"]
        }
        if len(mechanisms) == 1:
            result["root_cause_mechanism"] = mechanisms.pop()
        if len(selectors) == 1:
            result["root_cause_selector"] = selectors.pop()
    attributed = {entry["id"] for occurrence in occurrences for entry in occurrence["evidence"]}
    result["unattributed_evidence_ids"] = [
        entry["id"] for entry in evidence if entry["id"] not in attributed
    ]
    return result


def transfer_finding_occurrences(
    conn: sqlite3.Connection,
    source_finding_ids: list[int],
    canonical_finding_id: int,
    *,
    actor: str = "pdf_consolidation",
    reason: str = "Consolidated current-scan observations",
) -> dict[str, Any]:
    """Preserve current-scan provenance before removing intermediate representatives.

    This helper never deletes findings or commits the caller's transaction. It
    refuses completed/prior scans and incompatible canonical lifecycle states.
    Occurrences, evidence and all history are reparented; an append-only event
    retains original rows and history IDs, and an explicit redirect preserves the
    meaning of old IDs. Callers may delete the intermediate rows afterwards.
    """
    ids = sorted(set(source_finding_ids) - {canonical_finding_id})
    target = conn.execute("SELECT * FROM findings WHERE id = ?", (canonical_finding_id,)).fetchone()
    if target is None:
        raise ValueError("Unknown canonical finding")

    def scope(finding_id: int) -> int | None:
        row = conn.execute(
            "SELECT COALESCE(p.scan_id, scr.scan_id) AS scan_id FROM findings f "
            "LEFT JOIN check_results cr ON cr.id = f.check_result_id "
            "LEFT JOIN pages p ON p.id = cr.page_id "
            "LEFT JOIN scan_check_results scr ON scr.id = f.scan_check_result_id WHERE f.id = ?",
            (finding_id,),
        ).fetchone()
        return row["scan_id"] if row else None

    target_scan = scope(canonical_finding_id)
    scan = conn.execute("SELECT status FROM scans WHERE id = ?", (target_scan,)).fetchone()
    latest_scan = conn.execute("SELECT MAX(id) FROM scans").fetchone()[0]
    if (
        not scan
        or target_scan != latest_scan
        or str(scan["status"]).lower()
        not in {
            "pending",
            "running",
            "in_progress",
        }
    ):
        raise ValueError("Only unfinished current-scan representatives may be consolidated")
    state = get_finding_lifecycle(target)
    state_key = tuple(
        state[key] for key in ("finding_status", "remediation_status", "verification_status")
    )
    sources = []
    for finding_id in ids:
        source = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
        if source is None or scope(finding_id) != target_scan:
            raise ValueError("Consolidation must preserve separate scans")
        lifecycle = get_finding_lifecycle(source)
        if (
            tuple(
                lifecycle[key]
                for key in ("finding_status", "remediation_status", "verification_status")
            )
            != state_key
        ):
            raise ValueError("Different canonical lifecycle states must remain separate")
        sources.append(source)
    moved_occurrences = moved_evidence = 0
    if not conn.in_transaction:
        conn.execute("BEGIN")
    with _savepoint(conn, "consolidate_occurrences"):
        conn.execute(
            "CREATE TABLE IF NOT EXISTS finding_redirects "
            "(original_finding_id INTEGER PRIMARY KEY, original_public_id TEXT, "
            "canonical_finding_id INTEGER REFERENCES findings(id) ON DELETE SET NULL, "
            "source_snapshot TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (datetime('now')))"
        )
        for source in sources:
            finding_id = source["id"]
            child_ids = {}
            for table in (
                "finding_occurrences",
                "evidence",
                "finding_lifecycle_events",
                "finding_verification_observations",
            ):
                child_ids[table] = [
                    row[0]
                    for row in conn.execute(
                        f"SELECT id FROM {table} WHERE finding_id = ?",
                        (finding_id,),
                    )
                ]
                conn.execute(
                    f"UPDATE {table} SET finding_id = ? WHERE finding_id = ?",
                    (canonical_finding_id, finding_id),
                )
            moved_occurrences += len(child_ids["finding_occurrences"])
            moved_evidence += len(child_ids["evidence"])
            snapshot = {
                "source_finding": dict(source),
                "source_history_ids": child_ids,
                "redirect_to_finding_id": canonical_finding_id,
            }
            conn.execute(
                "INSERT INTO finding_redirects "
                "(original_finding_id, original_public_id, canonical_finding_id, source_snapshot) "
                "VALUES (?, ?, ?, ?)",
                (finding_id, source["public_id"], canonical_finding_id, json.dumps(snapshot)),
            )
            conn.execute(
                "UPDATE finding_redirects SET canonical_finding_id = ? "
                "WHERE canonical_finding_id = ?",
                (canonical_finding_id, finding_id),
            )
            conn.execute(
                "INSERT INTO finding_lifecycle_events "
                "(finding_id, previous_state, current_state, actor, reason) VALUES (?, ?, ?, ?, ?)",
                (canonical_finding_id, json.dumps(snapshot), json.dumps(state), actor, reason),
            )
    return {
        "canonical_finding_id": canonical_finding_id,
        "source_finding_ids": ids,
        "moved_occurrences": moved_occurrences,
        "moved_evidence": moved_evidence,
    }


def get_finding_redirect(
    conn: sqlite3.Connection, original_finding_id: int
) -> dict[str, Any] | None:
    """Resolve a removed intermediate ID without silently applying a state change elsewhere."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'finding_redirects'"
    ).fetchone():
        return None
    row = conn.execute(
        "SELECT * FROM finding_redirects WHERE original_finding_id = ?", (original_finding_id,)
    ).fetchone()
    return dict(row) if row else None
