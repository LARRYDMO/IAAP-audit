"""Export detected issues and suggested fixes without implying source changes."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, TextIO
from urllib.parse import urlsplit, urlunsplit

from ..decision.fingerprint import generate_stable_finding_id
from ..decision.lifecycle import get_finding_lifecycle
from ..url_utils import sanitize_html_snippet, sanitize_text, sanitize_url
from .privacy import public_report_data, safe_csv_cell

_APPLICATION_STATUS = "not_applied_to_source"
_PREVIEW_SCOPE = "temporary_browser_preview"
_UNRESOLVED_STATES = ("ERROR", "NEEDS_REVIEW", "NOT_TESTED")
_URL_PATTERN = re.compile(r"(?:https?://|//)[^\s\"'<>\\]+", re.IGNORECASE)
_USERINFO_PATTERN = re.compile(r"((?:https?:)?//)[^/\s]*@", re.IGNORECASE)
_CSV_FIELDS = (
    "record_type",
    "id",
    "scope",
    "rule_id",
    "criterion",
    "detection_status",
    "count",
    "title",
    "description",
    "selector",
    "affected_urls",
    "recommendation",
    "browser_preview",
    "application_status",
    "finding_status",
    "remediation_status",
    "verification_status",
    "lifecycle_updated_at",
)


def _safe_url(value: object) -> str:
    """Remove URL credentials before applying the project's report redaction."""
    if not isinstance(value, str) or not value.strip() or value == "Cross-page":
        return ""
    value = _USERINFO_PATTERN.sub(r"\1", value.strip())
    try:
        parts = urlsplit(value.strip())
        without_userinfo = urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1]))
    except ValueError:
        return "[invalid URL]"
    return sanitize_url(without_userinfo)


def _safe_text(value: object) -> str:
    """Sanitize text, selectors, and embedded URL attributes for export."""
    if not isinstance(value, str):
        return ""
    text = _URL_PATTERN.sub(lambda match: _safe_url(match.group(0)), value)
    return public_report_data(sanitize_text(sanitize_html_snippet(text)))


def _json_value(value: object) -> Any:
    """Decode persisted JSON without treating malformed data as structured evidence."""
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _affected_urls(finding: dict[str, Any]) -> list[str]:
    """Preserve the recorded affected scope and use check details only as a fallback."""
    raw = finding.get("affected_urls")
    candidates = _json_value(raw)
    if isinstance(candidates, str):
        candidates = [candidates]
    elif not isinstance(candidates, list):
        candidates = (
            [raw]
            if isinstance(raw, str) and raw.strip().lower().startswith(("http://", "https://", "/"))
            else []
        )
    urls = {url for value in candidates if (url := _safe_url(value))}
    if urls:
        return sorted(urls)
    details = _json_value(finding.get("scan_detail"))
    candidates = []
    if isinstance(details, dict):
        candidates = details.get("affected_pages")
        if not isinstance(candidates, list) or not candidates:
            page_items = details.get("page_items")
            candidates = (
                [item.get("url") for item in page_items if isinstance(item, dict)]
                if isinstance(page_items, list)
                else []
            )
    urls = {url for value in candidates if (url := _safe_url(value))}
    if not urls and (page_url := _safe_url(finding.get("page_url"))):
        urls.add(page_url)
    return sorted(urls)


def _browser_preview(raw: object) -> dict[str, Any]:
    """Keep preview verification separate from deployment or source application."""
    preview: dict[str, Any] = {
        "scope": _PREVIEW_SCOPE,
        "status": "NOT_TESTED",
        "verification_status": "UNVERIFIED",
        "verified_by_rescan": None,
    }
    if not raw:
        return preview
    data = _json_value(raw)
    if not isinstance(data, dict):
        preview["status"] = "INCONCLUSIVE"
        preview["details"] = "Stored browser preview verification could not be read."
        return preview
    observed_status = str(data.get("status") or "").upper()
    if observed_status in {
        "PASS",
        "FAIL",
        "NEEDS_REVIEW",
        "INCONCLUSIVE",
        "ERROR",
        "NOT_TESTED",
        "SKIPPED",
    }:
        preview["status"] = observed_status
    verified = data.get("verified_by_rescan")
    if isinstance(verified, bool):
        preview["verified_by_rescan"] = verified
    verification_status = str(data.get("verification_status") or "").upper()
    if verification_status in {"VERIFIED", "FAILED", "NOT_VERIFIABLE", "UNVERIFIED"}:
        preview["verification_status"] = verification_status
    elif observed_status == "PASS" or verified is True:
        preview["verification_status"] = "VERIFIED"
    elif observed_status == "FAIL":
        preview["verification_status"] = "FAILED"
    for key in ("details", "selector"):
        if key in data:
            preview[key] = _safe_text(data[key])
    return preview


