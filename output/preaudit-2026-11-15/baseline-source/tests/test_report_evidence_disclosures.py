"""Report scope, reproduction and unavailable target pixels remain evidence-based."""

import json

import pytest

from a11y_audit.checks._common import persist_result, persist_scan_result
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.report.builder import (
    _finding_data,
    _report_context,
    _reproduction_steps,
    build_finding_presentation,
    build_manual_review_queue,
    render_report_html,
)
from a11y_audit.report.occurrences import recorded_page_count, recorded_page_urls


def _cross_page(detail):
    return {
        "id": 1, "rule_id": "consistent-help", "criterion": "3.2.6",
        "url": "Cross-page", "detail": "Help placement needs comparison",
        "raw_detail": detail,
    }


def test_cross_page_queue_uses_recorded_scope_not_placeholder_or_scan_inventory():
    urls = [f"https://example.test/recorded-{index}" for index in range(10)]
    row = build_manual_review_queue(
        [_cross_page({"page_items": [{"url": url} for url in urls]})], [],
        pages=[{"url": "https://example.test/unrelated"}],
    )[0]
    assert row["page_count"] == row["page_reference_count"] == 10
    assert row["page_urls"] == urls
    assert "1 scan-level check(s)" in row["scope"]
    assert "10 recorded page reference(s)" in row["scope"]
    assert "Cross-page" not in row["scope"]
    assert "landmark placement and relative order" in row["action"]


@pytest.mark.parametrize("detail", [
    {"page_urls": ["https://example.test/a", "https://example.test/b"]},
    {"pages": [{"url": "https://example.test/a"}, {"page_url": "https://example.test/b"}]},
    {"affected_pages": ["https://example.test/a", "https://example.test/b"]},
])
def test_cross_page_queue_retains_supported_recorded_url_shapes(detail):
    row = build_manual_review_queue([_cross_page(detail)], [])[0]
    assert row["page_count"] == 2
    assert row["page_urls"] == ["https://example.test/a", "https://example.test/b"]


def test_unknown_cross_page_scope_is_explicit_and_does_not_use_all_scan_pages():
    row = build_manual_review_queue(
        [_cross_page({})], [], pages=[{"url": "https://example.test/unrelated"}],
    )[0]
    assert row["page_count"] == 0
    assert row["page_urls"] == []
    assert row["page_scope_known"] is False
    assert "affected page scope not recorded" in row["scope"]


def test_malformed_legacy_scope_does_not_invent_page_ids_or_counts():
    item = _cross_page({
        "page_ids": None, "host_page_ids": "123456", "page_reference_count": True,
        "host_reference_count": False, "page_urls": None, "occurrences": 42,
    })
    assert recorded_page_count(item) == 0
    assert recorded_page_urls(item) == []
    assert recorded_page_count({"page_ids": (1, 2), "host_page_ids": {2, 3}}) == 3


def test_query_distinct_references_survive_equal_redacted_display_urls():
    row = build_manual_review_queue([_cross_page({"page_urls": [
        "https://example.test/view?token=one", "https://example.test/view?token=two",
    ]})], [])[0]
    assert row["page_count"] == 2
    assert row["unique_display_url_count"] == 1
    assert "2 recorded page reference(s)" in row["scope"]
    assert "1 unique display URL(s)" in row["scope"]


def test_recorded_host_page_ids_are_not_collapsed_to_one_safe_url():
    row = build_manual_review_queue([_cross_page({
        "host_page_ids": list(range(1, 17)),
        "host_page_urls": ["https://example.test/view"] * 16,
    })], [])[0]
    assert row["page_count"] == 16
    assert row["unique_display_url_count"] == 1


def test_repeated_safe_page_items_are_references_not_claimed_unique_pages():
    row = build_manual_review_queue([_cross_page({
        "page_items": [{"url": "https://example.test/view"}] * 16,
    })], [])[0]
    assert row["page_reference_count"] == 16
    assert row["unique_display_url_count"] == 1
    assert "16 recorded page reference(s)" in row["scope"]


def test_cross_page_reproduction_replaces_placeholder_with_actual_comparison_urls():
    urls = ["https://example.test/a", "https://example.test/b"]
    steps = _reproduction_steps(
        {"url": "Cross-page", "reproduction_steps": "1. Navigate to 'Cross-page'."},
        {"affected_pages": urls}, "consistent-help", ":root", "3.2.6",
    )
    assert all(url in steps for url in urls)
    assert "landmark placement and relative order" in steps
    assert "Navigate to 'Cross-page'" not in steps
    unknown = _reproduction_steps({"url": "Cross-page"}, {}, "consistent-help", ":root", "3.2.6")
    assert "affected page scope was not recorded" in unknown


@pytest.mark.parametrize("ratio", [None, float("nan"), float("inf"), "1.08", True])
def test_contrast_reproduction_never_invents_or_accepts_unmeasured_ratio(ratio):
    steps = _reproduction_steps(
        {"url": "https://example.test/a"}, {"contrast_ratio": ratio},
        "color-contrast", "#target", "1.4.3",
    )
    assert "record the actual ratio" in steps
    assert "1.08" not in steps


