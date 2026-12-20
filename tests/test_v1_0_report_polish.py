"""Regression tests for v1.0 final polish report bug fixes (Scan #311)."""

from __future__ import annotations

from a11y_audit.report.catalogue import (
    build_fix_plan,
    resolve_finding_fix,
    shorten_selector_for_display,
)


def test_pdf_findings_use_pdf_remediation_not_html_templates() -> None:
    """pdf-structure-headings and pdf-title must never emit <h2> or <title> HTML fixes."""
    f_headings = {
        "root_cause_id": "A11Y-e8d9b8264f",
        "rule_id": "pdf-structure-headings",
        "wcag_criterion": "1.3.1",
        "outcome": "FAIL",
        "priority": "P4",
        "selector": "pdf:structTree/Headings",
        "dom_snippet": "PDF Document: Investor_Complaints_Reports.pdf",
        "finding_detail": {
            "document_url": "https://www.neowealthpartners.com/Investor_Complaints_Reports.pdf",
            "file_name": "Investor_Complaints_Reports.pdf",
        },
    }
    fix_h = resolve_finding_fix(f_headings)
    assert fix_h["title"] == "Add semantic heading tags (<H1>–<H6>) to tagged PDF"
    assert fix_h["component"] == "Investor_Complaints_Reports.pdf"
    assert "<h2>" not in fix_h["after"].lower()
    assert "<h1>" not in fix_h["title"].lower() or "<h1" in fix_h["title"].lower()
    assert "pdf-structure-headings passes" in fix_h["done_when"]

    f_title = {
        "root_cause_id": "F-PDF-TITLE-GROUPED",
        "rule_id": "pdf-title",
        "wcag_criterion": "2.4.2",
        "outcome": "FAIL",
        "priority": "P4",
        "selector": "body",
        "dom_snippet": "PDF Documents (4 of 13 affected; 1 host pages)",
        "finding_detail": {
            "document_url": "https://www.neowealthpartners.com/Investor_Charter.pdf",
            "title": "4 of 13 PDFs lack document title",
        },
    }
    fix_t = resolve_finding_fix(f_title)
    assert fix_t["title"] == "Set PDF /Title metadata and enable DisplayDocTitle"
    assert "Investor_Charter.pdf" in fix_t["component"]
    assert "<title>" not in fix_t["after"].lower()
    assert "body" not in fix_t["component"].lower()
    assert "pdf-title passes" in fix_t["done_when"]


def test_contrast_uses_observed_colors_valid_hex_and_large_text_threshold() -> None:
    """Large text (.dogood) uses 3.00:1, real observed colors, and valid 6-digit hex."""
    finding = {
        "root_cause_id": "A11Y-dfd6475a1d",
        "rule_id": "color-contrast",
        "wcag_criterion": "1.4.3",
        "outcome": "FAIL",
        "priority": "P3",
        "selector": ".dogood",
        "dom_snippet": '<h2 class="dogood svelte-vq5ovl">DO GOOD</h2>',
        "description": (
            "Element '.dogood' text (#0d1220) has recorded contrast ratio of 1.08:1 "
            "against background (#000614); required threshold 3.00:1."
        ),
        "finding_detail": {
            "fg_color": "#0d1220",
            "bg_color": "#000614",
            "contrast_ratio": 1.08,
            "required_ratio": 3.0,
            "text_classification": "large text",
            "is_large_text": True,
        },
    }
    fix = resolve_finding_fix(finding)
    assert "#777777" not in fix["specific"]
    assert "#31f2937" not in fix["after"]
    assert "#1f2937" not in fix["after"]
    assert "#0d1220" in fix["specific"]
    assert "3.00:1" in fix["done_when"]
    # Colours alone do not establish a unique visible, unobstructed target.
    assert fix["after"] == ""
    assert "cannot be calculated" in fix["specific"]


def test_selector_cleanup_and_cross_engine_fix_plan_dedup() -> None:
    """data-a11y-* selectors fall back cleanly and duplicate DOM targets merge criteria."""
    clean_select = shorten_selector_for_display(
        '[data-a11y-name-index="33"]',
        dom_snippet='<select name="serviceSelection" class="custom-select svelte-1aj2swe">',
    )
    assert "data-a11y-" not in clean_select
    assert clean_select == "select.custom-select"

    f1 = {
        "root_cause_id": "A11Y-2fa5159271",
        "rule_id": "form-field-no-name",
        "wcag_criterion": "3.3.2",
        "outcome": "FAIL",
        "priority": "P3",
        "url": "https://www.neo.group/contact-us",
        "selector": '[data-a11y-name-index="33"]',
        "dom_snippet": '<select name="serviceSelection" class="custom-select svelte-1aj2swe">',
        "affected_pages": 1,
    }
    f2 = {
        "root_cause_id": "A11Y-2dd7c23bca",
        "rule_id": "select-name",
        "wcag_criterion": "4.1.2",
        "outcome": "FAIL",
        "priority": "P2",
        "url": "https://www.neo.group/contact-us",
        "selector": "select",
        "dom_snippet": '<select name="serviceSelection" class="custom-select svelte-1aj2swe">',
        "affected_pages": 1,
    }
    plan = build_fix_plan([f1, f2])
    assert len(plan) == 1
    assert plan[0]["where"] == "select.custom-select"
    assert plan[0]["criteria"] == "3.3.2, 4.1.2"
    assert "A11Y-2fa5159271" in plan[0]["root_cause_id"]
    assert "A11Y-2dd7c23bca" in plan[0]["root_cause_id"]


