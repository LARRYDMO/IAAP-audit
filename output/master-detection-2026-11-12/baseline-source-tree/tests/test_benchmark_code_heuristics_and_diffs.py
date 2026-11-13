"""Tests for WCAG code heuristics (line-height, lists, headings, lang) and benchmark diffs."""

import sqlite3
from unittest.mock import MagicMock

from a11y_audit.benchmark import (
    BenchmarkSummary,
    PageBenchmarkResult,
    compute_category_breakdown,
    format_category_changes,
    format_page_level_diffs,
)
from a11y_audit.checks.keyboard import _focus_state
from a11y_audit.checks.semantic import (
    check_line_height,
    check_page_language,
    check_pseudo_headings,
    check_pseudo_lists,
)
from a11y_audit.db.models import SCHEMA


def _init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO scans (id, status, urls) VALUES (1, 'completed', '[]')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.test')")
    conn.commit()
    return conn


def test_line_height_heuristic_fails_under_1_5():
    """line-height < 1.5 on running body text must emit FAIL under WCAG 1.4.12."""
    conn = _init_db()
    page = MagicMock()
    # Mock paragraph with 12px line-height on 16px font (ratio 0.75 < 1.5)
    page.evaluate.return_value = [
        {
            "selector": "p.tight",
            "ratio": 0.75,
            "fontSize": "16px",
            "lineHeight": "12px",
            "text": "Many people with cognitive disabilities have trouble tracking lines of text.",
            "html": "<p class='tight'>Many people with cognitive disabilities...</p>",
        }
    ]

    results = check_line_height(page, conn=conn, page_id=1)
    failures = [r for r in results if r["result"] == "FAIL"]
    assert len(failures) == 1
    f = failures[0]
    assert f["rule_id"] == "line-height"
    assert f["criterion"] == "1.4.12"
    assert "0.75" in f["detail"]["title"]
    assert "0.75" in f["detail"]["observed_condition"]


def test_line_height_heuristic_passes_above_1_5():
    """line-height >= 1.5 on running body text emits PASS."""
    conn = _init_db()
    page = MagicMock()
    page.evaluate.return_value = []  # No violating elements

    results = check_line_height(page, conn=conn, page_id=1)
    passes = [r for r in results if r["result"] == "PASS"]
    assert len(passes) == 1
    assert passes[0]["criterion"] == "1.4.12"


def test_pseudo_list_heuristic_detects_bullet_glyphs():
    """Bullet or numbered glyphs inside <p> or <div> not in <ul>/<ol> emit FAIL (WCAG 1.3.1)."""
    conn = _init_db()
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "main",
            "tag": "main",
            "matchCount": 4,
            "items": ["apple", "orange", "banana", "pear"],
            "html": "<main>* apple <br/> * orange <br/> * banana <br/> * pear</main>",
        }
    ]

    results = check_pseudo_lists(page, conn=conn, page_id=1)
    failures = [r for r in results if r["result"] == "FAIL"]
    assert len(failures) == 1
    f = failures[0]
    assert f["rule_id"] == "list"
    assert f["criterion"] == "1.3.1"
    assert "4 simulated list items" in f["detail"]["description"]


def test_pseudo_heading_heuristic_detects_bold_large_div_or_p():
    """Bold or large <p>/<div> acting visually as heading emits FAIL (WCAG 1.3.1)."""
    conn = _init_db()
    page = MagicMock()
    page.evaluate.return_value = [
        {
            "selector": "div.fake-heading",
            "tag": "div",
            "text": "Fake Heading",
            "fontSize": "24px",
            "fontWeight": "bold",
            "html": "<div class='fake-heading'>Fake Heading</div>",
        }
    ]

    results = check_pseudo_headings(page, conn=conn, page_id=1)
    failures = [r for r in results if r["result"] == "FAIL"]
    assert len(failures) == 1
    f = failures[0]
    assert f["rule_id"] == "p-as-heading"
    assert f["criterion"] == "1.3.1"
    assert "styled visually" in f["detail"]["description"]


def test_language_detection_page_and_parts_mismatch():
    """Language detection detects page-level mismatch (3.1.1) and passage mismatch (3.1.2)."""
    conn = _init_db()
    page = MagicMock()

    # <html> has lang="fr", but body content is English (>=80 words)
    english_body = (
        "This entire page has content written in the English language. "
        "Every single paragraph, section, article, and document block on this website "
        "is authored exclusively using standard English vocabulary and grammatical structure. "
        "Accessibility checkers need sufficient running prose to accurately evaluate "
        "natural language using statistical classifiers without producing false positives "
        "on isolated words or short brand names. "
        "Furthermore, comprehensive accessibility testing requires verifying that language "
        "attributes declared on the root HTML tag accurately match the actual linguistic "
        "content rendered to users."
    )
    page.evaluate.side_effect = [
        {"lang": "fr", "htmlSnippet": "<html lang='fr'>"},  # lang_info
        {"text": english_body, "wordCount": len(english_body.split())},  # body_text_info
        [],  # parts_candidates
    ]
    page.inner_text.return_value = english_body

    results = check_page_language(page, conn=conn, page_id=1)
    failures = [r for r in results if r["result"] == "FAIL"]
    assert len(failures) == 1
    f = failures[0]
    assert f["criterion"] == "3.1.1"
    assert "en" in f["detail"]["title"]
    assert "fr" in f["detail"]["title"]


