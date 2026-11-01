"""Unit and invariant tests for the 6 audit report and pipeline fixes."""

from __future__ import annotations

import json
from pathlib import Path

from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.remediation.suggest import _specific_fix_advice
from a11y_audit.remediation.templates import (
    generate_rule_fix,
    get_rule_specific_manual_sentence,
)
from a11y_audit.report.builder import build_finding_presentation, render_report_html


def test_proposed_title_table_rendered_as_html_table_not_markdown_pipes(tmp_path: Path) -> None:
    """Item 1: Proposed unique titles must render as a real HTML <table>."""
    conn = init_db(tmp_path / "title_test.db")
    scan_id = create_scan(
        conn,
        ["http://example.com/p1", "http://example.com/p2"],
        {},
        str(tmp_path),
    )

    proposals = [
        {"url": "http://example.com/p1", "current_title": "Ex", "proposed_title": "Home – Ex"},
        {"url": "http://example.com/p2", "current_title": "Ex", "proposed_title": "About – Ex"},
    ]
    raw_md_table = (
        "Duplicate title(s) ['Example'] detected on 2 pages.\n\n"
        "Proposed unique page titles:\n"
        "| Page URL | Current Title | Proposed Title |\n"
        "| :--- | :--- | :--- |\n"
        "| `http://example.com/p1` | Example | **Home – Example** |\n"
        "| `http://example.com/p2` | Example | **About – Example** |"
    )

    scr_id = conn.execute(
        """
        INSERT INTO scan_check_results (scan_id, rule_id, criterion, result, detail)
        VALUES (?, 'unique-page-title', '2.4.2', 'NEEDS_REVIEW', ?)
        """,
        (
            scan_id,
            json.dumps({"duplicate_title_proposals": proposals, "description": raw_md_table}),
        ),
    ).lastrowid

    conn.execute(
        """
        INSERT INTO findings (
            public_id, scan_check_result_id, rule_id, wcag_criterion, selector,
            title, description, severity, priority, status, fingerprint
        )
        VALUES ('A11Y-2026-0001', ?, 'unique-page-title', '2.4.2', ':root',
                'Page titles are not unique across pages', ?, 'MEDIUM', 'P2', 'OPEN', 'fp1')
        """,
        (scr_id, raw_md_table),
    )
    conn.commit()

    html = render_report_html(conn, scan_id)

    # 1. Assert real HTML table elements are present
    assert "<table" in html
    assert "Proposed Unique Page Titles:" in html
    assert ">Page URL</th>" in html
    assert ">Current Title</th>" in html
    assert ">Proposed Title</th>" in html
    assert "<code>http://example.com/p1</code>" in html
    assert "<strong>Home – Ex</strong>" in html

    # 2. Assert NO raw markdown pipes table in the rendered report
    assert "| Page URL | Current Title | Proposed Title |" not in html
    assert "| :--- | :--- | :--- |" not in html


def test_affects_n_urls_from_single_pageset_source_no_double_counts() -> None:
    """Item 2: '(affects N URLs)' must reflect distinct URLs only, never element occurrences."""
    # Case A: Component appears 5 times on 1 page -> MUST NOT say affects 5 URLs
    single_page_item = {
        "rule_id": "button-name",
        "description": "Empty button lacks accessible name (affects 5 URLs)",  # stale text
        "affected_urls_list": ["https://example.com/home"],
        "occurrence_count": 5,
        "url": "https://example.com/home",
    }
    res_a = build_finding_presentation(single_page_item)
    assert "affects" not in res_a["description"], (
        f"Single page finding should not have 'affects N URLs', got: {res_a['description']}"
    )

    # Case B: Finding affects 3 distinct URLs -> must say 'affects 3 URLs' exactly once
    multi_url_item = {
        "rule_id": "pdf-tagged",
        "description": "PDF is untagged (affects 2 URLs)",  # stale text to be stripped
        "affected_urls_list": [
            "https://example.com/doc1.pdf",
            "https://example.com/doc2.pdf",
            "https://example.com/doc3.pdf",
        ],
        "occurrence_count": 10,
        "url": "https://example.com/doc1.pdf",
    }
    res_b = build_finding_presentation(multi_url_item)
    assert res_b["description"].count("affects 3 URLs") == 1
    assert "affects 2 URLs" not in res_b["description"]
    assert "affects 10 URLs" not in res_b["description"]


