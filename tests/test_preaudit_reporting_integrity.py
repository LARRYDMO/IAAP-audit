"""Regression contracts for pre-audit reporting integrity."""

import json
from contextlib import closing
from pathlib import Path

import pytest

from a11y_audit.decision.severity_rubric import evaluate_element_rubric
from a11y_audit.report.builder import build_manual_review_queue
from a11y_audit.report.integrity import (
    ai_distribution,
    finalize_findings,
    lint_presentation,
    reconcile_register,
    user_groups,
)
from a11y_audit.scope import Journey, ScopeProfile


def test_review_queue_merges_different_messages_for_same_rule():
    queue = build_manual_review_queue(
        [
            {
                "criterion": "3.1.2",
                "rule_id": "language-of-parts",
                "detail": "First text",
                "url": "https://example.test/a",
                "id": 1,
                "severity": "LOW",
            },
            {
                "criterion": "3.1.2",
                "rule_id": "language-of-parts",
                "detail": "Other text",
                "url": "https://example.test/b",
                "id": 2,
                "severity": "HIGH",
            },
        ],
        [],
    )
    assert len(queue) == 1
    assert queue[0]["page_count"] == 2
    assert queue[0]["risk"] == "HIGH"
    assert len(queue[0]["occurrences"]) == 2


def test_biography_contrast_has_no_implicit_critical_journey():
    _, _, factors = evaluate_element_rubric(
        "color-contrast",
        finding_data={
            "url": "https://example.test/people/person",
            "journeys": [],
        },
    )
    assert factors["on_critical_flow"] is False


def _finding(rule="select-name", criterion="4.1.2", **changes):
    return {
        "id": "old",
        "public_id": "A11Y-old",
        "rule_id": rule,
        "wcag_criterion": criterion,
        "selector": "#service",
        "result": "FAIL",
        "finding_status": "OPEN",
        "recommendation": "Give the service select a label",
        "before_code": '<select id="service" data-a11y-index="4"></select>',
        "description": "Unlabelled select (affects 13 URLs)",
        "reproduction_steps": "1. Open https://example.test/wrong\n2. Inspect #service",
        "occurrences": [
            {
                "page_url": "https://example.test/contact",
                "selector": "#service",
                "rule_id": rule,
                "evidence": [{"id": rule}],
            }
        ],
        **changes,
    }


def test_same_measured_element_and_fix_merge_without_losing_sources_or_evidence():
    items = finalize_findings([_finding(), _finding("form-field-no-name", "3.3.2")], [], None)
    assert len(items) == 1
    item = items[0]
    assert item["sc"] == ["3.3.2", "4.1.2"]
    assert len(item["sources"]) == 2
    assert len(item["occurrences"]) == 1
    assert len(item["occurrences"][0]["evidence"]) == 2
    assert item["occurrences"][0]["root_cause_id"] == item["root_cause_id"]
    assert item["occurrences"][0]["occurrence_id"].startswith("OCC-")
    assert "13 URLs" not in item["description"]
    assert "/wrong" not in item["reproduction_steps"]
    assert item["url"] in item["reproduction_steps"]
    assert "data-a11y-" not in item["before_code"]


