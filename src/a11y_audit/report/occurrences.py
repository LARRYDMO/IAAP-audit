"""Lossless occurrence accounting for grouped manual-review tasks."""

from __future__ import annotations

import json
from collections import Counter
from contextlib import suppress
from typing import Any
from urllib.parse import urlsplit

from ..url_utils import sanitize_url


def recorded_page_urls(item: dict[str, Any], *, original: bool = False) -> list[str]:
    """Read affected URLs from recorded scope/evidence, never from the scan inventory."""
    urls: list[str] = []

    def add(value: Any) -> None:
        if isinstance(value, str):
            if value.lstrip().startswith("["):
                with suppress(ValueError):
                    add(json.loads(value))
                return
            clean = sanitize_url(value)
            try:
                parsed = urlsplit(clean)
            except ValueError:
                return
            identity = value if original else clean
            if parsed.scheme in {"http", "https"} and parsed.netloc and identity not in urls:
                urls.append(identity)
        elif isinstance(value, list):
            for entry in value:
                if isinstance(entry, dict):
                    add(entry.get("url") or entry.get("page_url"))
                else:
                    add(entry)

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 5:
            return
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if not isinstance(value, dict):
            return
        for key in (
            "url",
            "page_url",
            "page_urls",
            "affected_urls_list",
            "affected_urls",
            "affected_pages",
            "pages",
            "page_items",
            "host_page_urls",
        ):
            add(value.get(key))
        for key in (
            "raw_detail",
            "detail",
            "finding_detail",
            "evidence",
            "summary",
            "document_scope",
            "raw_details",
            "raw_evidence",
        ):
            visit(value.get(key), depth + 1)
        occurrences = value.get("occurrences")
        if isinstance(occurrences, (list, tuple, set)):
            for occurrence in occurrences:
                visit(occurrence, depth + 1)

    visit(item)
    return urls


def recorded_page_count(item: dict[str, Any]) -> int:
    """Preserve recorded page IDs/query identities even when display URLs redact alike."""
    page_ids: set[str] = set()
    source_urls: set[str] = set()
    recorded_counts: list[int] = []

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, list):
            for entry in value:
                visit(entry, depth + 1)
        elif isinstance(value, dict):
            for key in ("page_ids", "host_page_ids"):
                identifiers = value.get(key)
                if isinstance(identifiers, (list, tuple, set)):
                    page_ids.update(
                        str(identifier)
                        for identifier in identifiers
                        if identifier is not None and not isinstance(identifier, bool)
                    )
            if value.get("page_id") is not None:
                page_ids.add(str(value["page_id"]))
            for key in ("page_reference_count", "host_reference_count"):
                count = value.get(key)
                if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                    recorded_counts.append(count)
            page_items = value.get("page_items")
            if isinstance(page_items, list):
                recorded_counts.append(
                    sum(bool(recorded_page_urls({"page_items": [entry]})) for entry in page_items)
                )
            for key in (
                "raw_detail",
                "detail",
                "finding_detail",
                "evidence",
                "summary",
                "document_scope",
                "raw_details",
                "raw_evidence",
                "page_items",
                "pages",
                "occurrences",
            ):
                nested = value.get(key)
                if key in {"raw_detail", "detail", "finding_detail", "evidence"}:
                    parsed = nested
                    if isinstance(parsed, str):
                        with suppress(ValueError):
                            parsed = json.loads(parsed)
                    if isinstance(parsed, dict):
                        source_urls.update(recorded_page_urls(parsed, original=True))
                visit(nested, depth + 1)

    visit(item)
    url_count = len(source_urls) if source_urls else len(recorded_page_urls(item, original=True))
    return max(len(page_ids), url_count, *recorded_counts, 0)


def review_occurrence(item: dict[str, Any]) -> dict[str, Any]:
    """Retain the actual element, evidence and capture failure behind a queue row."""
    detail = item.get("raw_detail") or item.get("detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except ValueError:
            detail = {"description": detail}
    if not isinstance(detail, dict):
        detail = {}
    return {
        "check_id": item.get("id"),
        "page_url": item.get("url"),
        "page_urls": recorded_page_urls(item),
        "page_reference_count": recorded_page_count(item),
        "selector": detail.get("stable_locator")
        or item.get("selector")
        or detail.get("selector")
        or "",
        "rule_id": item.get("rule_id"),
        "criterion": item.get("criterion"),
        "description": detail.get("description") or item.get("detail"),
        "pixels_captured": detail.get("pixels_captured", item.get("pixels_captured")),
        "capture_method": detail.get("capture_method", item.get("capture_method")),
        "capture_failure_reason": detail.get(
            "capture_failure_reason", item.get("capture_failure_reason")
        ),
        "evidence": detail,
        "ai_classification": item.get("ai_classification") or detail.get("ai_classification"),
        "ai_reason": item.get("ai_reason") or detail.get("ai_reason"),
        "ai_error": item.get("ai_error") or detail.get("ai_error"),
        "ai_status": item.get("ai_status") or detail.get("ai_status"),
    }


def update_review_occurrences(target: dict[str, Any], source: dict[str, Any]) -> None:
    """Merge members without presenting one member's pixels/reason as the whole group."""
    occurrences = target.setdefault("occurrences", [])
    incoming = source.get("occurrences") or [review_occurrence(source)]
    seen = {(o.get("check_id"), o.get("page_url"), o.get("selector")) for o in occurrences}
    for occurrence in incoming:
        key = (occurrence.get("check_id"), occurrence.get("page_url"), occurrence.get("selector"))
        if key not in seen:
            occurrences.append(dict(occurrence))
            seen.add(key)
    known = [o.get("pixels_captured") for o in occurrences]
    target["pixels_captured"] = (
        True
        if known and all(v is True for v in known)
        else False
        if known and all(v is False for v in known)
        else None
    )
    counts = Counter(
        "CAPTURED" if v is True else "FAILED" if v is False else "NOT_ATTEMPTED" for v in known
    )
    target["capture_status_counts"] = dict(counts)
    target["selectors"] = list(dict.fromkeys(o.get("selector") for o in occurrences))
    target["capture_failure_reasons"] = list(
        dict.fromkeys(
            o["capture_failure_reason"] for o in occurrences if o.get("capture_failure_reason")
        )
    )
    target["capture_failure_reason"] = "; ".join(target["capture_failure_reasons"]) or None
    target["all_failure_reasons"] = list(target["capture_failure_reasons"])
