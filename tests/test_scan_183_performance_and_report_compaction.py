"""Tests for Scan #183 performance profiling, root-cause deduplication, and report compaction."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.decision.fingerprint import (
    group_findings_by_root_cause,
    normalize_selector,
)
from a11y_audit.report.builder import _finding_data, _report_context
from a11y_audit.scan import ScanTimings


def test_normalize_selector_strips_audit_markers() -> None:
    """Verify normalize_selector strips volatile audit-injected index attributes."""
    sel = 'img[data-a11y-image-index="18"].logo'
    norm = normalize_selector(sel)
    assert "data-a11y" not in norm
    assert "18" not in norm
    assert "img" in norm
    assert "logo" in norm

    sel2 = 'a[data-a11y-findex="nav-1"]'
    assert "data-a11y" not in normalize_selector(sel2)


def test_group_findings_by_root_cause_collapses_shared_component() -> None:
    """Verify shared components across multiple pages collapse into 1 root cause finding."""
    findings: list[dict[str, Any]] = [
        {
            "id": 101,
            "public_id": "A11Y-2026-000101",
            "rule_id": "alt-text-quality",
            "wcag_criterion": "1.1.1",
            "title": "Interactive image has empty alt text",
            "selector": 'img[data-a11y-image-index="1"]',
            "dom_snippet": '<img src="/assets/linkedin.svg" alt="" data-a11y-image-index="1">',
            "url": "https://example.com/",
            "priority": "P3",
            "severity": "MEDIUM",
            "occurrence_count": 1,
            "evidence": [
                {
                    "id": 1,
                    "evidence_type": "screenshot_crop",
                    "data_uri": "data:image/png;base64,AAA",
                }
            ],
        },
        {
            "id": 102,
            "public_id": "A11Y-2026-000102",
            "rule_id": "alt-text-quality",
            "wcag_criterion": "1.1.1",
            "title": "Interactive image has empty alt text",
            "selector": 'img[data-a11y-image-index="18"]',
            "dom_snippet": '<img src="/assets/linkedin.svg" alt="" data-a11y-image-index="18">',
            "url": "https://example.com/about",
            "priority": "P3",
            "severity": "MEDIUM",
            "occurrence_count": 1,
            "evidence": [
                {
                    "id": 2,
                    "evidence_type": "screenshot_crop",
                    "data_uri": "data:image/png;base64,AAA",
                }
            ],
        },
        {
            "id": 103,
            "public_id": "A11Y-2026-000103",
            "rule_id": "color-contrast",
            "wcag_criterion": "1.4.3",
            "title": "Insufficient contrast",
            "selector": "button.hero",
            "dom_snippet": '<button class="hero">Click</button>',
            "url": "https://example.com/",
            "priority": "P2",
            "severity": "HIGH",
            "occurrence_count": 1,
            "evidence": [],
        },
    ]

    grouped = group_findings_by_root_cause(findings)
    assert len(grouped) == 2, "Expected 2 root cause findings (linkedin.svg + hero button)"

    linkedin_f = next(f for f in grouped if f["rule_id"] == "alt-text-quality")
    assert linkedin_f["occurrence_count"] == 2
    assert len(linkedin_f["affected_urls_list"]) == 2
    assert "https://example.com/" in linkedin_f["affected_urls_list"]
    assert "https://example.com/about" in linkedin_f["affected_urls_list"]
    assert len(linkedin_f["occurrences"]) == 2
    # Verify representative evidence preserved (deduplicated)
    assert len(linkedin_f["evidence"]) == 1


def test_findings_appendix_json_generation(tmp_path: Path) -> None:
    """Verify companion findings_appendix.json is generated preserving all occurrences."""
    db_path = tmp_path / "test.db"
    conn = init_db(db_path)
    scan_id = create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    p1 = create_page(conn, scan_id, "https://example.com")
    p2 = create_page(conn, scan_id, "https://example.com/page2")

    conn.execute(
        "INSERT INTO check_results (id, page_id, rule_id, criterion, result) "
        "VALUES (1, ?, 'alt-text-quality', '1.1.1', 'FAIL')",
        (p1,),
    )
    conn.execute(
        "INSERT INTO check_results (id, page_id, rule_id, criterion, result) "
        "VALUES (2, ?, 'alt-text-quality', '1.1.1', 'FAIL')",
        (p2,),
    )
    conn.execute(
        "INSERT INTO findings (id, public_id, check_result_id, rule_id, wcag_criterion, "
        "title, status, selector, dom_snippet, priority, severity, fingerprint) "
        "VALUES (1, 'A11Y-001', 1, 'alt-text-quality', '1.1.1', 'Empty alt', 'OPEN', "
        "'img.logo', '<img src=\"/logo.png\">', 'P3', 'MEDIUM', 'fp1')",
    )
    conn.execute(
        "INSERT INTO findings (id, public_id, check_result_id, rule_id, wcag_criterion, "
        "title, status, selector, dom_snippet, priority, severity, fingerprint) "
        "VALUES (2, 'A11Y-002', 2, 'alt-text-quality', '1.1.1', 'Empty alt', 'OPEN', "
        "'img.logo', '<img src=\"/logo.png\">', 'P3', 'MEDIUM', 'fp2')",
    )
    conn.commit()

    f_data = _finding_data(conn, scan_id)
    findings = f_data[0]
    inconclusive = f_data[1]

    ctx = _report_context(conn, scan_id, findings, inconclusive)
    assert ctx.get("findings_appendix_path") is not None

    appendix_file = Path(ctx["findings_appendix_path"])
    assert appendix_file.exists()
    appendix_data = json.loads(appendix_file.read_text(encoding="utf-8"))
    assert len(appendix_data) == 2, "Both page occurrences must be preserved in appendix"
    assert {d["page_url"].rstrip("/") for d in appendix_data} == {
        "https://example.com",
        "https://example.com/page2",
    }


def test_inconclusive_grouping_collapses_repetitive_checks(tmp_path: Path) -> None:
    """Verify inconclusive review tasks group across sampled pages."""
    db_path = tmp_path / "test_inconc.db"
    conn = init_db(db_path)
    scan_id = create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    p1 = create_page(conn, scan_id, "https://example.com/1")
    p2 = create_page(conn, scan_id, "https://example.com/2")

    for p in (p1, p2):
        detail_json = json.dumps(
            {
                "help": "DOM metadata cannot establish whether this image contains text",
                "src": "/assets/icon.png",
            }
        )
        conn.execute(
            "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
            "VALUES (?, 'images-of-text', '1.4.5', 'INCONCLUSIVE', ?)",
            (p, detail_json),
        )
    conn.commit()

    f_data = _finding_data(conn, scan_id)
    inconclusive = f_data[1]
    assert len(inconclusive) == 1, "Expected duplicate images-of-text tasks to group into 1"
    assert inconclusive[0]["occurrence_count"] == 2
    assert inconclusive[0]["page_count"] == 2


def test_scan_timings_recommendation_and_dedup() -> None:
    """Test ScanTimings tracking recommendation and aggregation durations."""
    timings = ScanTimings()
    timings.crawl_seconds = 2.0
    timings.recommendation_seconds = 1.5
    timings.aggregation_dedup_seconds = 0.5
    timings.screenshot_seconds = 0.8
    timings.total_seconds = 4.8

    d = timings.to_dict()
    assert d["recommendation_seconds"] == 1.5
    assert d["aggregation_dedup_seconds"] == 0.5
    assert d["screenshot_seconds"] == 0.8
    assert d["total_seconds"] == 4.8
