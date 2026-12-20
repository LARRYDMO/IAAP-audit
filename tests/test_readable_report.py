"""Contracts for the plain report, shared by HTML and printable PDF exports."""

from __future__ import annotations

import json
import re

import pytest

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import render_report_html
from a11y_audit.report.readable import readable_report_sections
from a11y_audit.server.vpat_exporter import export_vpat_docx_bytes, export_vpat_html


@pytest.mark.parametrize(("level", "count"), [("AA", 55), ("AAA", 86)])
def test_default_report_separates_rule_location_fix_and_full_inventory(tmp_path, level, count):
    """Action cards stay concise without dropping untested criteria or source evidence."""
    with init_db(tmp_path / "audit.db") as conn:
        scan = repo.create_scan(
            conn, ["https://public.example/"], {"wcag_level": level}, str(tmp_path)
        )
        page = repo.create_page(conn, scan, "https://public.example/contact")
        conn.execute("UPDATE scans SET created_at='2026-12-17 15:11:54' WHERE id=?", (scan,))
        # The report refreshes saved image descriptions. Exercise escaping on retained HTML.
        source = '<img id="location" data-proof="<script>unsafe()</script>">'
        check = repo.add_check_result(
            conn, page_id=page, rule_id="image-alt", criterion="1.1.1", result="FAIL",
            detail=json.dumps({"selector": "img#location", "html": source}),
        )
        repo.add_finding(
            conn, check_result_id=check, fingerprint="missing-alt", wcag_criterion="1.1.1",
            selector="img#location", dom_snippet=source,
            title="Office map needs an alternative", description="<script>unsafe()</script>",
            recommendation="Describe the office location and accessible entrance in text.",
        )
        if level == "AAA":
            repo.add_check_result(
                conn,
                page_id=page,
                rule_id="focus-visible",
                criterion="2.4.7",
                result="NEEDS_REVIEW",
                detail=json.dumps({
                    "selector": "#contact-link",
                    "description": "The focus indicator requires contextual verification.",
                }),
            )
        rendered = render_report_html(conn, scan)
        assert f"{count} success criteria" in rendered
        assert f"WCAG 2.2 {level} Accessibility Report" in rendered
        assert "2026-12-17 15:11:54" in rendered
        for label in (
            "What the WCAG rule says", "Where it is missing", "What we found",
            "What needs to be done", "How to verify the repair", "WCAG coverage &amp; follow-up",
        ):
            assert label in rendered
        assert "https://public.example/contact" in rendered
        assert "&lt;script&gt;unsafe()&lt;/script&gt;" in rendered
        assert "<script>unsafe()" not in rendered
        assert re.search(
            r'data-proof=(?:&#34;|&quot;|")&lt;script&gt;unsafe\(\)&lt;/script&gt;', rendered
        )
        assert len(re.findall(r'<article[^>]+aria-labelledby="finding-', rendered)) == 1
        assert rendered.count('class="criterion-card"') == (2 if level == "AAA" else 1)
        # Exactly one coverage row for every criterion, including the untested ones.
        assert len(re.findall(r"<tr><td>\d\.\d\.\d{1,2}</td>", rendered)) == count
        assert "NOT_TESTED means no valid evaluation was completed" in rendered
        assert "details.technical{display:none}" in rendered
        if level == "AAA":
            assert "Level AAA" in rendered and "2.4.13" in rendered
            assert "outside this A/AA audit" not in rendered
            assert "SC 2.4.7" in rendered and "SC 2.4.13" in rendered
            assert "separately evaluate the contrast and area" in rendered
        technical = render_report_html(conn, scan, report_detail="technical")
        assert f"{count}-Criterion Verdict Grid" in technical


def test_presentation_deduplicates_cards_and_rebuilds_after_review_decisions():
    """A removed finding never leaks back through a stale criterion association."""
    finding = {"root_cause_id": "A11Y-1", "url": "https://public.example/"}
    criteria = [
        {"sc": "1.1.1", "level": "A", "verdict": "NOT_MET", "findings": [finding]},
        {"sc": "1.4.6", "level": "AAA", "verdict": "NOT_MET", "findings": [finding]},
    ]
    view = readable_report_sections(criteria, [finding])
    assert sum(len(row["findings"]) for group in view["levels"] for row in group["actions"]) == 1
    assert not view["additional_findings"]
    reviewed = readable_report_sections(criteria, [])
    assert all(not row["findings"] for group in reviewed["levels"] for row in group["actions"])