def _finding_record(finding: dict[str, Any]) -> dict[str, Any]:
    """Build one issue record from the detection result and stored recommendation."""
    urls = _affected_urls(finding)
    rule_id = _safe_text(finding.get("rule_id") or finding.get("check_rule_id"))
    selector = _safe_text(finding.get("selector"))
    criterion = _safe_text(finding.get("wcag_criterion") or finding.get("check_criterion"))
    stable_id = _safe_text(finding.get("public_id")) or generate_stable_finding_id(
        rule_id, selector, urls[0] if urls else "", criterion
    )
    if rule_id in {"image-alt", "alt-text-quality"}:
        from ..decision.severity_rubric import describe_actual_defect
        from ..remediation.templates import generate_rule_fix

        snippet = str(finding.get("dom_snippet") or finding.get("before_code") or "")
        fix = generate_rule_fix(rule_id, selector, snippet)
        finding = {
            **finding,
            "title": "Check the image alternative",
            "description": describe_actual_defect(rule_id, selector, snippet),
            "recommendation": fix.recommended_change,
            # A past DOM write cannot verify the meaning of the current alternative.
            "remediation_verification": None,
        }
    return {
        "id": stable_id,
        **get_finding_lifecycle(finding),
        "scope": "scan" if finding.get("scan_check_result_id") is not None else "page",
        "rule_id": rule_id,
        "criterion": criterion,
        "detection_status": _safe_text(finding.get("detection_status")),
        "count": finding.get("occurrence_count") or 1,
        "title": _safe_text(finding.get("title")),
        "description": _safe_text(finding.get("description")),
        "selector": selector,
        "affected_urls": urls,
        "recommendation": _safe_text(finding.get("recommendation")),
        "browser_preview": _browser_preview(finding.get("remediation_verification")),
        "application_status": _APPLICATION_STATUS,
    }


def _unresolved_counts(conn: sqlite3.Connection, scan_id: int) -> dict[str, dict[str, int]]:
    """Count uncertain or failed executions independently of findings."""
    counts = {scope: dict.fromkeys(_UNRESOLVED_STATES, 0) for scope in ("page", "scan")}
    rows = conn.execute(
        "SELECT 'page' AS scope, cr.result, COUNT(*) AS count FROM check_results cr "
        "JOIN pages p ON cr.page_id = p.id WHERE p.scan_id = ? GROUP BY cr.result "
        "UNION ALL "
        "SELECT 'scan' AS scope, result, COUNT(*) AS count FROM scan_check_results "
        "WHERE scan_id = ? GROUP BY result",
        (scan_id, scan_id),
    ).fetchall()
    for row in rows:
        state = {"INCONCLUSIVE": "NEEDS_REVIEW", "AI_ERROR": "ERROR"}.get(
            row["result"], row["result"]
        )
        if state in _UNRESOLVED_STATES:
            counts[row["scope"]][state] += row["count"]
    return counts


def _atomic_write(path: Path, writer: Callable[[TextIO], None]) -> None:
    """Replace one completed artifact while leaving prior output intact on write failure."""
    temporary_path: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False
        ) as handle:
            temporary_path = Path(handle.name)
            writer(handle)
        temporary_path.replace(path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _csv_cell(value: Any) -> Any:
    """Keep untrusted text from becoming a spreadsheet formula when CSV is opened."""
    return safe_csv_cell(value)


def export_scan_issue_log(
    conn: sqlite3.Connection, scan_id: int, output_dir: Path | str
) -> tuple[Path, Path]:
    """Export scan issues, suggested fixes, preview results, and unresolved check counts.

    Browser verification only describes temporary page changes. These exports never
    imply that recommendations were applied to the audited website's source files.
    """
    rows = conn.execute(
        "SELECT f.*, p.url AS page_url, scr.detail AS scan_detail, "
        "COALESCE(cr.result, scr.result) AS detection_status, "
        "COALESCE(cr.rule_id, scr.rule_id) AS check_rule_id, "
        "COALESCE(cr.criterion, scr.criterion) AS check_criterion "
        "FROM findings f "
        "LEFT JOIN check_results cr ON f.check_result_id = cr.id "
        "LEFT JOIN pages p ON cr.page_id = p.id "
        "LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id "
        "WHERE p.scan_id = ? OR scr.scan_id = ? ORDER BY f.id",
        (scan_id, scan_id),
    ).fetchall()
    findings = [_finding_record(dict(row)) for row in rows]
    unresolved = _unresolved_counts(conn, scan_id)
    payload = {
        "schema_version": 1,
        "scan_id": scan_id,
        "application_status": _APPLICATION_STATUS,
        "verification_scope": _PREVIEW_SCOPE,
        "finding_count": len(findings),
        "unresolved_check_counts": unresolved,
        "findings": findings,
    }
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    json_path = destination / "issues_and_fixes.json"
    csv_path = destination / "issues_and_fixes.csv"

    def write_json(handle: TextIO) -> None:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    def write_csv(handle: TextIO) -> None:
        writer = csv.DictWriter(handle, fieldnames=_CSV_FIELDS)
        writer.writeheader()
        for finding in findings:
            record = {"record_type": "finding", **finding}
            for key in ("affected_urls", "browser_preview"):
                record[key] = json.dumps(record[key], ensure_ascii=False, sort_keys=True)
            writer.writerow({key: _csv_cell(value) for key, value in record.items()})
        for scope, states in unresolved.items():
            for status, count in states.items():
                writer.writerow(
                    {
                        "record_type": "check_summary",
                        "scope": scope,
                        "detection_status": status,
                        "count": count,
                        "application_status": _APPLICATION_STATUS,
                    }
                )

    _atomic_write(json_path, write_json)
    _atomic_write(csv_path, write_csv)
    return json_path, csv_path
