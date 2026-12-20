"""Lossless occurrence accounting for grouped manual-review tasks."""

from __future__ import annotations

import json
from collections import Counter
from contextlib import suppress
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

from ..url_utils import sanitize_url


@lru_cache(maxsize=8192)
def _url_identity(raw: str, *, original: bool) -> str | None:
    clean = sanitize_url(raw)
    try:
        parsed = urlsplit(clean)
    except ValueError:
        return None
    if parsed.scheme in {"http", "https"} and parsed.netloc:
        return raw if original else clean
    return None


def recorded_page_urls(item: dict[str, Any], *, original: bool = False) -> list[str]:
    """Read affected URLs from recorded scope/evidence, never from the scan inventory."""
    urls: list[str] = []
    seen_urls: set[str] = set()
    seen_objs: set[int] = set()

    def add(value: Any) -> None:
        if isinstance(value, str):
            if value.lstrip().startswith("["):
                with suppress(ValueError):
                    add(json.loads(value))
                return
            identity = _url_identity(value, original=original)
            if identity is not None and identity not in seen_urls:
                seen_urls.add(identity)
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
        obj_id = id(value)
        if obj_id in seen_objs:
            return
        seen_objs.add(obj_id)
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


def _count_valid_page_items(entries: list[Any]) -> int:
    total = 0
    for entry in entries:
        if isinstance(entry, dict):
            candidate = entry.get("url") or entry.get("page_url")
            if isinstance(candidate, str) and _url_identity(candidate, original=False) is not None:
                total += 1
        elif isinstance(entry, str) and _url_identity(entry, original=False) is not None:
            total += 1
    return total


def recorded_page_count(item: dict[str, Any]) -> int:
    """Preserve recorded page IDs/query identities even when display URLs redact alike."""
    page_ids: set[str] = set()
    source_urls: set[str] = set()
    recorded_counts: list[int] = []
    seen_objs: set[int] = set()

    def _collect_direct_urls(val: Any) -> None:
        if isinstance(val, str):
            if val.lstrip().startswith("["):
                with suppress(ValueError):
                    _collect_direct_urls(json.loads(val))
                return
            identity = _url_identity(val, original=True)
            if identity is not None:
                source_urls.add(identity)
        elif isinstance(val, list):
            for entry in val:
                if isinstance(entry, dict):
                    _collect_direct_urls(entry.get("url") or entry.get("page_url"))
                else:
                    _collect_direct_urls(entry)

    def visit(value: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, list):
            obj_id = id(value)
            if obj_id in seen_objs:
                return
            seen_objs.add(obj_id)
            for entry in value:
                visit(entry, depth + 1)
        elif isinstance(value, dict):
            obj_id = id(value)
            if obj_id in seen_objs:
                return
            seen_objs.add(obj_id)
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
                recorded_counts.append(_count_valid_page_items(page_items))
            if depth > 0:
                review_member = all(key in value for key in (
                    "check_id", "page_reference_count", "page_urls", "evidence",
                ))
                member_source_urls = (
                    recorded_page_urls(value.get("evidence") or {}, original=True)
                    if review_member else []
                )
                for u_key in (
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
                    # review_occurrence() stores redacted display URLs alongside
                    # the original source evidence. They are aliases, not new pages.
                    # Without source scope, its actual page_url remains evidence.
                    if review_member and (u_key != "page_url" or member_source_urls):
                        continue
                    _collect_direct_urls(value.get(u_key))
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
                visit(value.get(key), depth + 1)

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
    ai_status = item.get("ai_status") or detail.get("ai_status")
    if "code-rule" in (
        item.get("source"), item.get("label"), detail.get("source"), detail.get("label"),
    ):
        ai_status = "NOT_ATTEMPTED"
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
        "ai_status": ai_status,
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