def test_merged_targets_retain_each_distinct_recorded_threshold():
    finding = {
        "root_cause_id": "A11Y-contrast", "occurrences": [
            {"page_url": "https://public.example/", "selector": "#normal", "detail": {
                "observed_condition": "Measured 4.95:1", "expected_condition": "At least 7:1",
            }},
            {"page_url": "https://public.example/", "selector": "#large", "detail": {
                "observed_condition": "Measured 3.54:1", "expected_condition": "At least 4.5:1",
            }},
        ],
    }
    rows = readable_report_sections([], [finding])["targets"]["A11Y-contrast"]
    assert [(r["selector"], r["observed"], r["expected"]) for r in rows] == [
        ("#normal", "Measured 4.95:1", "At least 7:1"),
        ("#large", "Measured 3.54:1", "At least 4.5:1"),
    ]


def test_word_and_html_tables_retain_aaa_without_invented_regulatory_mappings():
    """An AAA export must not silently discard Level AAA or trust observed HTML."""
    import io

    from docx import Document

    context = {
        "wcag_level": "AAA",
        "scan": {"urls": "https://public.example/"},
        "branding": {"organization_name": "<script>unsafe()</script>"},
        "criterion_results": [{
            "sc": "2.4.13", "title": "Focus Appearance", "level": "AAA",
            "verdict": "NOT_TESTED", "verdict_meaning": "<img src=x onerror=unsafe()>",
        }],
    }
    html = export_vpat_html(context)
    assert "Table 3: Success Criteria, Level AAA" in html
    assert "2.4.13 Focus Appearance" in html
    assert "Not Evaluated" in html
    assert "<script>" not in html and "<img src=x" not in html
    doc = Document(io.BytesIO(export_vpat_docx_bytes(context)))
    assert len(doc.tables) == 3
    assert "2.4.13" in doc.tables[2].rows[1].cells[0].text
    assert "EN 9.2.4.13" not in doc.tables[2].rows[1].cells[0].text
    assert "https://public.example/" in "\n".join(p.text for p in doc.paragraphs)


def _contract_report_context(conn, scan):
    """Use the same canonical records as render_report_html, without browser/AI work."""
    from a11y_audit.report.builder import _finding_data, _report_context

    findings, inconclusive, likely_fps, manual_reviews = _finding_data(conn, scan)
    return _report_context(
        conn,
        scan,
        findings,
        inconclusive,
        likely_false_positives=likely_fps,
        manual_reviews=manual_reviews,
    )


def _contract_execution(conn, scan, page, url, *, http_status=200):
    """Persist completed transport evidence, independently of check outcomes."""
    from a11y_audit.crawler.execution import (
        begin_page_execution,
        mark_execution_stage,
        record_page_execution,
    )

    failed = http_status >= 400
    observed = begin_page_execution(
        scan,
        page,
        url,
        mode="deterministic",
        required_stages=["checks"],
    )
    observed.update(
        status="error" if failed else "completed",
        loaded=True,
        render_quality="OK",
        http_status=http_status,
        body_length=33 if failed else 500,
        page_state="FAILED" if failed else "OK",
        state_reason="HTTP 500 prevents evaluation; restore access and retry." if failed else "",
    )
    if not failed:
        mark_execution_stage(observed, "checks")
    record_page_execution(conn, scan, page, observed)
    conn.execute(
        "UPDATE pages SET status=?,render_quality='OK' WHERE id=?",
        ("error" if failed else "completed", page),
    )
    conn.commit()


