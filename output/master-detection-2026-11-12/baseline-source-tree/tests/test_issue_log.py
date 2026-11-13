"""Tests for scan issue exports and truthful preview-only fix reporting."""

import csv
import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import (
    add_check_result,
    add_finding,
    add_scan_check_result,
    create_page,
    create_scan,
)
from a11y_audit.report.issue_log import export_scan_issue_log


@pytest.fixture
def scan_db(tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, int, int]]:
    """Create an isolated scan database without browser or model execution."""
    conn = init_db(tmp_path / "issues.db")
    scan_id = create_scan(conn, ["https://example.test/a"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test/a")
    try:
        yield conn, scan_id, page_id
    finally:
        conn.close()


def _csv_records(path: Path) -> list[dict[str, str]]:
    """Read the CSV using the same standard parser used by export consumers."""
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def test_issue_log_counts_unresolved_checks_without_findings(
    scan_db: tuple[sqlite3.Connection, int, int], tmp_path: Path
) -> None:
    """Empty finding sets still disclose unresolved page and scan executions."""
    conn, scan_id, page_id = scan_db
    for status in ("ERROR", "NEEDS_REVIEW", "INCONCLUSIVE", "NOT_TESTED", "PASS", "FAIL"):
        add_check_result(conn, page_id, "page-check", status)
    for status in ("ERROR", "AI_ERROR", "NEEDS_REVIEW", "NOT_TESTED", "PASS"):
        add_scan_check_result(conn, scan_id, "scan-check", status)
    other_scan = create_scan(conn, ["https://other.test"], {}, str(tmp_path))
    other_page = create_page(conn, other_scan, "https://other.test")
    add_check_result(conn, other_page, "other-page-check", "ERROR")
    add_scan_check_result(conn, other_scan, "other-scan-check", "ERROR")

    json_path, csv_path = export_scan_issue_log(conn, scan_id, tmp_path / "exports")

    assert json_path.name == "issues_and_fixes.json"
    assert csv_path.name == "issues_and_fixes.csv"
    result = json.loads(json_path.read_text(encoding="utf-8"))
    assert result["findings"] == []
    assert result["finding_count"] == 0
    assert result["unresolved_check_counts"] == {
        "page": {"ERROR": 1, "NEEDS_REVIEW": 2, "NOT_TESTED": 1},
        "scan": {"ERROR": 2, "NEEDS_REVIEW": 1, "NOT_TESTED": 1},
    }
    records = _csv_records(csv_path)
    assert len(records) == 6
    assert all(record["record_type"] == "check_summary" for record in records)
    assert {
        (record["scope"], record["detection_status"]): int(record["count"])
        for record in records
    } == {
        (scope, status): count
        for scope, statuses in result["unresolved_check_counts"].items()
        for status, count in statuses.items()
    }


def test_issue_log_keeps_page_and_cross_page_scope_and_detection_separate_from_preview(
    scan_db: tuple[sqlite3.Connection, int, int], tmp_path: Path
) -> None:
    """A passing browser preview never changes detected failure or source application state."""
    conn, scan_id, page_id = scan_db
    page_check = add_check_result(conn, page_id, "button-name", "FAIL", criterion="4.1.2")
    add_finding(
        conn,
        fingerprint="page-finding",
        public_id="A11Y-page-stable",
        title="Button has no accessible name",
        check_result_id=page_check,
        rule_id="button-name",
        wcag_criterion="4.1.2",
        selector="#submit",
        recommendation="Add a meaningful accessible name.",
        remediation_verification=json.dumps({
            "status": "PASS", "verification_status": "VERIFIED",
            "verified_by_rescan": True, "remediation_status": "Applied",
            "details": "The accessible name was observed in the temporary browser page.",
            "applied_patch": "temporary browser code",
        }),
    )
    scan_check = add_scan_check_result(
        conn, scan_id, "consistent-navigation", "NEEDS_REVIEW", criterion="3.2.3",
        detail=json.dumps({"affected_pages": [
            "https://example.test/a", "https://example.test/b", "https://example.test/c"
        ]}),
    )
    add_finding(
        conn,
        fingerprint="cross-page-finding",
        public_id="A11Y-scan-stable",
        title="Navigation needs review",
        scan_check_result_id=scan_check,
        rule_id="consistent-navigation",
        wcag_criterion="3.2.3",
        affected_urls=json.dumps([
            "https://example.test/b?token=one", "https://example.test/a#navigation",
            "https://example.test/b?token=two",
        ]),
    )
    other_scan = create_scan(conn, ["https://other.test"], {}, str(tmp_path))
    other_check = add_scan_check_result(conn, other_scan, "other-rule", "FAIL")
    add_finding(conn, "other-finding", "Another scan", scan_check_result_id=other_check)

    json_path, csv_path = export_scan_issue_log(conn, scan_id, tmp_path)

    result = json.loads(json_path.read_text(encoding="utf-8"))
    findings = {finding["id"]: finding for finding in result["findings"]}
    assert set(findings) == {"A11Y-page-stable", "A11Y-scan-stable"}
    page_issue = findings["A11Y-page-stable"]
    assert page_issue["scope"] == "page"
    assert page_issue["detection_status"] == "FAIL"
    assert page_issue["affected_urls"] == ["https://example.test/a"]
    assert page_issue["browser_preview"]["status"] == "PASS"
    assert page_issue["browser_preview"]["scope"] == "temporary_browser_preview"
    assert page_issue["application_status"] == "not_applied_to_source"
    assert "remediation_status" not in page_issue["browser_preview"]
    assert "applied_patch" not in page_issue["browser_preview"]
    scan_issue = findings["A11Y-scan-stable"]
    assert scan_issue["scope"] == "scan"
    assert scan_issue["detection_status"] == "NEEDS_REVIEW"
    assert scan_issue["affected_urls"] == ["https://example.test/a", "https://example.test/b"]
    assert scan_issue["browser_preview"]["status"] == "NOT_TESTED"
    exported_findings = [row for row in _csv_records(csv_path) if row["record_type"] == "finding"]
    assert len(exported_findings) == 2
    assert exported_findings[0]["detection_status"] == "FAIL"
    assert json.loads(exported_findings[0]["browser_preview"])["status"] == "PASS"
    assert all(row["application_status"] == "not_applied_to_source" for row in exported_findings)


def test_issue_log_redacts_url_secrets_in_all_exported_fields_without_mutating_database(
    scan_db: tuple[sqlite3.Connection, int, int], tmp_path: Path
) -> None:
    """Credentials, URL queries, fragments, and relative URL attributes stay out of artifacts."""
    conn, scan_id, page_id = scan_db
    raw_url = (
        "https://export-user:export-password@example.test/a"
        "?token=url-query-secret#url-fragment-secret"
    )
    conn.execute("UPDATE pages SET url = ? WHERE id = ?", (raw_url, page_id))
    check_id = add_check_result(conn, page_id, "link-name", "FAIL", criterion="2.4.4")
    finding_id = add_finding(
        conn,
        fingerprint="private-url-finding",
        title="See https://example.test/help?token=title-secret",
        description="Read https://export-user:export-password@example.test/doc?key=description-secret",
        check_result_id=check_id,
        rule_id="link-name",
        wcag_criterion="2.4.4",
        selector='a[href="https://export-user:export-password@example.test/a?token=selector-secret"]',
        affected_urls=json.dumps([raw_url]),
        recommendation=(
            'Use <a href="/help?token=relative-secret">Help</a>; '
            "see https://example.test/help?token=recommendation-secret"
        ),
        remediation_verification=json.dumps({
            "status": "FAIL",
            "details": "Preview https://export-user:export-password@example.test/a?token=preview-secret",
        }),
    )

    paths = export_scan_issue_log(conn, scan_id, tmp_path)

    for path in paths:
        text = path.read_text(encoding="utf-8")
        for secret in (
            "export-user", "export-password", "url-query-secret", "url-fragment-secret",
            "title-secret", "description-secret", "selector-secret", "relative-secret",
            "recommendation-secret", "preview-secret",
        ):
            assert secret not in text
    result = json.loads(paths[0].read_text(encoding="utf-8"))
    issue = result["findings"][0]
    assert issue["affected_urls"] == ["https://example.test/a"]
    assert issue["selector"] == 'a[href="https://example.test/a"]'
    assert issue["id"].startswith("A11Y-")
    assert conn.execute("SELECT url FROM pages WHERE id = ?", (page_id,)).fetchone()[0] == raw_url
    assert "description-secret" in conn.execute(
        "SELECT description FROM findings WHERE id = ?", (finding_id,)
    ).fetchone()[0]
    export_scan_issue_log(conn, scan_id, tmp_path)
    repeated = json.loads(paths[0].read_text(encoding="utf-8"))
    assert repeated["findings"][0]["id"] == issue["id"]


@pytest.mark.parametrize("legacy_urls", [None, "Cross-page", '["Cross-page"]'])
def test_issue_log_uses_scan_scope_fallback_and_preserves_unreadable_preview_uncertainty(
    scan_db: tuple[sqlite3.Connection, int, int], tmp_path: Path, legacy_urls: str | None
) -> None:
    """Legacy findings without affected URLs use scan check evidence without inventing success."""
    conn, scan_id, _ = scan_db
    check_id = add_scan_check_result(
        conn, scan_id, "unique-page-title", "FAIL", criterion="2.4.2",
        detail=json.dumps({"page_items": [
            {"url": "https://example.test/b?token=secret"},
            {"url": "https://example.test/a"},
        ]}),
    )
    add_finding(
        conn, "legacy-finding", "Duplicate titles", scan_check_result_id=check_id,
        affected_urls=legacy_urls,
        remediation_verification="not structured verification evidence",
    )

    json_path, _ = export_scan_issue_log(conn, scan_id, tmp_path)

    result = json.loads(json_path.read_text(encoding="utf-8"))["findings"][0]
    assert result["rule_id"] == "unique-page-title"
    assert result["criterion"] == "2.4.2"
    assert result["affected_urls"] == ["https://example.test/a", "https://example.test/b"]
    assert result["browser_preview"]["status"] == "INCONCLUSIVE"
    assert result["browser_preview"]["verification_status"] == "UNVERIFIED"
    assert result["application_status"] == "not_applied_to_source"


@pytest.mark.parametrize(
    "untrusted_text",
    ["=1+1", "+SUM(1,2)", "-SUM(1,2)", "@SUM(1,2)", "\t=1+1", "\r\n \t@SUM(1,2)"],
)
def test_issue_log_csv_neutralizes_formulas_without_changing_json_or_structured_cells(
    scan_db: tuple[sqlite3.Connection, int, int], tmp_path: Path, untrusted_text: str
) -> None:
    """Spreadsheet-safe text leaves canonical JSON, stable IDs, counts, and JSON cells intact."""
    conn, scan_id, page_id = scan_db
    check_id = add_check_result(conn, page_id, "button-name", "FAIL", criterion="4.1.2")
    add_finding(
        conn, "formula-finding", untrusted_text, check_result_id=check_id,
        public_id="A11Y-stable-id", rule_id="button-name", selector=untrusted_text,
        description=untrusted_text, recommendation=untrusted_text, occurrence_count=2,
        affected_urls=json.dumps(["https://example.test/a"]),
        remediation_verification=json.dumps({"status": "PASS", "details": untrusted_text}),
    )

    json_path, csv_path = export_scan_issue_log(conn, scan_id, tmp_path)

    issue = json.loads(json_path.read_text(encoding="utf-8"))["findings"][0]
    record = next(row for row in _csv_records(csv_path) if row["record_type"] == "finding")
    for field in ("title", "description", "selector", "recommendation"):
        assert issue[field] == untrusted_text
        assert record[field] == "'" + untrusted_text
    assert record["id"] == issue["id"] == "A11Y-stable-id"
    assert record["count"] == "2"
    assert issue["count"] == 2
    assert json.loads(record["affected_urls"]) == issue["affected_urls"]
    assert json.loads(record["browser_preview"]) == issue["browser_preview"]
    assert issue["browser_preview"]["details"] == untrusted_text