def test_persisted_multi_criterion_source_retains_all_scs_in_one_report_card(tmp_path):
    from a11y_audit.checks._common import persist_result
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _finding_data, _report_context

    conn = init_db(tmp_path / "multi-criterion.db")
    scan = repo.create_scan(conn, ["https://example.test/headings"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://example.test/headings")
    for criterion in ("1.3.1", "2.4.6"):
        persist_result(
            conn,
            page,
            rule_id="multiple-primary-headings",
            result="FAIL",
            selector="#heading",
            criterion=criterion,
            dom_snippet='<h1 id="heading">Directory</h1>',
            detail={
                "title": "Multiple primary headings observed",
                "heading_count": 9,
                "description": "9 level-one headings were found",
                "source_criteria": ["1.3.1", "2.4.6"],
            },
        )
    stored_before = [dict(row) for row in conn.execute("SELECT * FROM findings")]
    checks_before = [dict(row) for row in conn.execute("SELECT * FROM check_results")]
    data = _finding_data(conn, scan)
    original_occurrences = data[0][0]["occurrence_count"]
    context = _report_context(conn, scan, data[0], data[1])
    assert len(context["findings"]) == 1
    finding = context["findings"][0]
    assert finding["sc"] == ["1.3.1", "2.4.6"]
    assert finding["wcag_criterion"] == "1.3.1, 2.4.6"
    assert finding["occurrence_count"] == original_occurrences
    assert [dict(row) for row in conn.execute("SELECT * FROM findings")] == stored_before
    assert [dict(row) for row in conn.execute("SELECT * FROM check_results")] == checks_before
    conn.close()


def test_different_locations_or_fixes_do_not_merge():
    first = _finding()
    different = _finding("form-field-multiple-labels", "3.3.2", recommendation="A different repair")
    assert len(finalize_findings([first, different], [], None)) == 2


def test_root_id_survives_new_occurrences_and_navigation_rewrite_preserves_references():
    first = _finding(
        reproduction_steps=(
            "1. Open https://example.test/wrong\n"
            "2. Compare https://example.test/document.pdf and https://www.w3.org/TR/WCAG22/"
        )
    )
    original = finalize_findings([first], [], None)[0]
    first["occurrences"].append(
        {"page_url": "https://example.test/another", "selector": "#service"}
    )
    expanded = finalize_findings([first], [], None)[0]
    assert expanded["root_cause_id"] == original["root_cause_id"]
    assert "https://example.test/document.pdf" in expanded["reproduction_steps"]
    assert "https://www.w3.org/TR/WCAG22/" in expanded["reproduction_steps"]


def test_separate_cards_with_a_shared_selector_keep_stable_ids_and_own_evidence() -> None:
    """A lifecycle difference or a different measured target must survive ID assignment."""
    first = _finding()
    second = _finding(finding_status="CONFIRMED")
    third = _finding(occurrences=[{"page_url": "https://example.test/b", "selector": "#service"}])
    unrelated = _finding(selector="#other", occurrences=[])
    items = [first, second, third, unrelated]
    roots = finalize_findings(items, [], None)
    ids = [row["root_cause_id"] for row in roots]
    assert len(set(ids)) == len(items)
    assert ids[-1] == finalize_findings([unrelated], [], None)[0]["root_cause_id"]
    backwards = finalize_findings(items[::-1], [], None)
    assert [row["root_cause_id"] for row in backwards] == ids[::-1]
    for row, original in zip(roots, items, strict=True):
        assert row["id"] == row["public_id"] == row["root_cause_id"]
        assert row["source_finding_ids"] == [original["public_id"]]
        assert all(o["root_cause_id"] == row["id"] for o in row["occurrences"])
        assert "root_cause_id" not in original


def test_shared_repair_across_journeys_exports_both_cards(tmp_path: Path) -> None:
    """Exercise the scan worker's actual PDF and companion export with colliding root keys."""
    from pypdf import PdfReader

    from a11y_audit.checks._common import persist_result
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import build_report
    from a11y_audit.report.integrity import validate_metrics

    output = tmp_path / "journeys.pdf"
    rules = {"Contact": "select-name", "Policies": "form-field-no-name"}
    with closing(init_db(tmp_path / "journeys.db")) as conn:
        scan = repo.create_scan(conn, ["https://example.test/contact"], {}, str(tmp_path))
        for journey, rule in rules.items():
            url = f"https://example.test/{journey.lower()}"
            page = repo.create_page(conn, scan, url, journeys=[journey])
            conn.execute("UPDATE pages SET status='completed' WHERE id=?", (page,))
            persist_result(
                conn, page, rule_id=rule, result="FAIL", selector="#service", criterion="4.1.2",
                dom_snippet='<select id="service"></select>',
                detail={"title": "Unlabelled select", "selector": "#service"},
            )
        rendered = build_report(conn, scan, output, finalizing_scan=True)
    report = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    validate_metrics(report)
    ids = {row["root_cause_id"] for row in report["findings"]}
    assert len(ids) == len(report["findings"]) == 2
    assert ids == set(report["target_action_guides"])
    assert {section["name"] for section in report["section_a_journeys"]} == set(rules)
    pdf_text = "\n".join(page.extract_text() or "" for page in PdfReader(output).pages)
    for section in report["section_a_journeys"]:
        (card,) = section["findings"]
        assert card["rule_id"] == rules[section["name"]]
        root = card["root_cause_id"]
        assert rendered.count(f'aria-labelledby="finding-{root}"') == 1
        assert root in pdf_text
        locations = report["target_action_guides"][root]["locations"]
        assert [entry["url"] for entry in locations] == [card["url"]]

    # The fix must not allow a genuine duplicate or missing section entry through.
    first, second = report["section_a_journeys"]
    second["findings"] = first["findings"]
    with pytest.raises(ValueError, match="exactly once across report sections"):
        validate_metrics(report)
    report["findings"][1]["root_cause_id"] = report["findings"][0]["root_cause_id"]
    with pytest.raises(ValueError, match="unique root-cause card IDs"):
        validate_metrics(report)


def test_reproduction_uses_same_target_source_selector_and_recorded_main_context(tmp_path):
    import html
    import re

    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context

    url = "https://example.test/regulatory-notice"
    transient = '[data-a11y-name-index="6"]'
    source_selector = "#main-content > div > p > u:nth-of-type(1) > a"
    observed_html = '<a href="mailto:info.transwealth@example.test">Contact the team</a>'
    reference = "https://www.w3.org/TR/WCAG22/#use-of-color"
    # Replay the same-target metadata recorded by the real Neo browser capture.
    detail = {
        "description": "The link has no persistent non-color distinction.",
        "remediation_selector": source_selector,
        "selector_match_count": 1,
        "visible": True,
        "reproduction_steps": f"1. Inspect '{transient}'.\n2. Compare {reference}",
        "evidence_packet": {
            "page_url": url,
            "target_html": observed_html,
            "ancestor_chain": ["a", "u", "p", "div", "main#main-content.layout", "body"],
            "computed": {
                "in_footer": False,
                "in_nav": False,
                "in_text_block": False,
                "landmark_context": "main",
            },
        },
    }
    conn = init_db(tmp_path / "source-target.db")
    scan = repo.create_scan(conn, [url], {}, str(tmp_path))
    page = repo.create_page(conn, scan, url)
    check = repo.add_check_result(conn, page, "color-alone", "FAIL", 1, json.dumps(detail), "1.4.1")
    repo.add_finding(
        conn,
        "captured-link",
        "Link indistinguishable from surrounding text",
        check_result_id=check,
        rule_id="color-alone",
        wcag_criterion="1.4.1",
        selector=transient,
        dom_snippet=observed_html,
        description="Link in footer lacks a non-color cue.",
        recommendation="Add an underline to the recorded inline link.",
    )
    stored = [dict(row) for row in conn.execute("SELECT * FROM findings")]
    checks = [dict(row) for row in conn.execute("SELECT * FROM check_results")]
    data = _finding_data(conn, scan)
    context = _report_context(conn, scan, data[0], data[1])
    finding = context["findings"][0]
    assert source_selector in finding["reproduction_steps"]
    assert "data-a11y-" not in finding["reproduction_steps"]
    assert reference in finding["reproduction_steps"]
    assert "in footer" not in finding["description"]
    assert "in footer" not in finding["severity_rationale"]
    assert "inline link" in finding["description"].lower()
    assert finding["selector"] == transient
    assert finding["occurrences"][0]["selector"] == transient
    rendered = html.unescape(re.sub(r"<[^>]*>", " ", _render_report_context(context)))
    assert f"Inspect '{source_selector}'" in rendered
    assert "in footer" not in rendered
    assert [dict(row) for row in conn.execute("SELECT * FROM findings")] == stored
    assert [dict(row) for row in conn.execute("SELECT * FROM check_results")] == checks
    conn.close()


@pytest.mark.parametrize(
    "measurement",
    [
        {},
        {"selector_match_count": 2},
        {
            "selector_match_count": 1,
            "evidence_packet": {"page_url": "https://example.test/another-occurrence"},
        },
    ],
)
def test_unmeasured_or_other_occurrence_selector_is_not_reused_in_reproduction(measurement):
    from a11y_audit.report.builder import _reproduction_steps

    transient = '[data-a11y-name-index="6"]'
    reference = "https://example.test/reference.pdf"
    item = {
        "url": "https://example.test/current",
        "reproduction_steps": (f"1. Inspect '{transient}'.\n2. Compare {reference}"),
    }
    detail = {"remediation_selector": "#another-target", **measurement}
    steps = _reproduction_steps(item, detail, "color-alone", transient, "1.4.1")
    assert "data-a11y-" not in steps
    assert "#another-target" not in steps
    assert "recorded HTML and screenshot" in steps
    assert "unmeasured" in steps
    assert reference in steps


def test_reproduction_does_not_copy_one_measurement_to_a_sibling_target():
    from a11y_audit.report.builder import _reproduction_steps

    transient = '[data-a11y-name-index="6"]'
    sibling = '[data-a11y-name-index="7"]'
    detail = {"remediation_selector": "#measured-link", "selector_match_count": 1}
    item = {
        "url": "https://example.test/current",
        "reproduction_steps": (f"1. Inspect '{transient}'.\n2. Compare '{sibling}'."),
    }
    steps = _reproduction_steps(item, detail, "color-alone", transient, "1.4.1")
    assert steps.count("#measured-link") == 1
    assert "data-a11y-" not in steps
    assert "original-source selector unmeasured" in steps


@pytest.mark.parametrize("measured", [True, False])
def test_selector_navigation_uses_observed_page_then_inspects_target(measured):
    from a11y_audit.report.builder import _reproduction_steps

    url = "http://localhost:58821/semantic-fixture"
    reference = "https://www.w3.org/TR/WCAG22/#link-purpose-in-context"
    item = {
        "url": url,
        "reproduction_steps": (
            f"1. Navigate to '#ambiguous'.\n2. Verify destination clarity. Compare {reference}"
        ),
    }
    detail = {
        "remediation_selector": "#ambiguous",
        "evidence_packet": {"page_url": url},
        **({"selector_match_count": 1} if measured else {}),
    }
    steps = _reproduction_steps(item, detail, "link-button-clarity", "#ambiguous", "2.4.4")
    assert steps.startswith(f"1. Navigate to '{url}'.\n2. Inspect ")
    assert "Navigate to '#ambiguous'" not in steps
    assert "3. Verify destination clarity." in steps
    assert reference in steps
    if measured:
        assert "2. Inspect '#ambiguous'." in steps
    else:
        assert "recorded HTML and screenshot" in steps
        assert "unmeasured" in steps


def test_suggested_html_removes_tool_attributes_without_changing_preview_or_source():
    from copy import deepcopy

    html = (
        '<a id="ambiguous" href="/resource" data-a11y-name-index="0" '
        'data-a11y-index="0" aria-label="Resource">Click here</a>'
    )
    original = _finding(
        "link-button-clarity",
        "2.4.4",
        selector="#ambiguous",
        after_code=html,
        preview_verification={"before_html": html, "after_html": html, "source_applied": False},
        occurrences=[
            {
                "page_url": "https://example.test/semantic-fixture",
                "selector": "#ambiguous",
                "evidence": {"after_html": html},
            }
        ],
    )
    snapshot = deepcopy(original)
    finding = finalize_findings([original], [], None)[0]
    assert "data-a11y-" not in finding["after_code"]
    assert 'id="ambiguous"' in finding["after_code"]
    assert 'href="/resource"' in finding["after_code"]
    assert 'aria-label="Resource"' in finding["after_code"]
    assert finding["preview_verification"] == snapshot["preview_verification"]
    assert finding["occurrences"][0]["evidence"] == snapshot["occurrences"][0]["evidence"]
    assert original == snapshot


def test_final_priority_and_narrative_share_journey_derived_rubric():
    from a11y_audit.decision.severity_rubric import priority_from_rubric

    scope = ScopeProfile(journeys=[Journey(name="Contact", priority="critical")])
    item = finalize_findings(
        [_finding()], [{"url": "https://example.test/contact", "journeys": ["Contact"]}], scope
    )[0]
    assert item["critical_journeys"] == ["Contact"]
    assert item["rubric_factors"]["on_critical_flow"] is True
    assert item["priority"] == priority_from_rubric(
        item["rubric_factors"]["score"], item["rubric_factors"]
    )
    assert f"Priority {item['priority']} ({item['severity']})" in item["severity_rationale"]


@pytest.mark.parametrize(("journey_priority", "critical"), [("critical", True), ("normal", False)])
def test_embedded_pdf_priority_cap_preserves_truthful_journey_factor(journey_priority, critical):
    from a11y_audit.decision.severity_rubric import priority_from_rubric

    url = "https://example.test/policies"
    scope = ScopeProfile(journeys=[Journey(name="Policies", priority=journey_priority)])
    finding = _finding(
        "focus-visible",
        "2.4.7",
        selector="iframe#pdf",
        dom_snippet='<iframe id="pdf" src="charter.pdf"></iframe>',
        before_code='<iframe id="pdf" src="charter.pdf"></iframe>',
        embedded_document=True,
        occurrences=[{"page_url": url, "selector": "iframe#pdf"}],
    )
    item = finalize_findings([finding], [{"url": url, "journeys": ["Policies"]}], scope)[0]
    assert item["critical_flow"] is critical
    assert item["rubric_factors"]["on_critical_flow"] is critical
    assert item["priority"] == priority_from_rubric(
        item["rubric_factors"]["score"], item["rubric_factors"]
    )
    assert item["priority"] == "P3" and item["severity"] == "MEDIUM"
    assert "Priority P3 (MEDIUM)" in item["severity_rationale"]
    assert "secondary embedded document" in item["severity_rationale"]


def test_ai_group_distribution_does_not_copy_one_sample_to_other_members():
    result = ai_distribution(
        [
            {"ai_classification": "decorative", "ai_reason": "Gradient"},
            {"ai_classification": "informative"},
            {},
            {},
        ]
    )
    assert result == {
        "sample_size": 2,
        "total_occurrences": 4,
        "counts": {"decorative": 1, "informative": 1},
        "unclassified": 2,
    }


def test_user_group_taxonomy_does_not_confuse_color_blindness_with_screen_reader_use():
    assert user_groups("Blind, Mobility, ADHD") == ["screen_reader", "motor", "cognitive"]
    assert user_groups("color blind") == ["low_vision"]
    assert user_groups("promotion") == []


def test_register_reconciliation_uses_actual_same_page_checks_only():
    issue = {
        "issue_number": 3,
        "url": "https://example.test/hero",
        "wcag_criterion": "2.2.2",
        "status": "Not Fixed",
    }
    other = {"id": 9, "url": "https://example.test/other", "criterion": "2.2.2", "result": "PASS"}
    assert reconcile_register([issue], [other], [])[0]["retest_status"] == "NOT_TESTED"
    actual = {**other, "url": issue["url"]}
    result = reconcile_register([issue], [actual], [])[0]
    assert result["heuristic_gap"]
    assert result["agreement"] == "no"
    assert result["retest_method"] == "automated"
    result = reconcile_register(
        [issue], [actual], [{"url": issue["url"], "execution": {"page_state": "FAILED"}}]
    )[0]
    assert result["retest_status"] == "NOT_TESTED"


@pytest.mark.parametrize(
    "leak", ["'element'", "undefined", "null", "[object Object]", "NaN", "{{ value }}"]
)
def test_export_lint_rejects_generated_prose_leaks_but_preserves_code(leak):
    lint_presentation(f"<pre><code>const value = {leak};</code></pre>")
    with pytest.raises(ValueError, match="template"):
        lint_presentation(f"<p>Recommended repair: {leak}</p>")


def test_one_full_card_per_root_with_journey_references_and_failed_page_exclusion(tmp_path):
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _render_report_context, _report_context

    conn = init_db(tmp_path / "report.db")
    scan = repo.create_scan(conn, ["https://example.test/contact"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://example.test/contact")
    conn.execute(
        "UPDATE pages SET status='completed',journeys=? WHERE id=?",
        (json.dumps(["Contact", "Policies"]), page),
    )
    scope = ScopeProfile(
        journeys=[
            Journey(name="Contact", priority="critical"),
            Journey(name="Policies", priority="high"),
        ]
    )
    item = _finding(journeys=["Contact", "Policies"], in_scope=True)
    context = _report_context(conn, scan, [item], [], scope_profile=scope)
    assert [len(group["findings"]) for group in context["section_a_journeys"]] == [1, 0]
    assert context["section_a_journeys"][1]["references"][0]["journey"] == "Contact"
    rendered = _render_report_context(context)
    root = context["findings"][0]["root_cause_id"]
    assert rendered.count(f'aria-labelledby="finding-{root}"') == 1
    assert "Pages checked" in rendered and "Pages flagged" in rendered
    assert "Scope of this pre-audit" in rendered
    assert "This report is not a WCAG 2.2 conformance claim." in rendered
    assert (
        "A qualified accessibility professional should review the findings "
        "and test the remaining requirements."
    ) in rendered
    assert "certified" not in rendered.casefold()
    assert "null" not in rendered.split("<main>", 1)[1].split("<script", 1)[0]
    conn.close()


def test_failed_http_page_supports_no_criterion_pass_or_na(tmp_path):
    from a11y_audit.coverage.matrix import build_matrix
    from a11y_audit.crawler.execution import begin_page_execution, record_page_execution
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db

    conn = init_db(tmp_path / "failed.db")
    scan = repo.create_scan(conn, ["https://example.test/error"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://example.test/error")
    conn.execute("UPDATE pages SET status='completed',render_quality='OK' WHERE id=?", (page,))
    observation = begin_page_execution(
        scan, page, "https://example.test/error", mode="deterministic", required_stages=["checks"]
    )
    observation.update(
        loaded=True,
        http_status=500,
        page_state="FAILED",
        body_length=33,
        status="completed",
        render_quality="OK",
        completed_stages=["checks"],
    )
    record_page_execution(conn, scan, page, observation)
    repo.add_check_result(conn, page, "image-alt", "PASS", 1, "{}", "1.1.1")
    matrix = build_matrix(conn, scan)
    row = next(row for row in matrix if row["criterion"] == "1.1.1")
    assert row["audit_outcome"] == "NOT_TESTED"
    assert row["pages_checked"] == 0
    assert row["pages_flagged"] == 0
    conn.close()


def test_displayed_advisories_use_real_occurrence_verdicts_and_surface_errors(tmp_path):
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context

    conn = init_db(tmp_path / "ai-report.db")
    scan = repo.create_scan(conn, ["https://example.test/images"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://example.test/images")
    for index, verdict in enumerate(("decorative", "informative", "needs_human")):
        detail = {
            "selector": f"#image{index}",
            "ai_classification": verdict,
            "ai_status": "COMPLETED" if index < 2 else "ERROR",
            "ai_reason": "Gradient" if index == 0 else "Chart",
        }
        if index == 2:
            detail["ai_error"] = {
                "type": "timeout",
                "reason": "Inference timed out",
                "timed_out": True,
                "request_sent": True,
            }
        repo.add_check_result(
            conn, page, "alt-text-quality", "NEEDS_REVIEW", None, json.dumps(detail), "1.1.1"
        )
    data = _finding_data(conn, scan)
    context = _report_context(conn, scan, data[0], data[1])
    queue = next(
        item for item in context["manual_review_queue"] if item["rule_id"] == "alt-text-quality"
    )
    assert queue["ai_classification"] is None
    assert queue["ai_distribution"]["counts"] == {"decorative": 1, "informative": 1}
    assert context["report_metrics"]["advisories"] == 2
    rendered = _render_report_context(context)
    assert "AI: error (timeout)" in rendered
    assert "Inference timed out" in rendered
    conn.close()


def test_real_pdf_html_json_csv_share_canonical_root_counts(tmp_path):
    import pypdf

    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import build_report
    from a11y_audit.report.integrity import validate_metrics

    conn = init_db(tmp_path / "exports.db")
    scan = repo.create_scan(conn, ["https://example.test/contact"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://example.test/contact")
    check = repo.add_check_result(
        conn,
        page,
        "select-name",
        "FAIL",
        1,
        json.dumps({"description": "Select has no accessible name"}),
        "4.1.2",
    )
    repo.add_finding(
        conn,
        "fixture-name",
        "Service select has no accessible name",
        check_result_id=check,
        rule_id="select-name",
        wcag_criterion="4.1.2",
        selector="#service",
        dom_snippet='<select id="service"></select>',
        recommendation="Give the service select an accessible label",
    )
    output = tmp_path / "report.pdf"
    rendered = build_report(conn, scan, output)
    data = json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))
    validate_metrics(data)
    assert data["report_metrics"]["root_causes"] == 1
    assert data["report_metrics"]["open_fail_root_causes"] == 1
    assert output.with_suffix(".html").read_text(encoding="utf-8") == rendered
    assert output.with_suffix(".jira.csv").is_file()
    text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(output).pages)
    normalized = " ".join(text.split()).casefold()
    assert "open root-cause issues" in normalized
    assert "not a wcag 2.2 conformance claim" in normalized
    assert data["findings"][0]["root_cause_id"] in text
    conn.close()
