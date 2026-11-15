"""Tests verifying icon button inference, Playwright live verification, and selector escaping."""

from __future__ import annotations

import http.server
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit import safety
from a11y_audit.config import load_config
from a11y_audit.remediation.icon_inference import infer_icon_button_name
from a11y_audit.remediation.selectors import css_escape, generate_most_specific_selector
from a11y_audit.report.builder import format_check_detail_table
from a11y_audit.scan import run_scan

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()


class FixtureHttpHandler(http.server.SimpleHTTPRequestHandler):
    """Serve static HTML and PDF files from tests/fixtures/."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture(scope="module")
def fixture_server():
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


def test_icon_button_inference_signatures():
    """Test icon name inference for SVG path signatures and context."""
    # 1. Left arrow
    left_svg = '<svg><path d="M15.41 7.41L14 6l-6 6 6 6 1.41-1.41L10.83 12z"/></svg>'
    name, conf, reason = infer_icon_button_name(left_svg, selector="button.prev")
    assert name == "Previous"
    assert conf >= 0.85

    # 2. Right arrow
    right_svg = '<svg><path d="M10 6L8.59 7.41 13.17 12l-4.58 4.59L10 18l6-6z"/></svg>'
    name, conf, reason = infer_icon_button_name(right_svg, selector="button.next")
    assert name == "Next"
    assert conf >= 0.85

    # 3. Close icon
    close_svg = (
        '<svg><path d="M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 '
        '5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z"/></svg>'
    )
    name, conf, reason = infer_icon_button_name(close_svg, selector="button.close")
    assert name == "Close"

    # 4. Menu hamburger
    menu_svg = '<svg><path d="M3 18h18v-2H3v2zm0-5h18v-2H3v2zm0-7v2h18V6H3z"/></svg>'
    name, conf, reason = infer_icon_button_name(menu_svg, selector="button.menu")
    assert name == "Menu"

    # 5. Search magnifier
    search_svg = (
        '<svg><path d="M15.5 14h-.79l-.28-.27A6.471 6.471 0 0 0 16 9.5 6.5 6.5 0 1 0 '
        '9.5 16c1.61 0 3.09-.59 4.23-1.57l.27.28v.79l5 4.99L20.49 19l-4.99-5zm-6 0'
        'C7.01 14 5 11.99 5 9.5S7.01 5 9.5 5 14 7.01 14 9.5 11.99 14 9.5 14z"/></svg>'
    )
    name, conf, reason = infer_icon_button_name(search_svg, selector="button.search")
    assert name == "Search"


def test_css_escape_and_no_tailwind_chains():
    """Selectors must pass CSS parse check without unescaped Tailwind utility class chains."""
    # Test css_escape
    assert css_escape("foo-bar") == "foo-bar"
    assert css_escape("top-1/2") == "top-1\\/2"
    assert css_escape("bg-[#AC8A38]") == "bg-\\[\\#AC8A38\\]"

    # Test that Tailwind utility chains are avoided in favor of stable selectors
    snippet = (
        '<button class="absolute -left-10 top-1/2 -translate-y-1/2 z-30 '
        'bg-[#AC8A38] text-white p-2 rounded-full cursor-pointer" type="button"></button>'
    )
    sel, count = generate_most_specific_selector(dom_snippet=snippet, selector_hint="")
    # Must NOT emit unescaped class chain with / or [
    assert "/" not in sel
    assert "[" not in sel or 'type="button"' in sel
    assert not sel.startswith(".absolute")

    # In Playwright, verify selector is valid CSS syntax
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(f"<html><body>{snippet}</body></html>")
        # document.querySelector should not throw DOMException
        js_code = f"(() => {{ return Boolean(document.querySelector({json.dumps(sel)})); }})()"
        matched = page.evaluate(js_code)
        assert matched is True
        browser.close()


def test_button_fixture_gets_previous_next_and_verified(fixture_server: int, tmp_path: Path):
    """Button fixture must detect both buttons, infer Previous/Next, and achieve VERIFIED."""
    url = f"http://127.0.0.1:{fixture_server}/carousel_arrows.html"
    db_path = tmp_path / "button_scan.db"
    cfg = load_config()
    cfg.database_path = str(db_path)
    cfg.max_pages_per_site = 2

    run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=False,
    )

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        findings = conn.execute(
            """
            SELECT f.id, f.rule_id, f.selector, f.recommendation, f.remediation_verification
            FROM findings f
            WHERE f.rule_id = 'button-name'
            ORDER BY f.id
            """
        ).fetchall()

        assert len(findings) >= 2, f"Expected at least 2 button-name findings, got {len(findings)}"

        rec_texts = [f["recommendation"] for f in findings]
        has_previous = any("Previous" in rec for rec in rec_texts)
        has_next = any("Next" in rec for rec in rec_texts)
        assert has_previous, f"Expected 'Previous' in button recommendations: {rec_texts}"
        assert has_next, f"Expected 'Next' in button recommendations: {rec_texts}"

        # Verify both findings achieved VERIFIED status
        for f in findings:
            verif_raw = f["remediation_verification"]
            assert verif_raw, f"Finding {f['id']} missing remediation_verification"
            verif = json.loads(verif_raw)
            status = verif.get("verification_status")
            assert status == "VERIFIED", f"Finding {f['id']} failed verification: {verif}"
            assert verif.get("verified_by_rescan") is True
            assert "Before: FAIL, After: PASS" in verif.get("details", "")
            assert verif["verification_scope"] == "browser_snapshot_preview"
            assert verif["source_applied"] is False
    finally:
        conn.close()


def test_contrast_fixture_gets_verified(fixture_server: int, tmp_path: Path):
    """Contrast fixture must achieve VERIFIED with 0.1 ratio margin (>= 4.6)."""
    url = f"http://127.0.0.1:{fixture_server}/contrast_gold_link.html"
    db_path = tmp_path / "contrast_scan.db"
    cfg = load_config()
    cfg.database_path = str(db_path)
    cfg.max_pages_per_site = 2

    run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=False,
    )

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        findings = conn.execute(
            """
            SELECT f.id, f.rule_id, f.selector, f.recommendation, f.remediation_verification
            FROM findings f
            WHERE f.rule_id = 'color-contrast'
            ORDER BY f.id
            """
        ).fetchall()

        assert len(findings) >= 1, "Expected at least 1 color-contrast finding"

        for f in findings:
            verif_raw = f["remediation_verification"]
            assert verif_raw, f"Finding {f['id']} missing remediation_verification"
            verif = json.loads(verif_raw)
            status = verif.get("verification_status")
            assert status == "VERIFIED", f"Finding {f['id']} not verified: {verif}"
            assert verif.get("verified_by_rescan") is True
            assert verif["claimed_ratio"] == verif["recheck_ratio"]
            assert verif["recheck_ratio"] >= 4.6
            assert verif["verification_scope"] == "browser_snapshot_preview"
            assert verif["source_applied"] is False
    finally:
        conn.close()


def test_format_check_detail_table():
    """Raw check_detail JSON must parse into a concise labelled dictionary."""
    raw_json = json.dumps({
        "id": "button-name",
        "help": "Buttons must have discernible text",
        "impact": "critical",
        "nodes": [{
            "any": [{"message": "Element lacks visible inner text"}],
            "target": [".prev"],
        }],
    })
    table = format_check_detail_table(raw_json)
    assert table is not None
    assert table["Rule"] == "button-name"
    assert table["Requirement"] == "Buttons must have discernible text"
    assert table["Impact"] == "Critical"
    assert "visible inner text" in table["Failure Reason"]
    assert table["Target"] == ".prev"


def test_duplicate_titles_proposes_table(fixture_server: int, tmp_path: Path):
    """Duplicate titles check must propose '{h1 or title param} – {site name}' as a table."""
    urls = [f"http://127.0.0.1:{fixture_server}/duplicate_titles/dup{i}.html" for i in (1, 2, 3)]
    db_path = tmp_path / "dup_scan.db"
    cfg = load_config()
    cfg.database_path = str(db_path)
    cfg.max_pages_per_site = 5

    run_scan(
        urls,
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=False,
    )

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        scr = conn.execute(
            """
            SELECT scr.detail
            FROM scan_check_results scr
            WHERE scr.rule_id = 'unique-page-title'
            """
        ).fetchone()

        assert scr is not None, "Expected page-titles-unique scan check result"
        detail = json.loads(scr["detail"])
        assert "duplicate_title_proposals" in detail
        proposals = detail["duplicate_title_proposals"]
        assert len(proposals) == 3
        for prop in proposals:
            assert "–" in prop["proposed_title"]
            assert prop["current_title"] != prop["proposed_title"]
        assert "| Page URL | Current Title | Proposed Title |" in detail["description"]
    finally:
        conn.close()
