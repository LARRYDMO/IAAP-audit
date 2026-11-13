"""Regression contracts for advisory isolation and durable capture failures."""

import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from a11y_audit.ai.analyzers import AIAnalyzers, Candidate, _is_undecided
from a11y_audit.ai.ollama_client import OllamaClient
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.evidence.capture import capture_page
from a11y_audit.remediation.framework_detect import detect_framework
from a11y_audit.remediation.suggest import suggest_finding


@pytest.fixture
def db(tmp_path):
    conn = init_db(":memory:")
    scan = repo.create_scan(conn, ["https://fixture.test/"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://fixture.test/")
    yield conn, scan, page
    conn.close()


def test_confirmed_missing_name_uses_deterministic_advice_without_inference():
    client = Mock()
    result = suggest_finding(
        {
            "id": 19,
            "rule_id": "button-name",
            "result": "FAIL",
            "selector": "#empty",
            "dom_snippet": '<button id="empty"></button>',
        },
        detect_framework(""),
        client,
    )
    client.suggest.assert_not_called()
    assert result.recommendation.recommended_change


def test_hidden_capture_has_a_durable_non_success_record(db, tmp_path):
    conn, scan, pid = db
    locator = Mock()
    locator.count.return_value = 1
    locator.is_visible.return_value = False
    page = Mock(url="https://fixture.test/", viewport_size={"width": 800, "height": 600})
    page.locator.return_value = locator
    capture_page(
        page,
        tmp_path,
        scan,
        pid,
        conn,
        [{"selector": "#hidden", "html": '<div hidden id="hidden"></div>'}],
        include_page_artifacts=False,
    )
    records = [
        json.loads(row[0])
        for row in conn.execute(
            "SELECT content FROM evidence WHERE evidence_type='capture_attempt'"
        )
    ]
    assert records and all(r["status"] != "CAPTURED" for r in records)
    assert records[0]["page_id"] == pid and records[0]["reason"]


def test_nested_axe_target_never_captures_an_outer_document_match(db, tmp_path):
    conn, scan, pid = db
    page = Mock(url="https://fixture.test/")
    capture_page(
        page,
        tmp_path,
        scan,
        pid,
        conn,
        [
            {
                "selector": "#inside",
                "selector_supported": False,
                "target_path": ["iframe", "#inside"],
                "html": '<button id="inside">x</button>',
            }
        ],
        include_page_artifacts=False,
        redact_evidence=False,
    )
    page.locator.assert_not_called()
    record = conn.execute(
        "SELECT content FROM evidence WHERE evidence_type='capture_attempt'"
    ).fetchone()
    assert json.loads(record[0])["status"] == "UNSUPPORTED"


def test_not_applicable_is_not_an_ai_candidate_but_review_is():
    assert not _is_undecided({"result": "NOT_APPLICABLE"})
    assert _is_undecided({"result": "NEEDS_REVIEW"})


def test_legacy_analyzer_cannot_use_another_pages_evidence(db):
    conn, scan, pid = db
    other = repo.create_page(conn, scan, "https://fixture.test/other")
    eid = repo.add_evidence(conn, "dom_snippet", page_id=other, content='<img alt="chart">')
    client = Mock()
    client.decide_with_metadata.side_effect = AssertionError("Foreign page evidence reached model")
    result = AIAnalyzers(client, conn).analyze_alt_text(
        pid,
        [
            {
                "tag": "img",
                "alt": "chart",
                "selector": "#chart",
                "result": "INCONCLUSIVE",
                "element_html": '<img id="chart" alt="chart">',
                "evidence_refs": [f"evidence:{eid}"],
            }
        ],
    )[0]
    assert result.decision == "INCONCLUSIVE"
    client.decide_with_metadata.assert_not_called()


def test_legacy_cache_key_changes_with_evidence_and_model(db):
    conn, _, _ = db
    candidate = Candidate(
        "alt-text-quality", "1.1.1", "<img>", "context", "{}", "review", ("evidence:1",), "#a"
    )
    changed = Candidate(
        "alt-text-quality", "1.1.1", "<img>", "context", "{}", "review", ("evidence:2",), "#a"
    )
    assert candidate.cache_key() != changed.cache_key()
    first = AIAnalyzers(SimpleNamespace(config=AppConfig(model="model-a")), conn)
    second = AIAnalyzers(SimpleNamespace(config=AppConfig(model="model-b")), conn)
    assert first._cache_key(candidate) != second._cache_key(candidate)


def test_direct_ollama_api_also_respects_zero_scan_budget(monkeypatch):
    client = OllamaClient(AppConfig(ai_max_inference_calls=0, ai_model_preflight=False))
    post = Mock(side_effect=AssertionError("Zero budget sent an inference"))
    monkeypatch.setattr(client, "_post", post)
    assert client.decide("system", "candidate").decision == "INCONCLUSIVE"
    assert client.suggest("system", "candidate") is None
    post.assert_not_called()


def test_contrast_rationale_cannot_invent_default_measurements():
    from a11y_audit.decision.severity_rubric import evaluate_element_rubric

    _, _, factors = evaluate_element_rubric("contextual-contrast", "<span>text</span>", "#text")
    assert "#000614" not in factors["rationale"]
    assert "1.08" not in factors["rationale"]
    assert "not recorded" in factors["rationale"].lower()


def test_authoritative_merge_keeps_the_observation_and_rule_together():
    from a11y_audit.decision.fingerprint import merge_same_element_duplicates

    custom = {
        "rule_id": "contextual-contrast",
        "selector": "#same",
        "url": "https://fixture.test/",
        "detail": {"contrast_ratio": 2.0},
        "description": "custom observation",
    }
    axe = {
        **custom,
        "rule_id": "color-contrast",
        "detail": {"contrast_ratio": 2.5},
        "description": "axe observation",
    }
    result = merge_same_element_duplicates([custom, axe])[0]
    assert result["rule_id"] == "color-contrast"
    assert result["detail"] == axe["detail"]
    assert result["description"] == axe["description"]


def test_advisory_review_cannot_change_detector_or_lifecycle(db):
    from a11y_audit.ai.advisories import load_advisories, record_advisory, review_advisory
    from a11y_audit.decision.lifecycle import get_finding_lifecycle

    conn, scan, pid = db
    check = repo.add_check_result(conn, pid, "button-name", "FAIL")
    finding = repo.add_finding(
        conn,
        "advisory-fixture",
        "Unnamed button",
        check_result_id=check,
        rule_id="button-name",
        selector="#a",
    )
    evidence = repo.add_evidence(
        conn, "check_detail", finding_id=finding, page_id=pid, content="Observed unnamed button"
    )
    advisory = record_advisory(
        conn,
        finding,
        kind="triage",
        suggestion={"verdict": "likely_false_positive"},
        evidence_ids=[evidence],
    )
    before = load_advisories(conn, scan)
    assert before["state_counts"] == {"PENDING_REVIEW": 1}
    assert before["review_decisions"] == 0
    review_advisory(
        conn,
        advisory,
        "ACCEPTED",
        reviewer="Fixture reviewer",
        reason="Accept advice for this synthetic test only",
    )
    assert load_advisories(conn, scan)["state_counts"] == {"ACCEPTED": 1}
    assert (
        conn.execute("SELECT result FROM check_results WHERE id=?", (check,)).fetchone()[0]
        == "FAIL"
    )
    assert (
        get_finding_lifecycle(
            conn.execute("SELECT * FROM findings WHERE id=?", (finding,)).fetchone()
        )["finding_status"]
        == "OPEN"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("ai_max_inference_calls", -1),
        ("page_timeout_ms", 0),
        ("max_pages_per_site", 0),
        ("max_depth", -1),
        ("confidence_threshold", 1.1),
        ("ai_max_output_tokens", 0),
        ("ai_max_input_characters", 999),
        ("ai_budget_seconds", float("nan")),
    ],
)
def test_invalid_runtime_bounds_are_rejected_at_startup(field, value):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AppConfig(**{field: value})


def test_execution_summary_does_not_promote_error_pending_or_axe_only(db):
    from a11y_audit.crawler.execution import (
        begin_page_execution,
        load_page_execution,
        mark_execution_stage,
        record_page_execution,
        summarize_page_execution,
    )

    conn, scan, pid = db
    full = begin_page_execution(
        scan, pid, "https://fixture.test/", mode="deterministic", required_stages=["checks"]
    )
    full.update(loaded=True, render_quality="OK", status="completed")
    mark_execution_stage(full, "checks")
    record_page_execution(conn, scan, pid, full)
    conn.execute("UPDATE pages SET status='completed',render_quality='OK' WHERE id=?", (pid,))
    partial_pid = repo.create_page(conn, scan, "https://fixture.test/partial")
    partial = begin_page_execution(
        scan,
        partial_pid,
        "https://fixture.test/partial",
        mode="axe-only",
        required_stages=["checks"],
    )
    partial.update(loaded=True, render_quality="OK", status="completed")
    mark_execution_stage(partial, "checks")
    record_page_execution(conn, scan, partial_pid, partial)
    conn.execute("UPDATE pages SET status='completed' WHERE id=?", (partial_pid,))
    failed = repo.create_page(conn, scan, "https://fixture.test/failed")
    conn.execute(
        "UPDATE pages SET status='error',render_quality='BLOCKED_ERROR' WHERE id=?", (failed,)
    )
    repo.create_page(conn, scan, "https://fixture.test/pending")
    summary = summarize_page_execution(load_page_execution(conn, scan), 5)
    assert summary["fully_audited"] == summary["partially_audited"] == summary["failed"] == 1
    assert summary["not_attempted"] == 1
    assert summary["attempted"] == 3 and summary["loaded"] == 2


def test_unrelated_legacy_review_decisions_are_not_counted_as_this_scans_acceptances(db):
    from a11y_audit.ai.manual_review import log_human_decision
    from a11y_audit.report.builder import _report_context

    conn, scan, _ = db
    log_human_decision(conn, "some-other-review", "ACCEPT", reviewer="Fixture reviewer")
    context = _report_context(conn, scan, [], [])
    assert context["ai_metrics"]["suggestions_accepted"] == 0


def test_document_bytes_without_parse_or_check_proof_are_not_an_audited_document(db):
    from a11y_audit.checks.pdf_checker import load_pdf_stage_counts

    conn, scan, _ = db
    conn.execute(
        "INSERT INTO document_audits(scan_id,url,file_size_bytes,raw_details) VALUES (?,?,?,?)",
        (scan, "https://fixture.test/legacy.pdf", 1000, "{}"),
    )
    counts = load_pdf_stage_counts(conn, scan)
    assert counts["total"] == 1
    assert counts["parsed"] == counts["checks_completed"] == 0


@pytest.mark.parametrize("fetch,parse", [("FAILED", "NOT_TESTED"), ("COMPLETED", "FAILED")])
def test_unparsed_document_cannot_claim_image_only_content(db, fetch, parse):
    from a11y_audit.report.builder import _report_context, render_report_html

    conn, scan, pid = db
    conn.execute(
        "INSERT INTO document_audits(scan_id,page_id,url,file_size_bytes,is_image_only,"
        "raw_details) VALUES (?,?,?,?,?,?)",
        (scan, pid, "https://fixture.test/unparsed.pdf", 0 if fetch == "FAILED" else 80, 1,
         json.dumps({"summary": {"fetch_status": fetch, "parse_status": parse,
                                  "accessibility_status": "NOT_TESTED"}})),
    )
    context = _report_context(conn, scan, [], [])
    document = context["document_audits"][0]
    assert document["audit_outcome"] == "NOT_TESTED"
    assert document["is_image_only"] is None
    html = render_report_html(conn, scan)
    assert '>Image-only</span>' not in html


def test_parsed_document_preserves_false_database_flags(db):
    from a11y_audit.report.builder import _report_context

    conn, scan, pid = db
    conn.execute(
        "INSERT INTO document_audits(scan_id,page_id,url,file_size_bytes,is_image_only,"
        "is_tagged,has_title,display_doc_title,forms_have_tooltips,has_bookmarks,page_count,"
        "raw_details) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (scan, pid, "https://fixture.test/text.pdf", 500, 0, 0, 0, 0, 0, 0, 25,
         json.dumps({"summary": {"fetch_status": "COMPLETED", "parse_status": "COMPLETED",
             "accessibility_status": "COMPLETED", "form_field_count": 1}})),
    )
    document = _report_context(conn, scan, [], [])["document_audits"][0]
    assert document["is_image_only"] is False
    assert document["is_tagged"] is False
    assert document["bookmarks_display"] == "Missing"
    issues = " ".join(document["issues_list"])
    for expected in ("Untagged", "Missing /Title", "Form field missing", "lacks bookmarks"):
        assert expected in issues
