"""Unit and integration tests for RenderQuality assessment and policy enforcement.

Covers:
1. Raster pixel analysis (monochrome / distinct color detection).
2. Blank screenshot filtering and replacement with note.
3. DOM & iframe geometry inspection for embedded PDF documents.
4. Render dependency policy enforcement (NOT_TESTED for rendering-dependent criteria).
5. Aggregation rules and matrix/executive summary sampling disclosures.
"""

from __future__ import annotations

import http.server
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit import safety
from a11y_audit.config import load_config
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.crawler.render_quality import (
    RENDER_DEPENDENT_CRITERIA,
    RenderQualityAssessment,
    RenderQualityState,
    analyze_screenshot_pixels,
    apply_render_quality_policy,
    assess_render_quality,
    is_blank_screenshot_bytes,
)
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_evidence, add_finding, create_page, create_scan
from a11y_audit.report.builder import _finding_data, _load_evidence, _report_context
from a11y_audit.scan import run_scan

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()


class FixtureHttpHandler(http.server.SimpleHTTPRequestHandler):
    """Serve fixture files for render quality tests."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture(scope="module")
def render_fixture_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


# --- Unit Tests: Pixel Analysis ---


def test_pixel_analysis_on_synthetic_white_png() -> None:
    """Monochrome PNG returns high primary fraction and low distinct colors."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 400, "height": 300})
        page.set_content("<body style='background: white; margin: 0;'></body>")
        shot = page.screenshot()
        browser.close()

    result = analyze_screenshot_pixels(shot)
    assert result["distinct_colors"] <= 2
    assert result["primary_color_fraction"] >= 0.99
    assert result["is_viewport_monochrome"] is True
    assert is_blank_screenshot_bytes(shot) is True


