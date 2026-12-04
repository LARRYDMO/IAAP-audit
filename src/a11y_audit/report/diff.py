"""Versioned comparison of observations and scope; disappearance never proves repair."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

_STORAGE_CONFIG = {"database_path", "output_dir", "scope_file", "evaluation_mode"}
_PROVENANCE = ("identity_version", "engine_fingerprint", "rule_fingerprint", "browser_fingerprint")
_OBSERVATIONS = (
    "severity",
    "priority",
    "result",
    "finding_status",
    "remediation_status",
    "verification_status",
    "title",
    "description",
    "triage_verdict",
    "observed_condition",
)


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _canonical_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            return None
        host = parts.hostname.lower()
        host = f"[{host}]" if ":" in host else host
        if parts.port and (parts.scheme.lower(), parts.port) not in {("http", 80), ("https", 443)}:
            host += f":{parts.port}"
        return urlunsplit((parts.scheme.lower(), host, parts.path or "/", parts.query, ""))
    except ValueError:
        return None


def _findings(report: Any) -> list[dict[str, Any]]:
    if isinstance(report, list):
        return [r for r in report if isinstance(r, dict)]
    if not isinstance(report, dict):
        return []
    for field in ("findings", "root_causes"):
        if isinstance(report.get(field), list):
            records = [r for r in report[field] if isinstance(r, dict)]
            resolved = report.get("resolved_findings")
            return records + (
                [r for r in resolved if isinstance(r, dict)] if isinstance(resolved, list) else []
            )
    return []


def _page_key(row: dict[str, Any]) -> str | None:
    for field in ("page_url_key", "page_identity", "url_key"):
        value = row.get(field)
        if isinstance(value, str) and value:
            return value
    return None


def _scope(report: Any) -> dict[str, Any]:
    report = report if isinstance(report, dict) else {}
    ledger = report.get("crawl_ledger") or {}
    ledger = ledger if isinstance(ledger, dict) else {}
    rows = ledger.get("items", [])
    rows = rows if isinstance(rows, list) else []
    pages = report.get("pages", [])
    aliases: dict[str, set[str]] = defaultdict(set)
    inspected: set[str] = set()
    for row in [*rows, *(pages if isinstance(pages, list) else [])]:
        if not isinstance(row, dict) or not (key := _page_key(row)):
            continue
        for field in ("url", "page_url", "final_url"):
            if url := _canonical_url(row.get(field)):
                aliases[url].add(key)
        if row.get("state") == "INSPECTED":
            inspected.add(key)
    return {"aliases": aliases, "inspected": inspected, "known": "items" in ledger}


def _identity(row: dict[str, Any], scope: dict[str, Any]) -> tuple[str | None, str, str | None]:
    page = _page_key(row)
    strong_page = bool(page)
    if not page:
        url = _canonical_url(row.get("page_url") or row.get("url"))
        aliases = scope["aliases"].get(url, set())
        if len(aliases) == 1:
            page, strong_page = next(iter(aliases)), True
        elif len(aliases) > 1:
            return None, "AMBIGUOUS_PAGE", None
        elif url:
            page = "legacy-url:" + _digest(url)
    rule, selector = row.get("rule_id"), row.get("selector")
    frame = {
        k: row[k]
        for k in ("frame_context", "frame_path", "shadow_path", "target_path")
        if row.get(k) is not None
    }
    if rule and selector and page:
        return (
            _digest([rule, page, selector, frame]),
            "STRUCTURED" if strong_page and frame else "LEGACY_TARGET",
            page,
        )
    public_id = row.get("public_id")
    if not public_id:
        public_id = row.get("id") if isinstance(row.get("id"), str) else None
    if rule and isinstance(public_id, str) and public_id and not public_id.isdecimal():
        return _digest([rule, public_id, page, selector, frame]), "LEGACY_REFERENCE", page
    return None, "UNKNOWN", page


def _flatten(report: Any, scope: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for root_index, root in enumerate(_findings(report)):
        occurrences = root.get("occurrences")
        occurrences = occurrences if isinstance(occurrences, list) and occurrences else [{}]
        for index, occurrence in enumerate(occurrences):
            invalid_occurrence = not isinstance(occurrence, dict)
            occurrence = occurrence if isinstance(occurrence, dict) else {}
            row = {k: v for k, v in root.items() if k != "occurrences"}
            row.update(occurrence)
            identity, quality, page = _identity(row, scope)
            if invalid_occurrence:
                identity, quality = None, "INVALID_OCCURRENCE"
            row["_comparison"] = {
                "identity": identity,
                "identity_quality": quality,
                "page_identity": page,
                "root_reference": {
                    "index": root_index,
                    "id": root.get("id"),
                    "public_id": root.get("public_id"),
                },
                "occurrence_index": index,
                "reasons": [],
            }
            rows.append(row)
    return rows


def _configuration(report: Any) -> dict[str, Any] | None:
    try:
        value = report.get("scan", {}).get("config_json")
        value = json.loads(value) if isinstance(value, str) else value
    except (AttributeError, TypeError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    return {k: v for k, v in value.items() if k not in _STORAGE_CONFIG}


def _comparability(a: Any, b: Any, sa: dict, sb: dict) -> dict[str, Any]:
    reasons, unknown, changed = [], False, False
    config_a, config_b = _configuration(a), _configuration(b)
    if config_a is None or config_b is None:
        reasons.append("CONFIGURATION_UNKNOWN")
        unknown = True
    elif config_a != config_b:
        reasons.append("EXECUTION_CONFIGURATION_CHANGED")
        changed = True
    pa = a.get("comparison_provenance", {}) if isinstance(a, dict) else {}
    pb = b.get("comparison_provenance", {}) if isinstance(b, dict) else {}
    for key in _PROVENANCE:
        if not pa.get(key) or not pb.get(key):
            reasons.append(key.upper() + "_UNKNOWN")
            unknown = True
        elif pa[key] != pb[key]:
            reasons.append(key.upper() + "_CHANGED")
            changed = True
    if not sa["known"] or not sb["known"]:
        reasons.append("INSPECTED_PAGE_SCOPE_UNKNOWN")
        unknown = True
    elif sa["inspected"] != sb["inspected"]:
        reasons.append("INSPECTED_PAGE_SCOPE_CHANGED")
        changed = True
    for field in ("comparison_execution", "document_stage_counts"):
        first = a.get(field) if isinstance(a, dict) else None
        second = b.get(field) if isinstance(b, dict) else None
        if first is None or second is None:
            reasons.append(field.upper() + "_UNKNOWN")
            unknown = True
        elif first != second:
            reasons.append(field.upper() + "_CHANGED")
            changed = True
    return {
        "status": "UNKNOWN" if unknown else "PARTIAL" if changed else "COMPARABLE",
        "reasons": reasons,
        "shared_page_identities": sorted(sa["inspected"] & sb["inspected"]),
        "only_a_page_identities": sorted(sa["inspected"] - sb["inspected"]),
        "only_b_page_identities": sorted(sb["inspected"] - sa["inspected"]),
        "source_verification": "Use canonical lifecycle proof; absence never establishes repair.",
    }


def _annotate(row: dict, reason: str, **extra: Any) -> dict:
    return {**row, "_comparison": {**row["_comparison"], "reasons": [reason], **extra}}


def _reference(row: dict) -> str:
    root = row["_comparison"]["root_reference"]
    return str(root.get("public_id") or root.get("id") or f"record:{root['index']}")


def diff_scans(scan_a_path: Path | str, scan_b_path: Path | str) -> dict[str, Any]:
    """Compare scope and observations; do not infer fixes from missing findings."""
    reports = [
        json.loads(Path(p).read_text(encoding="utf-8-sig")) for p in (scan_a_path, scan_b_path)
    ]
    scopes = [_scope(report) for report in reports]
    rows = [_flatten(report, scope) for report, scope in zip(reports, scopes, strict=True)]
    indexes: list[dict[str, list[dict]]] = [defaultdict(list), defaultdict(list)]
    categories = ("new", "unchanged", "changed", "removed_unverified", "fixed", "identity_unknown")
    result: dict[str, Any] = {
        "schema_version": 2,
        "count_unit": "occurrence",
        "scan_a": str(scan_a_path),
        "scan_b": str(scan_b_path),
        "comparison": _comparability(*reports, *scopes),
        "diagnostics": [],
        **{key: [] for key in categories},
    }
    for side, observations in enumerate(rows):
        for row in observations:
            if key := row["_comparison"]["identity"]:
                indexes[side][key].append(row)
            else:
                result["identity_unknown"].append(
                    _annotate(row, "INSUFFICIENT_IDENTITY", scan=side)
                )
    for key in sorted(set(indexes[0]) | set(indexes[1])):
        left, right = indexes[0].get(key, []), indexes[1].get(key, [])
        if len(left) > 1 or len(right) > 1:
            result["diagnostics"].append(
                {
                    "code": "AMBIGUOUS_DUPLICATE_IDENTITY",
                    "count_a": len(left),
                    "count_b": len(right),
                }
            )
            result["identity_unknown"].extend(
                _annotate(row, "AMBIGUOUS_DUPLICATE_IDENTITY", scan=side)
                for side, values in enumerate((left, right))
                for row in values
            )
        elif not left:
            result["new"].append(_annotate(right[0], "NEWLY_OBSERVED_IN_B"))
        elif not right:
            page = left[0]["_comparison"]["page_identity"]
            reason = (
                "PAGE_NOT_INSPECTED"
                if scopes[1]["known"] and page and page not in scopes[1]["inspected"]
                else "NO_TARGET_SPECIFIC_SOURCE_PASS_EVIDENCE"
            )
            result["removed_unverified"].append(_annotate(left[0], reason))
        else:
            fields = [field for field in _OBSERVATIONS if left[0].get(field) != right[0].get(field)]
            if fields:
                result["changed"].append(
                    _annotate(
                        right[0],
                        "OBSERVATION_CHANGED",
                        changed_fields=fields,
                        before={field: left[0].get(field) for field in fields},
                    )
                )
            else:
                result["unchanged"].append(_annotate(right[0], "PERSISTENT_OBSERVATION"))
    if any(
        row["_comparison"]["identity_quality"] != "STRUCTURED"
        for observations in rows
        for row in observations
    ):
        result["comparison"]["status"] = "UNKNOWN"
        result["comparison"]["reasons"].append("LEGACY_OR_INCOMPLETE_TARGET_IDENTITY")
    result["counts"] = {
        "total_a": len(rows[0]),
        "total_b": len(rows[1]),
        **{key: len(result[key]) for key in categories},
    }
    result["summary"] = {
        "total_a": len(rows[0]),
        "total_b": len(rows[1]),
        **{key + "_count": len(result[key]) for key in categories},
    }
    for key in categories:
        result[key + "_ids"] = [_reference(row) for row in result[key]]
    return result


def format_diff_report(diff_data: dict[str, Any]) -> str:
    """Render comparability prominently and distinguish absence from source repair."""
    comparison = diff_data["comparison"]
    lines = [
        "Accessibility observation comparison",
        f"Comparability: {comparison['status']}",
        "Absence does not establish a source repair.",
        "Reasons: " + ", ".join(comparison["reasons"]),
    ]
    for key, title in (
        ("new", "Newly observed findings"),
        ("unchanged", "Persistent findings"),
        ("changed", "Changed findings"),
        ("removed_unverified", "No longer observed; repair unverified"),
        ("fixed", "Verified source repairs"),
        ("identity_unknown", "Findings with uncertain identity"),
    ):
        lines.append(f"\n{title}: {len(diff_data[key])}")
        for row in diff_data[key]:
            lines.append(
                f"  {_reference(row)} | {row.get('rule_id', '?')} | "
                + ", ".join(row["_comparison"]["reasons"])
            )
    return "\n".join(lines)