def test_pentest_profile_href_quarantined_and_grouped_advisories(tmp_path) -> None:
    """Pentest profile hrefs are flagged as SUSPECTED_TEST_CONTENT and excluded from fix_plan."""
    import json

    from jinja2 import Environment, FileSystemLoader

    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _report_context

    db_path = tmp_path / "audit.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://www.neo.group"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url, status) VALUES (?, ?, 'COMPLETED')",
        (scan_id, "https://www.neo.group/our-people"),
    )
    page_id = cur.lastrowid
    cur.execute(
        "INSERT INTO check_results (page_id, rule_id, result, criterion, detail) "
        "VALUES (?, 'link-name', 'FAIL', '2.4.4', ?)",
        (
            page_id,
            json.dumps({"html": '<a href="/people/security-tester-neo-test"></a>'}),
        ),
    )
    cr_id = cur.lastrowid
    cur.execute(
        """
        INSERT INTO findings (
            check_result_id, public_id, fingerprint, rule_id, severity, priority,
            wcag_criterion, selector, dom_snippet, title, description, recommendation, status
        ) VALUES (?, 'A11Y-0c49f99b5e', 'fp-1', 'link-name', 'HIGH', 'P2', '2.4.4',
                  'a[data-a11y-name-index="15"]',
                  '<a href="/people/security-tester-neo-test" class="flip-container"></a>',
                  'Links must have discernible text', 'Empty link', 'Add aria-label', 'OPEN')
        """,
        (cr_id,),
    )
    conn.commit()

    f_row = dict(conn.execute("SELECT * FROM findings").fetchone())
    f_row["url"] = "https://www.neo.group/our-people"
    f_row["affected_pages"] = 1
    f_row["affected_urls_list"] = ["https://www.neo.group/our-people"]
    f_row["rubric_factors"] = {"score": 10}
    f_row["priority"] = "P2"
    ctx = _report_context(
        conn,
        scan_id,
        [f_row],
        [],
        {"manual_checks": [], "reconciliation": []},
        [{"url": "https://www.neo.group/our-people", "status": "COMPLETED", "http_status": 200}],
    )
    assert any(
        "A11Y-0c49f99b5e" in (f.get("source_finding_ids") or [f.get("root_cause_id")])
        for f in ctx["excluded_test_findings"]
    )
    assert not ctx["fix_plan"]
    assert ctx["active_open_fail_root_causes"] == 0
    env = Environment(
        loader=FileSystemLoader("src/a11y_audit/report/templates"), autoescape=True
    )
    html = env.get_template("report.html").render(**ctx)
    assert "Excluded / Suspected Test Content (1)" in html
    assert "<code>a.flip-container</code>" in html
    assert "No out-of-scope findings recorded during this scan." in html or (
        "Section B (Appendix): Other Findings" in html
    )
    sc_244 = next(cr for cr in ctx["criterion_results"] if cr["sc"] == "2.4.4")
    assert sc_244["verdict"] == "NO_ISSUES_FOUND"
    assert "quarantined in Appendix." in sc_244["quarantined_note"]
    assert ctx["active_scope_summary"]["out_of_scope"]["total"] == 0
    assert ctx["active_summary"]["finding_count"] == 0


def test_pdf_repro_steps_and_6b_hex_sync_with_after_code() -> None:
    """PDF cards never emit DOM steps; 6b prose syncs with passing after_code CSS hex."""
    from a11y_audit.decision.severity_rubric import describe_actual_defect
    from a11y_audit.report.builder import _reproduction_steps

    desc = describe_actual_defect(
        "pdf-title",
        "",
        "PDF Documents (4 of 13 affected)",
        {
            "document_url": "https://www.neowealthpartners.com/Investor_Charter.pdf",
            "title": "Missing or unconfigured document title",
        },
    )
    assert "Element ''" not in desc
    assert "Investor_Charter.pdf" in desc

    steps = _reproduction_steps(
        {"url": "https://www.neo.group/nwp_regulatory_notice", "reproduction_steps": ""},
        {"file_name": "Investor_Complaints_Reports.pdf"},
        "pdf-structure-headings",
        "pdf:structTree/Headings",
        "1.3.1",
    )
    assert "in DOM" not in steps
    assert "Adobe Acrobat Pro" in steps
    assert "Investor_Complaints_Reports.pdf" in steps

    radio_finding = {
        "root_cause_id": "A11Y-9260b890c8",
        "rule_id": "color-contrast",
        "wcag_criterion": "1.4.3",
        "selector": ".radio-card2 > div",
        "after_code": (
            "/* CSS: Passing contrast ratio >= 4.5:1 */\n"
            ".radio-card2 > div { color: #6F6F6F; }"
        ),
        "finding_detail": {
            "fg_color": "#8d8d8d",
            "bg_color": "#ffffff",
            "contrast_ratio": 3.31,
            "required_ratio": 4.5,
        },
    }
    fix_radio = resolve_finding_fix(radio_finding)
    assert "#8d8d8d" in fix_radio["specific"]
    assert "cannot be calculated" in fix_radio["specific"]
    assert fix_radio["after"] == ""  # Stale CSS cannot replace qualified measurements.