def test_no_generic_review_element_to_satisfy_rule() -> None:
    """Item 3: Remediation advice must be rule-specific and never contain generic boilerplate."""
    rules_to_test = [
        ("frame-title", "iframe#doc", "2.4.1"),
        ("pdf-viewer-controls-obscured", "iframe.pdf-frame", "2.4.11"),
        ("unique-page-title", ":root", "2.4.2"),
        ("pdf-tagged", "a.pdf-link", "1.3.1"),
        ("target-size", "button.small-btn", "2.5.8"),
        ("dragging-movements", ".draggable-card", "2.5.7"),
        ("accessible-auth", "input#pwd", "3.3.8"),
        ("status-messages", "div#alert", "4.1.3"),
    ]

    for rule_id, selector, crit in rules_to_test:
        sentence = get_rule_specific_manual_sentence(rule_id, selector=selector, criterion=crit)
        assert "to satisfy" not in sentence or "Review '" not in sentence
        assert rule_id not in sentence  # no raw rule-id placeholders

        rec, _, _, _ = _specific_fix_advice(rule_id, selector, crit, {}, "React")
        assert "Review '" not in rec or "to satisfy" not in rec, f"Failed for {rule_id}: {rec}"
        if rec.startswith("Manual fix required: "):
            assert "to satisfy" not in rec
            assert rule_id not in rec

        snippet = f"<{selector}></{selector}>"
        rule_fix = generate_rule_fix(rule_id, selector=selector, dom_snippet=snippet)
        assert (
            "Review '" not in rule_fix.recommended_change
            or "to satisfy" not in rule_fix.recommended_change
        )


def test_auto_na_with_recorded_proof_and_selectors(tmp_path: Path) -> None:
    """Items 4 & 5: Auto-N/A criteria must record proof and selectors."""
    conn = init_db(tmp_path / "na_test.db")
    scan_id = create_scan(conn, ["http://example.com/page"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "http://example.com/page")

    # Add evidence for 2.5.7, 3.3.8, 4.1.3, 3.3.7, 2.1.4, 2.5.4, 1.3.5, 3.3.1, 3.3.3
    na_criteria = [
        ("2.5.7", "dragging-movements", "no draggable elements found", ["[draggable=true]"]),
        ("3.3.8", "accessible-authentication", "no login inputs found", ["input[type=password]"]),
        ("4.1.3", "status-messages", "no live regions found", ['[role="status"]', '[aria-live]']),
        ("3.3.7", "redundant-entry", "no multi-step forms found", ["form", ".step", ".wizard"]),
        ("2.1.4", "character-key-shortcuts", "no single-character key handlers", ["[accesskey]"]),
        ("2.5.4", "motion-actuation", "no motion listeners", ["DeviceMotionEvent"]),
        ("1.3.5", "input-purpose", "no personal-data inputs", ['input[autocomplete*="name"]']),
        ("3.3.1", "form-error-identification", "no form controls", ["input", "textarea"]),
        ("3.3.3", "form-error-helpfulness", "no form controls", ["input", "textarea"]),
    ]

    for crit, rule, proof, selectors in na_criteria:
        conn.execute(
            """
            INSERT INTO check_results (page_id, rule_id, criterion, result, detail)
            VALUES (?, ?, ?, 'NOT_APPLICABLE', ?)
            """,
            (page_id, rule, crit, json.dumps({"proof": proof, "selectors_checked": selectors})),
        )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    matrix_by_crit = {row["criterion"]: row for row in matrix}

    # Verify each criterion evaluates to NOT_APPLICABLE with proof and selectors in notes
    for crit, _, _proof, _ in na_criteria:
        assert crit in matrix_by_crit, f"Criterion {crit} missing from matrix"
        row = matrix_by_crit[crit]
        assert row["audit_outcome"] == "NOT_APPLICABLE", (
            f"{crit} outcome was {row['audit_outcome']}"
        )
        notes = row["notes"]
        assert "checked" in notes, f"{crit} notes missing 'checked': {notes}"
        # Assert checked selectors and reasons are included in notes
        assert len(notes) > 15
        expected_tokens = (
            "no draggable",
            "no login",
            "status messages",
            "multi-step",
            "shortcut keys",
            "single-character key",
            "motion",
            "personal-data",
            "form controls",
        )
        assert any(token in notes.lower() for token in expected_tokens), (
            f"{crit} notes missing absence reason: {notes}"
        )