def test_language_of_parts_detection_for_foreign_phrases():
    """Foreign language phrases without lang attribute emit review under SC 3.1.2."""
    conn = _init_db()
    page = MagicMock()

    page.evaluate.side_effect = [
        {"lang": "en", "htmlSnippet": "<html lang='en'>"},  # lang_info
        {"text": "Mother is speaking with the host.", "wordCount": 6},  # body_text_info
        [  # parts_candidates
            {
                "selector": "p",
                "declaredLang": "",
                "text": "Allons, Madame plaisante!",
                "wordCount": 3,
                "hasDevanagari": False,
                "htmlSnippet": '<p>"Allons, Madame plaisante!"</p>',
            }
        ],
    ]
    page.inner_text.return_value = "Mother is speaking with the host."

    results = check_page_language(page, conn=conn, page_id=1)
    parts_items = [
        r for r in results
        if r["criterion"] == "3.1.2" and r["result"] in {"NEEDS_REVIEW", "INCONCLUSIVE", "FAIL"}
    ]
    assert len(parts_items) == 1
    assert parts_items[0]["rule_id"] == "language-of-parts"
    assert "fr" in parts_items[0]["detail"]["title"]


def test_focus_outline_debug_dump():
    """_focus_state dumps computed outline and border values."""
    page = MagicMock()
    page.evaluate.return_value = {
        "selector": "button.not-visible-outline",
        "tag": "button",
        "visible": False,
        "obscured": False,
        "computed_styles": {
            "outlineStyle": "solid",
            "outlineWidth": "1px",
            "outlineColor": "rgb(0, 0, 0)",
            "borderStyle": "solid",
            "borderWidth": "1px",
            "borderColor": "rgb(0, 0, 0)",
        },
    }

    state = _focus_state(page)
    assert state["visible"] is False
    assert state["computed_styles"]["outlineStyle"] == "solid"
    assert state["computed_styles"]["outlineWidth"] == "1px"


def test_category_breakdown_and_comparison_formatting():
    """format_category_changes computes and formats per-category P and R changes."""
    before_p = PageBenchmarkResult(
        test_page="tests/p1.html",
        url="https://example.test/tests/p1.html",
        slug="p1",
        category="Headings",
        expected_criterion="1.3.1",
        expected_rules=["p-as-heading"],
        is_wcag_a_aa=True,
        status="missed",
        found_findings=[],
        is_tp=False,
        is_missed=True,
    )
    after_p = PageBenchmarkResult(
        test_page="tests/p1.html",
        url="https://example.test/tests/p1.html",
        slug="p1",
        category="Headings",
        expected_criterion="1.3.1",
        expected_rules=["p-as-heading"],
        is_wcag_a_aa=True,
        status="TP",
        found_findings=["p-as-heading (1.3.1)"],
        is_tp=True,
        is_missed=False,
    )

    before_summary = BenchmarkSummary(
        total_pages=1,
        true_positives=0,
        missed=1,
        unexpected=0,
        precision=0.0,
        recall=0.0,
        page_results=[before_p],
    )
    after_summary = BenchmarkSummary(
        total_pages=1,
        true_positives=1,
        missed=0,
        unexpected=0,
        precision=1.0,
        recall=1.0,
        page_results=[after_p],
    )

    cats = compute_category_breakdown(after_summary)
    assert "Headings" in cats
    assert cats["Headings"]["recall"] == 1.0

    table_text = format_category_changes(before_summary, after_summary)
    assert "Headings" in table_text
    assert "+100.0%" in table_text


def test_format_page_level_diffs_reports_changes():
    """format_page_level_diffs highlights pages with status changes vs baseline."""
    baseline = {
        "pages": {
            "tests/line-height.html": {
                "test_page": "tests/line-height.html",
                "slug": "line-height",
                "status": "missed",
                "is_missed": True,
            }
        }
    }
    curr_p = PageBenchmarkResult(
        test_page="tests/line-height.html",
        url="https://example.test/tests/line-height.html",
        slug="line-height",
        category="Typography",
        expected_criterion="1.4.12",
        expected_rules=["line-height"],
        is_wcag_a_aa=True,
        status="TP",
        found_findings=["line-height (1.4.12)"],
        is_tp=True,
        is_missed=False,
    )
    summary = BenchmarkSummary(
        total_pages=1,
        true_positives=1,
        missed=0,
        unexpected=0,
        precision=1.0,
        recall=1.0,
        page_results=[curr_p],
    )

    diff_output = format_page_level_diffs(baseline, summary)
    assert "line-height" in diff_output
    assert "RESOLVED (+1 TP)" in diff_output
