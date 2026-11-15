"""Regression tests for cross-page finding scope and retained page evidence."""

import json
import sqlite3
from pathlib import Path

from a11y_audit.checks._common import persist_result, persist_scan_result
from a11y_audit.checks.cross_page import check_cross_page
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.report.builder import _finding_data


def _create_scan(
    tmp_path: Path, urls: list[str]
) -> tuple[sqlite3.Connection, int, list[int]]:
    """Create a local database with inspected pages and no browser or model calls."""
    conn = init_db(tmp_path / "scope.db")
    scan_id = create_scan(conn, urls, {}, str(tmp_path))
    page_ids = [create_page(conn, scan_id, url) for url in urls]
    return conn, scan_id, page_ids


def test_duplicate_title_finding_lists_only_affected_pages(tmp_path: Path) -> None:
    """A title shared by two of three pages retains that pair in storage and reporting."""
    urls = [
        "https://example.test/about?token=first-secret#intro",
        "https://example.test/contact?token=second-secret",
        "https://example.test/products?token=third-secret",
    ]
    conn, scan_id, page_ids = _create_scan(tmp_path, urls)
    try:
        results = check_cross_page(
            [
                {"url": urls[0], "title": "Example", "nav": ["Home"]},
                {"url": urls[1], "title": "Example", "nav": ["Home"]},
                {"url": urls[2], "title": "Products", "nav": ["Home"]},
            ],
            conn,
            scan_id,
        )
        result = next(item for item in results if item["rule_id"] == "unique-page-title")
        finding = conn.execute(
            "SELECT * FROM findings WHERE id = ?", (result["finding_id"],)
        ).fetchone()
        expected_urls = ["https://example.test/about", "https://example.test/contact"]
        assert json.loads(finding["affected_urls"]) == expected_urls
        assert finding["occurrence_count"] == 2
        assert finding["check_result_id"] is None
        assert finding["scan_check_result_id"] == result["scan_check_result_id"]

        evidence = conn.execute(
            "SELECT page_id, evidence_type, content FROM evidence WHERE finding_id = ? ORDER BY id",
            (finding["id"],),
        ).fetchall()
        assert [row["page_id"] for row in evidence] == page_ids
        assert all(row["evidence_type"] == "page_level_item" for row in evidence)
        assert [json.loads(row["content"])["title"] for row in evidence] == [
            "Example", "Example", "Products"
        ]
        assert all("token=" not in row["content"] for row in evidence)
        assert len(result["evidence_ids"]) == 3

        report_findings = _finding_data(conn, scan_id)[0]
        report_finding = next(
            item for item in report_findings if item["rule_id"] == "unique-page-title"
        )
        assert report_finding["affected_urls_list"] == expected_urls
        assert "affects 2 URLs" in report_finding["description"]
        assert int(report_finding["occurrence_count"]) == 2
    finally:
        conn.close()


def test_scan_scope_is_sanitized_unique_and_does_not_mutate_input(tmp_path: Path) -> None:
    """Repeated URL variants share one report URL while evidence keeps its page association."""
    urls = [
        "https://example.test/a?token=secret-one",
        "https://example.test/b?signature=secret-two#content",
    ]
    conn, scan_id, page_ids = _create_scan(tmp_path, urls)
    detail = {
        "title": "Navigation order requires review",
        "affected_pages": [urls[0], urls[0] + "#top", "", urls[1], "Cross-page"],
        "page_items": [{"url": url, "navigation": "Home, Contact"} for url in urls],
    }
    original_detail = json.loads(json.dumps(detail))
    try:
        result = persist_scan_result(
            conn,
            scan_id,
            rule_id="consistent-navigation",
            criterion="3.2.3",
            result="NEEDS_REVIEW",
            detail=detail,
        )
        expected_urls = ["https://example.test/a", "https://example.test/b"]
        finding = conn.execute(
            "SELECT affected_urls, occurrence_count FROM findings WHERE id = ?",
            (result["finding_id"],),
        ).fetchone()
        assert json.loads(finding["affected_urls"]) == expected_urls
        assert finding["occurrence_count"] == 2
        assert result["detail"]["affected_pages"] == expected_urls
        stored_detail = json.loads(
            conn.execute(
                "SELECT detail FROM scan_check_results WHERE id = ?",
                (result["scan_check_result_id"],),
            ).fetchone()[0]
        )
        assert stored_detail["affected_pages"] == expected_urls
        assert [item["url"] for item in stored_detail["page_items"]] == expected_urls
        evidence = conn.execute(
            "SELECT page_id, content FROM evidence WHERE finding_id = ? ORDER BY id",
            (result["finding_id"],),
        ).fetchall()
        assert [row["page_id"] for row in evidence] == page_ids
        assert [json.loads(row["content"])["url"] for row in evidence] == expected_urls
        assert detail == original_detail
    finally:
        conn.close()


def test_repeated_scan_finding_counts_distinct_affected_pages(tmp_path: Path) -> None:
    """Grouping overlapping scan checks adds new pages without counting the overlap twice."""
    urls = ["https://example.test/a", "https://example.test/b", "https://example.test/c"]
    conn, scan_id, _ = _create_scan(tmp_path, urls)
    try:
        finding_ids = []
        for affected in (urls[:2], urls[1:], urls[:2]):
            result = persist_scan_result(
                conn,
                scan_id,
                rule_id="consistent-navigation",
                criterion="3.2.3",
                result="NEEDS_REVIEW",
                detail={
                    "title": "Navigation order requires review",
                    "page_items": [{"url": url} for url in affected],
                },
            )
            finding_ids.append(result["finding_id"])
        assert len(set(finding_ids)) == 1
        finding = conn.execute(
            "SELECT affected_urls, occurrence_count FROM findings WHERE id = ?",
            (finding_ids[0],),
        ).fetchone()
        assert json.loads(finding["affected_urls"]) == urls
        assert finding["occurrence_count"] == 3
    finally:
        conn.close()


def test_page_findings_still_count_repeated_element_occurrences(tmp_path: Path) -> None:
    """Page-level grouping retains its element count when only one URL is affected."""
    urls = ["https://example.test/a"]
    conn, _, page_ids = _create_scan(tmp_path, urls)
    try:
        for _ in range(3):
            persist_result(
                conn,
                page_ids[0],
                rule_id="target-size",
                criterion="2.5.8",
                result="FAIL",
                selector="button.small-target",
                detail={"title": "Interactive target too small"},
            )
        findings = conn.execute("SELECT affected_urls, occurrence_count FROM findings").fetchall()
        assert len(findings) == 1
        assert json.loads(findings[0]["affected_urls"]) == urls
        assert findings[0]["occurrence_count"] == 3
    finally:
        conn.close()