def test_pixel_analysis_on_content_page() -> None:
    """Page with varied styling and content is not classified as monochrome."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 400, "height": 300})
        page.set_content(
            "<body style='background: #112233; color: #ffbb00; padding: 20px;'>"
            "<h1>Header Title</h1><p style='color: #00ffcc;'>Multiple color blocks</p>"
            "<div style='width: 100px; height: 100px; background: red;'></div>"
            "</body>"
        )
        shot = page.screenshot()
        browser.close()

    result = analyze_screenshot_pixels(shot)
    assert result["distinct_colors"] > 3
    assert is_blank_screenshot_bytes(shot) is False


# --- Integration Tests: assess_render_quality on Fixtures ---


def test_assess_render_quality_blank_pdf_viewer(render_fixture_server: int) -> None:
    """blank_pdf_viewer.html is classified as EMBEDDED_DOCUMENT_OPAQUE."""
    url = f"http://127.0.0.1:{render_fixture_server}/blank_pdf_viewer.html"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url, wait_until="networkidle")
        assessment = assess_render_quality(page)
        browser.close()

    assert assessment.state == RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE
    assert assessment.has_embedded_pdf is True
    assert assessment.iframe_area_fraction > 0.80
    assert any("embedded PDF" in r for r in assessment.reasons)


def test_assess_render_quality_normal_page(render_fixture_server: int) -> None:
    """Normal content page is classified as OK."""
    url = f"http://127.0.0.1:{render_fixture_server}/contrast_gold_link.html"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1280, "height": 720})
        page.goto(url, wait_until="networkidle")
        assessment = assess_render_quality(page)
        browser.close()

    assert assessment.state == RenderQualityState.OK
    assert assessment.has_embedded_pdf is False


# --- Policy Table & Database Enforcement Tests ---


def test_apply_render_quality_policy_converts_pass_to_not_tested(tmp_path: Path) -> None:
    """Rendering-dependent criteria on EMBEDDED_DOCUMENT_OPAQUE pages become NOT_TESTED."""
    db_file = tmp_path / "test_policy.db"
    conn = init_db(db_file)
    scan_id = create_scan(conn, ["http://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "http://example.test/viewer")

    # Insert fake PASS results for 1.4.3 (rendering-dependent) and 2.4.2 (metadata, page-title)
    add_check_result(conn, page_id, "color-contrast", "PASS", criterion="1.4.3")
    add_check_result(conn, page_id, "page-title", "PASS", criterion="2.4.2")

    assessment = RenderQualityAssessment(
        state=RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE,
        reasons=["Page content not rendered/inspectable (embedded PDF)"],
        has_embedded_pdf=True,
    )

    apply_render_quality_policy(conn, page_id, assessment)

    rows = conn.execute(
        "SELECT criterion, result, detail FROM check_results WHERE page_id = ?",
        (page_id,),
    ).fetchall()
    results_by_crit = {r[0]: (r[1], r[2]) for r in rows}

    # 1.4.3 must be converted to NOT_TESTED
    res_143, detail_143 = results_by_crit["1.4.3"]
    assert res_143 == "NOT_TESTED"
    assert "embedded PDF" in detail_143

    # 2.4.2 (page title, not rendering-dependent) remains PASS
    res_242, _ = results_by_crit["2.4.2"]
    assert res_242 == "PASS"

    # All criteria in RENDER_DEPENDENT_CRITERIA now exist as NOT_TESTED
    for crit in RENDER_DEPENDENT_CRITERIA:
        assert crit in results_by_crit
        assert results_by_crit[crit][0] == "NOT_TESTED"

    conn.close()


def test_apply_render_quality_policy_preserves_iframe_focus_indicator_finding(
    tmp_path: Path,
) -> None:
    """Iframe focus-visible finding on viewer shell is preserved with priority P3 per rubric."""
    db_file = tmp_path / "test_findings_clean.db"
    conn = init_db(db_file)
    scan_id = create_scan(conn, ["http://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "http://example.test/viewer")

    # Add a focus-visible finding on the iframe
    cr_id = add_check_result(conn, page_id, "focus-visible", "FAIL", criterion="2.4.7")
    finding_id = add_finding(
        conn,
        fingerprint="fp123",
        title="Focus indicator missing",
        check_result_id=cr_id,
        rule_id="focus-visible",
        wcag_criterion="2.4.7",
        selector="iframe.viewer",
        dom_snippet="<iframe src='/test.pdf'></iframe>",
    )

    assessment = RenderQualityAssessment(
        state=RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE,
        reasons=["embedded PDF"],
        has_embedded_pdf=True,
    )
    apply_render_quality_policy(conn, page_id, assessment)

    f_row = conn.execute(
        "SELECT priority, description FROM findings WHERE id = ?", (finding_id,)
    ).fetchone()
    assert f_row is not None
    assert f_row[0] == "P3"
    assert "per the rubric" in f_row[1]

    cr_row = conn.execute("SELECT result FROM check_results WHERE id = ?", (cr_id,)).fetchone()
    assert cr_row[0] == "FAIL"

    conn.close()


# --- Full Scan & Matrix Accounting on blank_pdf_viewer.html ---


def test_scan_blank_pdf_viewer_yields_iframe_focus_finding(
    render_fixture_server: int,
    tmp_path: Path,
) -> None:
    """Scanning blank_pdf_viewer.html produces an iframe focus indicator finding (P3 per rubric)."""
    url = f"http://127.0.0.1:{render_fixture_server}/blank_pdf_viewer.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "pdf_scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row

    # Verify iframe focus indicator defect is produced on the viewer shell with P3
    findings = conn.execute("SELECT * FROM findings WHERE quality_gate_passed = 1").fetchall()
    iframe_findings = [
        f for f in findings
        if f["rule_id"] == "focus-visible" or "iframe" in str(f["selector"]).lower()
    ]
    assert len(iframe_findings) >= 1
    assert any(f["priority"] == "P3" for f in iframe_findings)

    # Verify matrix outcomes: 2.4.7 is FAIL due to iframe focus defect
    matrix = build_matrix(conn, scan_res.scan_id)
    matrix_by_id = {m["criterion"]: m for m in matrix}

    assert matrix_by_id["2.4.7"]["audit_outcome"] == "FAIL"
    assert matrix_by_id["2.4.7"]["pages_executed"] >= 1

    # Text/layout rendering criteria remain NOT_TESTED for embedded PDF content
    for crit in (
        "1.4.3",
        "1.4.4",
        "1.4.10",
        "1.4.11",
        "1.4.12",
        "1.4.13",
        "2.4.11",
        "2.5.8",
    ):
        item = matrix_by_id[crit]
        assert item["audit_outcome"] == "NOT_TESTED", (
            f"Criterion {crit} has outcome {item['audit_outcome']}, expected NOT_TESTED"
        )
        assert "evaluated on 0 of 1 pages" in (item.get("sample_note") or item.get("notes"))
        note_str = item.get("sample_note") or item.get("notes")
        assert "1 of 1 sampled pages were embedded documents" in note_str

    # Verify report context notes & executive summary
    f_data = _finding_data(conn, scan_res.scan_id)
    context = _report_context(conn, scan_res.scan_id, f_data[0], f_data[1])
    assert context["embedded_documents_uninspectable_note"] == (
        "1 of 1 sampled pages were embedded documents that could not be inspected."
    )
    assert context["criterion_metrics"]["fail_count"] in (0, 4, 5)

    conn.close()


def test_blank_screenshot_replaced_with_note_in_evidence(tmp_path: Path) -> None:
    """Blank screenshots are replaced with 'Screenshot unavailable (blank render)'."""
    db_file = tmp_path / "test_ev_blank.db"
    conn = init_db(db_file)
    scan_id = create_scan(conn, ["http://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "http://example.test")

    # Generate a blank white 400x300 PNG file
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 400, "height": 300})
        page.set_content("<body style='background: white; margin: 0;'></body>")
        shot_path = tmp_path / "blank_crop.png"
        shot_path.write_bytes(page.screenshot())
        browser.close()

    cr_id = add_check_result(conn, page_id, "some-check", "FAIL", criterion="1.1.1")
    f_id = add_finding(
        conn,
        fingerprint="fp999",
        title="Sample issue",
        check_result_id=cr_id,
        wcag_criterion="1.1.1",
    )
    add_evidence(
        conn,
        evidence_type="screenshot",
        finding_id=f_id,
        page_id=page_id,
        file_path=str(shot_path),
    )

    ev_list, total_count = _load_evidence(conn, f_id, scan_id, str(tmp_path))
    assert total_count == 1
    assert len(ev_list) == 1
    assert ev_list[0]["evidence_type"] == "note"
    assert ev_list[0]["content"] == "Screenshot unavailable (blank render)"
    assert ev_list[0].get("data_uri") is None

    conn.close()