def test_readable_failed_transport_retains_reason_without_inventing_pass(tmp_path):
    """A visible HTTP failure must retain its URL/reason and add no PASS check."""
    from a11y_audit.report.builder import _render_report_context

    good_url, failed_url = "https://public.example/ok", "https://public.example/unavailable"
    with init_db(tmp_path / "transport.db") as conn:
        scan = repo.create_scan(conn, [good_url, failed_url], {}, str(tmp_path))
        good_page = repo.create_page(conn, scan, good_url)
        failed_page = repo.create_page(conn, scan, failed_url)
        _contract_execution(conn, scan, good_page, good_url)
        _contract_execution(conn, scan, failed_page, failed_url, http_status=500)
        repo.add_check_result(
            conn,
            page_id=good_page,
            rule_id="landmark-one-main",
            criterion="1.3.1",
            result="PASS",
            detail=json.dumps({"description": "Main landmark observed"}),
        )
        context = _contract_report_context(conn, scan)
        assert context["metrics"]["pass_count"] == 1
        assert context["page_execution_summary"]["fully_audited"] == 1
        assert context["page_execution_summary"]["failed"] == 1
        assert not conn.execute(
            "SELECT 1 FROM check_results WHERE page_id=?",
            (failed_page,),
        ).fetchone()
        failed_record = next(row for row in context["page_summary"] if row["url"] == failed_url)
        assert failed_record["status"] == "FAILED" and failed_record["http_status"] == 500
        rendered = _render_report_context(context)
        summary = re.search(
            r'<section aria-labelledby="summary">(.*?)</section>',
            rendered,
            re.DOTALL,
        ).group(1)
        # Failure details remain in the main printable summary, outside collapsed logs.
        for fact in (
            "Pages that could not be evaluated",
            failed_url,
            "HTTP 500",
            failed_record["reason"],
            "2-page sample audit",
            "not a site-wide assessment",
        ):
            assert fact in summary
        assert "<details" not in summary
        assert context["metrics"]["pass_count"] == 1