def test_recorded_numeric_contrast_and_review_focus_instructions_are_truthful():
    steps = _reproduction_steps(
        {"url": "https://example.test/a"}, {"contrast_ratio": 2.32},
        "color-contrast", "#target", "1.4.3",
    )
    assert "recorded 2.32:1" in steps
    focus = _reproduction_steps(
        {"url": "https://example.test/a", "result": "NEEDS_REVIEW"}, {},
        "focus-visible", "#target", "2.4.7",
    )
    assert "record the actual visible focus cue" in focus
    assert "Observe absence" not in focus


QUALIFICATION = {
    "status": "unavailable", "usable": False, "reason": "Target is obstructed by an overlay",
    "method": "sampled_hit_test", "blocked_samples": 9, "samples": 9,
    "limitation": "Sampled hit-testing does not prove every pixel is unobstructed.",
}


@pytest.mark.parametrize("detail", [
    {"screenshot_capture": QUALIFICATION},
    {"evidence_packet": {"screenshot_capture": QUALIFICATION}},
    {"evidence_packet": {"raw_evidence": {"capture_qualification": QUALIFICATION}}},
])
def test_nested_capture_qualification_prints_beside_card_without_changing_failure(tmp_path, detail):
    conn = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["https://example.test/a"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test/a")
    result = persist_result(
        conn, page_id, rule_id="color-contrast", criterion="1.4.3", result="FAIL",
        selector="#target", dom_snippet='<h2 id="target">Target</h2>',
        detail={"title": "Insufficient contrast", "fg_color": "#aaa", "bg_color": "#fff",
                "contrast_ratio": 2.32, **detail},
    )
    rendered = render_report_html(conn, scan_id)
    assert 'class="capture-qualification"' in rendered
    assert "Evidence capture qualification:" in rendered
    assert "Target is obstructed by an overlay" in rendered
    assert "9/9 sampled hit-test points blocked" in rendered
    assert "does not establish unobstructed target pixels" in rendered
    assert conn.execute("SELECT result FROM check_results WHERE id=?",
                        (result["check_result_id"],)).fetchone()[0] == "FAIL"
    assert conn.execute("SELECT status FROM findings WHERE id=?",
                        (result["finding_id"],)).fetchone()[0] == "OPEN"
    conn.close()


def test_successful_capture_does_not_generate_failure_disclosure():
    item = build_finding_presentation({
        "rule_id": "color-contrast", "selector": "#target", "wcag_criterion": "1.4.3",
        "url": "https://example.test/a", "status": "OPEN", "result": "FAIL",
        "dom_snippet": '<h2 id="target">Target</h2>',
        "detail": {"screenshot_capture": {"status": "captured", "usable": True,
                                          "reason": "All sampled points are visible"}},
    })
    assert item["capture_qualifications"] == []


def test_generic_model_error_is_not_mislabelled_as_failed_pixels():
    item = build_finding_presentation({
        "rule_id": "color-contrast", "selector": "#target", "wcag_criterion": "1.4.3",
        "url": "https://example.test/a", "status": "OPEN", "result": "FAIL",
        "dom_snippet": '<h2 id="target">Target</h2>',
        "detail": {"status": "ERROR", "reason": "Model transport failed"},
    })
    assert item["capture_qualifications"] == []


def test_scan_level_scope_and_reproduction_survive_actual_report_loading(tmp_path):
    conn = init_db(tmp_path / "audit.db")
    urls = ["https://example.test/a", "https://example.test/b"]
    scan_id = create_scan(conn, urls + ["https://example.test/unrelated"], {}, str(tmp_path))
    for url in urls + ["https://example.test/unrelated"]:
        create_page(conn, scan_id, url)
    persisted = persist_scan_result(
        conn, scan_id, rule_id="consistent-help", criterion="3.2.6", result="NEEDS_REVIEW",
        detail={"title": "Help placement differs", "description": "Compare recorded help",
                "page_items": [{"url": url, "help_link_location": "header"} for url in urls]},
    )
    findings, inconclusive, _, _ = _finding_data(conn, scan_id)
    context = _report_context(conn, scan_id, findings, inconclusive)
    row = next(item for item in context["manual_review_queue"]
               if item["rule_id"] == "consistent-help")
    assert row["page_count"] == 2
    assert row["page_urls"] == urls
    finding = next(item for item in context["findings"] if item["rule_id"] == "consistent-help")
    assert all(url in finding["reproduction_steps"] for url in urls)
    assert "unrelated" not in finding["reproduction_steps"]
    assert "Navigate to 'Cross-page'" not in finding["reproduction_steps"]
    stored = conn.execute("SELECT detail,result FROM scan_check_results WHERE id=?",
                          (persisted["scan_check_result_id"],)).fetchone()
    assert stored["result"] == "NEEDS_REVIEW"
    assert json.loads(stored["detail"])["affected_pages"] == urls
    conn.close()
