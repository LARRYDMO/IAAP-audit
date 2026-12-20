"""Related WCAG sections must lead to the recorded target and full repair."""

from __future__ import annotations

import re
from copy import deepcopy
from html import unescape
from pathlib import Path

import pytest
from jinja2 import Environment

from a11y_audit.report.readable import readable_report_sections


def test_related_criterion_links_to_own_locations_without_repeating_full_card():
    finding = {
        "root_cause_id": "A11Y-label", "title": "Field label missing", "rule_id": "label",
        "primary_criterion": "1.3.1", "related_criteria": ["3.3.2"],
        "wcag_criterion": "1.3.1", "selector": "#stale-root", "url": "https://stale.example/",
        "occurrences": [{"page_id": 1, "page_url": "https://public.example/contact",
                         "selector": "#email", "rule_id": "label", "html": '<input id="email">',
                         "detail": {"selector": "#email"}}],
    }
    quarantined = {**deepcopy(finding), "root_cause_id": "A11Y-quarantined",
                   "flags": ["SUSPECTED_TEST_CONTENT"]}
    criteria = [{"sc": sc, "level": "A", "verdict": "NOT_MET", "findings": roots}
                for sc, roots in [("1.3.1", [finding]), ("3.3.2", [])]]
    before = deepcopy((criteria, [finding, quarantined]))
    presentation = readable_report_sections(criteria, [finding, quarantined])
    actions = presentation["levels"][0]["actions"]
    assert actions[0]["findings"] == [finding]
    assert actions[0]["related_findings"] == []
    assert actions[1]["findings"] == []
    assert actions[1]["related_findings"] == [finding]
    assert (criteria, [finding, quarantined]) == before

    template = (Path(__file__).parents[1] / "src/a11y_audit/report/templates/report_readable.html"
                ).read_text(encoding="utf-8")
    start = template.index("{% if cr.related_findings %}<h4>")
    end = template.index("{% set criterion_reviews", start)
    html = Environment(autoescape=True).from_string(template[start:end]).render(
        cr=actions[1], readable_report=presentation,
    )
    text = unescape(re.sub(r"<[^>]+>", "", html))
    assert re.findall(r'<a href="([^"]+)"', html) == ["#finding-A11Y-label"]
    assert "WCAG 1.3.1" in text
    assert "#email" in text
    assert "https://public.example/contact" in text
    assert "stale" not in text
    assert "A11Y-quarantined" not in html
    assert not re.search(r"<(?:article|img|pre)\b", html)


@pytest.mark.parametrize("rule_id,locations", [
    ("focus-visible", [{"selector": "#focus", "source_change": "", "images": [],
                        "print_images": []}]),
    ("html-has-lang", [{"selector": "html", "source_change": "", "images": [],
                       "print_images": []}]),
    ("label", []),
])
def test_authoritative_guide_cannot_resurrect_unqualified_legacy_patch(rule_id, locations):
    template = (Path(__file__).parents[1] / "src/a11y_audit/report/templates/report_readable.html"
                ).read_text(encoding="utf-8")
    macro = template[template.index("{% macro image_caption(f, location, image) %}"):
                     template.index("{% macro review_task(item) %}")]
    unsafe_patch = "#focus:focus-visible { outline: 2px solid #1d4ed8; }"
    finding = {"root_cause_id": "A11Y-recorded", "rule_id": rule_id,
               "title": "Recorded issue", "after_code": unsafe_patch,
               "fix": {"after": unsafe_patch}, "rubric_factors": {},
               "ai_distribution": {}, "occurrences": []}
    html = Environment(autoescape=True).from_string(macro + "{{ finding_card(f) }}").render(
        f=finding, readable_report={"action_guides": {"A11Y-recorded": {
            "locations": locations, "repair_steps": ["Measure the actual target first."],
        }}, "targets": {}, "locations": {}},
    )
    assert "#1d4ed8" not in html
    assert "Suggested Accessible Implementation" not in html
    assert "Proposed change for this target" not in html


def test_related_reference_requires_exact_execution_namespace_and_occurrence():
    roots = [
        {"root_cause_id": "A11Y-page", "primary_criterion": "2.4.4",
         "check_result_id": 8, "occurrences": []},
        {"root_cause_id": "A11Y-scan", "primary_criterion": "2.4.4",
         "scan_check_result_id": 8, "occurrences": []},
        {"root_cause_id": "A11Y-occurrence", "primary_criterion": "2.4.4",
         "check_result_id": 7, "occurrences": [
             {"check_result_id": 7, "selector": "#unrelated-first"},
             {"check_result_id": 9, "selector": "#exact-second"}]},
    ]
    row = {"sc": "4.1.2", "level": "A", "verdict": "NOT_MET", "findings": [],
           "failed_executions": [{"kind": "page", "id": "8", "rule_id": "link-name"},
                                 {"kind": "page", "id": 9, "rule_id": "link-name"}]}
    presentation = readable_report_sections([row], roots)
    action = presentation["levels"][0]["actions"][0]
    related = action["related_findings"]
    assert [f["root_cause_id"] for f in related] == ["A11Y-page", "A11Y-occurrence"]
    binding = action["related_locations"]["A11Y-occurrence"]
    assert binding["exact_execution_match"] is True
    assert [location["selector"] for location in binding["locations"]] == ["#exact-second"]


def test_real_report_retains_failed_execution_provenance_for_related_link(tmp_path):
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db
    from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context

    with init_db(tmp_path / "related.db") as conn:
        scan_id = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page_id = repo.create_page(conn, scan_id, "https://public.example/")
        check_id = repo.add_check_result(conn, page_id=page_id, rule_id="link-name",
                                         criterion="4.1.2", result="FAIL",
                                         detail='{"selector":"#empty-link"}')
        repo.add_finding(conn, check_result_id=check_id, fingerprint="unnamed-link",
                         wcag_criterion="2.4.4", severity="HIGH", title="Unnamed link",
                         selector="#empty-link", dom_snippet='<a id="empty-link" href="/map"></a>')
        context = _report_context(conn, scan_id, *_finding_data(conn, scan_id))
        criterion = next(row for row in context["criterion_results"] if row["sc"] == "4.1.2")
        assert criterion["verdict"] == "NOT_MET" and criterion["findings"] == []
        assert criterion["failed_executions"] == [
            {"kind": "page", "id": str(check_id), "rule_id": "link-name"}]
        html = _render_report_context(context)
        section = re.search(r'<section class="criterion-card"[^>]*id="sc-4-1-2".*?</section>',
                            html, re.S)
        assert section is not None
        assert "Related findings and affected locations" in section[0]
        assert "#empty-link" in section[0]
        assert "https://public.example/" in section[0]
        assert 'href="#finding-' in section[0]


@pytest.mark.parametrize(
    "rule_id,selector", [("focus-visible", "#focus"), ("html-has-lang", "html")],
)
def test_standalone_guide_cannot_restore_code_withheld_by_rule_remediation(rule_id, selector):
    from a11y_audit.report.action_guide import build_action_guide

    guide = build_action_guide({
        "root_cause_id": "A11Y-legacy", "rule_id": rule_id, "selector": selector,
        "page_url": "https://public.example/", "after_code": "UNQUALIFIED_LEGACY_PATCH",
    })
    assert guide["source_change"] == ""
    assert all(location["source_change"] == "" for location in guide["locations"])