def test_readable_actual_advice_history_and_grouped_errors_do_not_override_failure(tmp_path):
    """Keep each occurrence's advice/error and recorded review without changing FAIL."""
    from a11y_audit.ai.advisories import record_advisory, review_advisory
    from a11y_audit.ai.manual_review import log_human_decision
    from a11y_audit.report.builder import _render_report_context

    with init_db(tmp_path / "advice.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        _contract_execution(conn, scan, page, "https://public.example/")
        failed_check = repo.add_check_result(
            conn,
            page_id=page,
            rule_id="image-alt",
            criterion="1.1.1",
            result="FAIL",
            detail=json.dumps({"selector": "img#map", "html": '<img id="map" src="map.png">'}),
        )
        finding = repo.add_finding(
            conn,
            check_result_id=failed_check,
            rule_id="image-alt",
            selector="img#map",
            fingerprint="map-without-alternative",
            public_id="SOURCE-IMG-1",
            wcag_criterion="1.1.1",
            title="Office map has no accessible alternative",
            description="The office map is exposed without a text alternative.",
            recommendation="Describe the actual map purpose and accessible route in text.",
        )
        evidence = repo.add_evidence(
            conn,
            "dom",
            finding_id=finding,
            content='<img id="map" src="map.png">',
        )
        advisory = record_advisory(
            conn,
            finding,
            kind="triage",
            evidence_ids=[evidence],
            model="recorded-model",
            suggestion={"verdict": "likely_false_positive", "reason": "<script>advice()</script>"},
        )
        review_advisory(
            conn,
            advisory,
            "ACCEPTED",
            reviewer="Evidence-bound reviewer",
            reason="Inspected the recorded pixels; this accepts advice only.",
        )
        cases = [
            {
                "selector": "img#ornament",
                "ai_classification": "decorative",
                "ai_reason": "Ornament repeats nearby heading text.",
                "ai_status": "COMPLETED",
                "pixels_captured": True,
                "capture_method": "element",
            },
            {
                "selector": "img#diagram",
                "ai_classification": "informative",
                "ai_reason": "Diagram explains the route to the office.",
                "ai_status": "COMPLETED",
                "pixels_captured": True,
                "capture_method": "viewport",
            },
            {
                "selector": "img#timed-out",
                "ai_status": "ERROR",
                "pixels_captured": False,
                "capture_failure_reason": "Image capture timed out.",
                "ai_error": {"type": "timeout", "reason": "Recorded third occurrence timeout."},
            },
            {
                "selector": "img#blocked",
                "ai_status": "BLOCKED",
                "pixels_captured": False,
                "ai_classification": "decorative",
                "ai_reason": "STALE blocked classification",
                "capture_failure_reason": "No usable pixels supplied.",
            },
        ]
        review_checks = []
        for case in cases:
            review_checks.append(
                repo.add_check_result(
                    conn,
                    page_id=page,
                    rule_id="alt-text-quality",
                    criterion="1.1.1",
                    result="NEEDS_REVIEW",
                    detail=json.dumps(
                        {
                            "description": "Image purpose requires contextual verification.",
                            **case,
                        }
                    ),
                )
            )
        log_human_decision(
            conn,
            review_id=str(review_checks[0]),
            decision="ACCEPT",
            reviewer="Unbound legacy reviewer",
            notes="This old record has no evidence binding.",
        )
        context = _contract_report_context(conn, scan)
        assert context["ai_advisories"]["generated"] == 1
        assert context["ai_advisories"]["review_decisions"] == 1
        assert context["ai_advisories"]["state_counts"] == {"ACCEPTED": 1}
        assert not context["likely_false_positives"]
        canonical = next(row for row in context["findings"] if row["rule_id"] == "image-alt")
        assert canonical["outcome"] == "FAIL" and canonical["finding_status"] == "OPEN"
        # A stale compatibility field must not overrule the canonical detector outcome.
        canonical["status"] = "NEEDS_REVIEW"
        rendered = _render_report_context(context)
        article = re.search(
            rf'<article[^>]+aria-labelledby="finding-{re.escape(canonical["root_cause_id"])}"[^>]*>',
            rendered,
        ).group(0)
        assert "review-finding" not in article
        for fact in (
            "4 instance(s) grouped",
            "img#ornament",
            "img#diagram",
            "img#timed-out",
            "img#blocked",
            "Ornament repeats nearby heading text.",
            "Diagram explains the route to the office.",
            "Recorded third occurrence timeout.",
            "AI state: BLOCKED",
            "Evidence-bound reviewer",
            "Inspected the recorded pixels; this accepts advice only.",
        ):
            assert fact in rendered
        assert "Source finding records:" in rendered and "SOURCE-IMG-1" in rendered
        assert "STALE blocked classification" not in rendered
        assert "Unbound legacy reviewer" not in rendered and "Auditor ACCEPT" not in rendered
        assert "&lt;script&gt;advice()&lt;/script&gt;" in rendered
        assert "<script>advice()" not in rendered
        # The criterion has a FAIL root, but its separate recorded AI error remains printable.
        visible = re.sub(r"<details\b[^>]*>.*?</details>", "", rendered, flags=re.DOTALL)
        assert "Recorded third occurrence timeout." in visible
        assert len(re.findall(r'<article[^>]+aria-labelledby="finding-', rendered)) == 1
        assert canonical["outcome"] == "FAIL" and canonical["finding_status"] == "OPEN"


def test_readable_technical_accounting_is_retained_in_html_and_hidden_when_printing(tmp_path):
    """Check the real print CSS while keeping source counts and all AAA inventory rows."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.report.builder import _render_report_context

    with init_db(tmp_path / "accounting.db") as conn:
        scan = repo.create_scan(
            conn,
            ["https://public.example/"],
            {"wcag_level": "AAA"},
            str(tmp_path),
        )
        page_id = repo.create_page(conn, scan, "https://public.example/")
        _contract_execution(conn, scan, page_id, "https://public.example/")
        for result, rule, criterion in [
            ("PASS", "landmark-one-main", "1.3.1"),
            ("FAIL", "button-name", "4.1.2"),
            ("NEEDS_REVIEW", "contextual-contrast", "1.4.3"),
            ("ERROR", "keyboard-trap", "2.1.2"),
            ("SKIPPED", "focus-visible", "2.4.7"),
            ("NOT_APPLICABLE", "video-captions", "1.2.2"),
        ]:
            check = repo.add_check_result(
                conn,
                page_id=page_id,
                rule_id=rule,
                criterion=criterion,
                result=result,
                detail=json.dumps(
                    {"description": f"Recorded {result} outcome", "selector": "#submit"}
                ),
            )
            if result == "FAIL":
                repo.add_finding(
                    conn,
                    check_result_id=check,
                    rule_id=rule,
                    wcag_criterion=criterion,
                    selector="#submit",
                    fingerprint="empty-submit-control",
                    title="Submit control has no accessible name",
                    description="The recorded submit control is exposed without a name.",
                    recommendation=(
                        "Use the actual visible submit action as the control's accessible name."
                    ),
                )
        context = _contract_report_context(conn, scan)
        assert context["metrics"]["evaluated_check_denominator"] == 4
        assert (
            context["metrics"]["pass_rate_formula"] == "PASS / (PASS + FAIL + NEEDS_REVIEW + ERROR)"
        )
        rendered = _render_report_context(context)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            try:
                page = browser.new_page()
                page.set_content(rendered)
                technical = page.locator("details.technical")
                assert technical.count() > 0
                technical.evaluate_all("nodes => nodes.forEach(node => node.open = true)")
                technical_text = technical.all_text_contents()
                retained_text = " ".join(technical_text)
                for fact in (
                    "Automated PASS outcomes: 1",
                    "FAIL: 1",
                    "NEEDS_REVIEW: 1",
                    "ERROR: 1",
                    "SKIPPED: 1",
                    "NOT_APPLICABLE: 1",
                    context["metrics"]["pass_rate_formula"],
                    "Tool Capability:",
                    "Execution on Sample:",
                    "Sample Outcomes:",
                ):
                    assert fact in retained_text
                page.emulate_media(media="print")
                empty_documents = page.locator("section.document-empty")
                assert empty_documents.count() == 1
                assert empty_documents.evaluate(
                    "node => getComputedStyle(node).breakInside"
                ) == "avoid"
                assert technical.evaluate_all(
                    "nodes => nodes.every(node => getComputedStyle(node).display === 'none')"
                )
                assert page.locator("article.finding").count() == 1
                assert page.locator("article.finding").is_visible()
                assert page.locator("table.coverage tbody tr").count() == 86
                assert page.locator("table.coverage").evaluate_all(
                    "nodes => nodes.every(node => getComputedStyle(node).display !== 'none')"
                )
                assert page.get_by_text("Audit package and limitations", exact=True).is_visible()
            finally:
                browser.close()


@pytest.mark.parametrize("unselected_criterion", [None, "1.4.6"])
def test_readable_unmatched_verification_tasks_remain_once_without_changing_verdicts(
    tmp_path, unselected_criterion
):
    """Retain known non-actionable and unmapped tasks without duplicating matched ones."""
    from html import unescape

    from a11y_audit.report.builder import _render_report_context

    with init_db(tmp_path / "unmatched.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        _contract_execution(conn, scan, page, "https://public.example/")
        for rule, criterion, result in [
            ("color-alone", "1.4.1", "PASS"),
            ("contextual-contrast", "1.4.3", "NEEDS_REVIEW"),
            ("custom-unmapped-review", unselected_criterion, "NEEDS_REVIEW"),
        ]:
            repo.add_check_result(
                conn,
                page_id=page,
                rule_id=rule,
                criterion=criterion,
                result=result,
                detail=json.dumps(
                    {
                        "description": "Recorded signal needs contextual verification.",
                        "selector": "#recorded-target",
                    }
                ),
            )
        context = _contract_report_context(conn, scan)
        by_sc = {row["sc"]: row for row in context["criterion_results"]}
        assert by_sc["1.4.1"]["verdict"] == "NO_ISSUES_FOUND"
        assert by_sc["1.4.3"]["verdict"] == "NEEDS_VERIFICATION"
        tasks = {row["rule_id"]: row for row in context["manual_review_queue"]}
        # Matrix partial coverage still requires review despite an automated PASS.
        assert "1.4.1" in tasks and "custom-unmapped-review" in tasks
        verdicts_before = {sc: row["verdict"] for sc, row in by_sc.items()}
        rendered = _render_report_context(context)
        fallback = re.search(
            r'<section class="review-fallback"[^>]*>(.*?)</section>', rendered, re.DOTALL
        )
        assert fallback is not None
        fallback_html = fallback.group(1)
        fallback_text = unescape(re.sub(r"<[^>]+>", " ", fallback_html))
        for rule in ["1.4.1", "custom-unmapped-review"]:
            assert rendered.count(f'data-rule="{rule}"') == 1
            assert f'data-rule="{rule}"' in fallback_html
            for field in ["reason_undecided", "action", "scope"]:
                assert tasks[rule][field] in fallback_text
        assert "https://public.example/" in fallback_text
        assert rendered.count('data-rule="contextual-contrast"') == 1
        assert 'data-rule="contextual-contrast"' not in fallback_html
        if unselected_criterion is None:
            assert "Recorded criterion reference:" in fallback_text
            assert "Not recorded" in fallback_text
        else:
            assert "outside the selected criterion inventory" in fallback_text
        assert {
            row["sc"]: row["verdict"] for row in context["criterion_results"]
        } == verdicts_before
        assert len(re.findall(r"<tr><td>\d\.\d\.\d{1,2}</td>", rendered)) == 55
        assert not re.findall(r'<article[^>]+aria-labelledby="finding-', rendered)


def test_readable_review_targets_preserve_measurements_names_and_bounded_source(tmp_path):
    """AAA review retains distinct observed targets without inventing CSS or a verdict."""
    from html import unescape

    from a11y_audit.report.builder import _render_report_context

    required = "Pointer target is at least 44 by 44 CSS pixels or has a valid AAA exception."
    first_source = '<button id="small" aria-label="Save draft">S</button>'
    second_source = '<button aria-label="Open menu">M</button>'
    long_source = (
        '<a href="/large" data-snapshot="data:image/png;base64,' + "A" * 1000 + '">Icon</a>'
    )
    link_source = '<a href="/details">Read more</a>'
    with init_db(tmp_path / "review-targets.db") as conn:
        scan = repo.create_scan(
            conn, ["https://public.example/"], {"wcag_level": "AAA"}, str(tmp_path)
        )
        page = repo.create_page(conn, scan, "https://public.example/")
        _contract_execution(conn, scan, page, "https://public.example/")
        for selector, source, width, height in [
            ("#small", first_source, 32, 32),
            ("", second_source, 32, 44),
            ("", long_source, 20, 20),
        ]:
            repo.add_check_result(
                conn,
                page_id=page,
                rule_id="target-size-enhanced",
                criterion="2.5.5",
                result="NEEDS_REVIEW",
                detail=json.dumps(
                    {
                        "selector": selector,
                        "html": source,
                        "description": "Measured pointer target needs exception verification.",
                        "observed_condition": f"Measured target is {width} by {height} CSS pixels.",
                        "expected_condition": required,
                        "target_measurements": {
                            "width": width,
                            "height": height,
                            "required_width": 44,
                            "required_height": 44,
                        },
                    }
                ),
            )
        repo.add_check_result(
            conn,
            page_id=page,
            rule_id="link-purpose-only",
            criterion="2.4.9",
            result="NEEDS_REVIEW",
            detail=json.dumps(
                {
                    "html": link_source,
                    "accessible_name": "Read more",
                    "description": "Link purpose needs contextual verification.",
                    "observed_condition": "Observed accessible name: Read more.",
                    "expected_condition": "A mechanism exposes purpose from link text alone.",
                }
            ),
        )
        # Axe incomplete records group nodes beneath the occurrence evidence.
        # A nested path stays source evidence; it must never be flattened into CSS.
        nested_source = '<button class="nested">Open panel</button>'
        nodes = [
            {"target": ["#nested-a"], "selector_supported": True, "html": "<span>Label</span>"},
            {
                "target": ["iframe#viewer", "#inside"],
                "selector_supported": False,
                "stable_locator": ["iframe#viewer", "#inside"],
                "html": nested_source,
            },
        ] + [
            {"target": [f"#observed-{index}"], "html": f"<span>Label {index}</span>"}
            for index in range(2, 10)
        ]
        for node_group in [nodes[:5], nodes[5:]]:
            repo.add_check_result(
                conn,
                page_id=page,
                rule_id="color-contrast-enhanced",
                criterion="1.4.6",
                result="NEEDS_REVIEW",
                detail=json.dumps(
                    {
                        "description": "Recorded axe incomplete targets require review.",
                        "nodes": node_group,
                    }
                ),
            )
        context = _contract_report_context(conn, scan)
        verdicts_before = {row["sc"]: row["verdict"] for row in context["criterion_results"]}
        assert verdicts_before["2.5.5"] == verdicts_before["2.4.9"] == "NEEDS_VERIFICATION"
        rendered = _render_report_context(context)
        tables = re.findall(
            r'<table class="review-targets"[^>]*>(.*?)</table>', rendered, re.DOTALL
        )
        assert len(tables) == 3
        visible_evidence = unescape(" ".join(tables))
        for fact in (
            "https://public.example/",
            "#small",
            second_source,
            "Measured target is 32 by 32 CSS pixels.",
            "Measured target is 32 by 44 CSS pixels.",
            required,
            link_source,
            "Observed accessible name: Read more.",
        ):
            assert fact in visible_evidence
        assert "Observed source excerpt:" in visible_evidence
        assert "Source excerpt truncated; complete source is retained in JSON." in visible_evidence
        assert long_source[:360] in visible_evidence and long_source not in unescape(rendered)
        task = next(row for row in context["manual_review_queue"] if row["criterion"] == "2.5.5")
        saved = [row["evidence"]["html"] for row in task["occurrences"]]
        assert saved == [first_source, second_source, long_source]
        assert '<button aria-label="Open menu">' not in rendered
        nested_table = next(table for table in tables if "#nested-a" in table)
        decoded_nested = unescape(nested_table)
        assert nested_source in decoded_nested
        assert "iframe#viewer" not in decoded_nested and "#inside" not in decoded_nested
        assert "Observed condition not recorded" in decoded_nested
        assert "Required condition not recorded" in decoded_nested
        assert "7.00:1" not in decoded_nested and "4.50:1" not in decoded_nested
        assert len(re.findall(r"<tr><td>", nested_table)) == 8
        assert "#observed-7" in nested_table and "#observed-8" not in nested_table
        assert "2 more recorded targets are retained in the JSON inventory." in rendered
        assert len(re.findall(r"<tr><td>", " ".join(tables))) == 12
        assert {
            row["sc"]: row["verdict"] for row in context["criterion_results"]
        } == verdicts_before
        assert not re.findall(r'<article[^>]+aria-labelledby="finding-', rendered)


def test_readable_journey_scope_labels_preserve_inclusive_canonical_counts(tmp_path):
    """Journey classification qualifies a retained finding without changing its verdict."""
    from a11y_audit.report.builder import _render_report_context

    scope = {"journeys": [{"name": "Policy review", "url_patterns": ["*policy*"]}]}
    with init_db(tmp_path / "journey-scope.db") as conn:
        scan = repo.create_scan(
            conn, ["https://public.example/"], {"scope": scope, "scope_only": False}, str(tmp_path)
        )
        for path, rule, criterion, selector, in_scope in [
            ("/products", "image-alt", "1.1.1", "img#product", False),
            ("/policy", "button-name", "4.1.2", "button#policy", True),
        ]:
            url = f"https://public.example{path}"
            journeys = ["Policy review"] if in_scope else ["unscoped"]
            page = repo.create_page(conn, scan, url, in_scope=in_scope, journeys=journeys)
            _contract_execution(conn, scan, page, url)
            check = repo.add_check_result(
                conn, page_id=page, rule_id=rule, criterion=criterion, result="FAIL",
                detail=json.dumps({"selector": selector, "description": "Recorded missing name."}),
            )
            repo.add_finding(
                conn, check_result_id=check, rule_id=rule, wcag_criterion=criterion,
                selector=selector, fingerprint=f"missing-name-{path}",
                title=f"Accessible name missing at {path}",
                description="The recorded target has no accessible name.",
                recommendation="Use the target's actual purpose as its accessible name.",
                in_scope=in_scope, journeys=journeys,
            )
        context = _contract_report_context(conn, scan)
        assert context["scope_summary"]["in_scope"]["total"] == 1
        assert context["scope_summary"]["out_of_scope"]["total"] == 1
        assert context["active_open_fail_root_causes"] == 2
        assert context["verdict_grid_counts"]["NOT_MET"] == 2
        assert {item["in_scope"] for item in context["findings"]} == {False, True}
        rendered = _render_report_context(context)
        assert rendered.count("Outside configured journey scope; retained in this report") == 1
        assert "Out-of-scope (Appendix)" not in rendered
        assert "issue and WCAG criterion totals include recorded findings outside" in rendered
        assert len(re.findall(r'<article[^>]+aria-labelledby="finding-', rendered)) == 2
        assert context["active_open_fail_root_causes"] == 2
        assert context["verdict_grid_counts"]["NOT_MET"] == 2
        assert {item["in_scope"] for item in context["findings"]} == {False, True}
