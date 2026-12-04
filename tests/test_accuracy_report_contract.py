"""Public exports share canonical state and retain uncertain occurrence evidence."""

import json

import pytest

from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.lifecycle import transition_finding
from a11y_audit.report.builder import build_finding_presentation, build_manual_review_queue
from a11y_audit.report.privacy import public_report_data


def _finding_database(tmp_path):
    conn = init_db(tmp_path / "finding.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, "https://example.com")
    check_id = repo.add_check_result(
        conn, page_id, "button-name", "FAIL", 1.0, '{"selector":"#save"}', "4.1.2"
    )
    finding_id = repo.add_finding(
        conn,
        "save-button",
        "Button has no accessible name",
        check_result_id=check_id,
        rule_id="button-name",
        selector="#save",
        wcag_criterion="4.1.2",
        severity="HIGH",
        description="The Save button has no programmatic name.",
        recommendation="Provide an accessible name describing the Save action.",
        dom_snippet='<button id="save"></button>',
        confidence=1.0,
    )
    return conn, scan_id, finding_id


def test_human_confirmed_state_overrides_stale_ai_dismissal(tmp_path):
    from a11y_audit.report.builder import _finding_data

    conn, scan_id, finding_id = _finding_database(tmp_path)
    transition_finding(
        conn,
        finding_id,
        finding_status="FALSE_POSITIVE",
        actor="ai-triage",
        reason="Initial assessment",
    )
    conn.execute(
        "UPDATE findings SET triage_verdict='likely_false_positive' WHERE id=?", (finding_id,)
    )
    transition_finding(
        conn,
        finding_id,
        finding_status="CONFIRMED",
        actor="auditor",
        reason="Missing name confirmed in browser",
    )
    active, _, false_positives, _ = _finding_data(conn, scan_id)
    assert len(active) == 1 and false_positives == []
    assert active[0]["finding_status"] == "CONFIRMED"
    assert active[0]["confidence"] is None
    assert active[0]["recorded_confidence"] == 1.0
    matrix = {item["criterion"]: item for item in build_matrix(conn, scan_id)}
    assert matrix["4.1.2"]["audit_outcome"] == "FAIL"
    conn.close()


def test_incomplete_presentation_never_silently_removes_detected_finding(tmp_path, monkeypatch):
    import a11y_audit.report.builder as builder

    conn, scan_id, _ = _finding_database(tmp_path)
    monkeypatch.setattr(builder, "validate_finding_quality", lambda finding: (False, []))
    active = builder._finding_data(conn, scan_id)[0]
    assert len(active) == 1
    assert active[0]["quality_warning"]
    conn.close()


def test_unparsed_pdf_does_not_invent_metadata_failures_or_execution(tmp_path):
    conn = init_db(tmp_path / "unparsed.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    conn.execute(
        "INSERT INTO document_audits(scan_id,url,file_size_bytes,raw_details) VALUES(?,?,?,?)",
        (
            scan_id,
            "https://example.com/broken.pdf",
            1024,
            json.dumps(
                {
                    "summary": {
                        "fetch_status": "COMPLETED",
                        "parse_status": "FAILED",
                        "status": "NOT_TESTED",
                        "accessibility_status": "NOT_TESTED",
                        "error": "Unreadable PDF",
                    },
                    "findings": [],
                }
            ),
        ),
    )
    matrix = {item["criterion"]: item for item in build_matrix(conn, scan_id)}
    for criterion in ("1.3.1", "2.4.2", "3.1.1", "4.1.2"):
        assert matrix[criterion]["audit_outcome"] == "NOT_TESTED"
        assert matrix[criterion]["pages_executed"] == 0
    conn.close()


def test_preview_success_never_resolves_a_finding():
    item = build_finding_presentation(
        {
            "rule_id": "button-name",
            "selector": "#save",
            "status": "OPEN",
            "finding_status": "OPEN",
            "remediation_status": "SUGGESTED",
            "verification_status": "NOT_VERIFIED",
            "recommendation": "Name the Save button.",
            "remediation_verification": json.dumps(
                {
                    "status": "PASS",
                    "verified_by_rescan": True,
                    "validation_scope": "browser_snapshot",
                    "source_applied": False,
                }
            ),
        }
    )
    assert item["finding_status"] == "OPEN"
    assert item["remediation_status"] == "SUGGESTED"
    assert item["verification_status"] == "NOT_VERIFIED"
    assert item["preview_verification"]["status"] == "PASS"
    assert item["preview_verification"]["scope"] == "temporary_browser_preview"


def test_report_boundary_removes_credentials_and_internal_configuration():
    raw = {
        "scan": {
            "output_dir": r"G:\private\audit",
            "config_json": json.dumps(
                {
                    "ai_analysis_enabled": True,
                    "hosted_vision_api_key": "very-private-key",
                    "ollama_url": "http://internal-host:11434",
                    "database_path": "/private/data.db",
                }
            ),
        },
        "evidence": {
            "url": "https://user:password@example.com/a?token=secret",
            "raw_detail": json.dumps({"api_key": "also-private"}),
        },
    }
    result = public_report_data(raw)
    text = json.dumps(result)
    for secret in (
        "very-private-key",
        "internal-host",
        "private/data.db",
        "also-private",
        "user:password",
        "token=secret",
        "G:\\\\private",
    ):
        assert secret not in text
    assert json.loads(result["scan"]["config_json"])["ai_analysis_enabled"] is True
    assert raw["scan"]["output_dir"] == r"G:\private\audit"


def test_review_group_retains_mixed_capture_failures_and_selectors():
    items = [
        {
            "id": index,
            "criterion": "1.1.1",
            "rule_id": "alt-text-quality",
            "detail": "Same unresolved purpose",
            "url": f"https://example.com/{index}",
            "selector": f"#image{index}",
            "pixels_captured": index == 0,
            "capture_failure_reason": None if index == 0 else "Capture timed out",
        }
        for index in range(2)
    ]
    queue = build_manual_review_queue(items, [])
    assert len(queue) == 1
    assert len(queue[0]["occurrences"]) == 2
    assert queue[0]["pixels_captured"] is None
    assert "Capture timed out" in queue[0]["all_failure_reasons"]
    assert set(queue[0]["selectors"]) == {"#image0", "#image1"}


def test_report_redacts_nested_json_input_values_headers_and_cross_platform_paths():
    raw = {
        "dom_snippet": (
            '<input type="password" value="PRIVATE_PASSWORD"><textarea>PRIVATE_TEXT</textarea>'
        ),
        "response_json": '{"access_token":"PRIVATE_TOKEN"}',
        "error": "Authorization: Bearer PRIVATE_BEARER",
        "paths": ["/home/auditor/private/session.json", r"\\server\private\session.json"],
    }
    text = json.dumps(public_report_data(raw))
    assert all(
        secret not in text
        for secret in (
            "PRIVATE_PASSWORD",
            "PRIVATE_TEXT",
            "PRIVATE_TOKEN",
            "PRIVATE_BEARER",
            "session.json",
        )
    )


def test_password_markup_cannot_bypass_redaction_with_quoted_brackets_or_data_type():
    for markup in (
        '<input type="password" value="PREFIX>PRIVATE_SUFFIX">',
        '<input data-type="button" type="password" value="PRIVATE_PASSWORD">',
        '<input type="password" type="button" value="PRIVATE_PASSWORD">',
    ):
        assert "PRIVATE_" not in public_report_data(markup)


def test_rule_queue_keeps_distinct_review_causes_inside_one_group():
    items = [
        {
            "id": index,
            "criterion": "1.1.1",
            "rule_id": "alt-text-quality",
            "detail": reason,
            "url": "https://example.com",
            "selector": f"#image{index}",
        }
        for index, reason in enumerate(("Pixels unavailable", "Conflicting image purpose"))
    ]
    queue = build_manual_review_queue(items, [])
    assert len(queue) == 1
    assert {o["description"] for o in queue[0]["occurrences"]} == {
        "Pixels unavailable",
        "Conflicting image purpose",
    }
    assert {o["selector"] for o in queue[0]["occurrences"]} == {"#image0", "#image1"}


def test_report_scope_uses_all_recorded_url_candidates(tmp_path):
    from a11y_audit.crawler.ledger import persist_crawl_ledger
    from a11y_audit.report.builder import _report_context

    conn, scan_id, _ = _finding_database(tmp_path)
    persist_crawl_ledger(
        conn,
        scan_id,
        [
            {"url": "https://example.com", "state": "INSPECTED", "reason": "Checks completed"},
            {"url": "https://example.com/extra", "state": "SKIPPED", "reason": "Page limit"},
        ],
    )
    context = _report_context(conn, scan_id, [], [])
    assert "2 URL candidates recorded" in context["crawl_scope_label"]
    assert context["page_execution_summary"]["fully_audited"] == 0
    assert "0 historical completeness unknown" not in context["crawl_scope_label"]
    if context["page_execution_summary"]["unknown"]:
        assert "completeness unknown for" in context["crawl_scope_label"]
    assert context["confidence_and_limitations"]["page_set_summary"] == context["crawl_scope_label"]
    conn.close()


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@", "\t=", "\n+"])
def test_jira_export_neutralizes_untrusted_formula_cells_without_mutating_findings(
    tmp_path, prefix
):
    import csv

    from a11y_audit.report.builder import export_jira_csv

    text = prefix + "UNTRUSTED()"
    findings = [{"id": "A11Y-1", "selector": text, "suggested_fix": text, "journey": text}]
    destination = export_jira_csv(findings, tmp_path / "jira.csv")
    with destination.open(newline="", encoding="utf-8") as handle:
        row = next(csv.DictReader(handle))
    for key in ("selector", "fix", "journey"):
        assert row[key].startswith("'")
        assert row[key][1:].lstrip() == text.lstrip()
    assert findings[0]["selector"] == text
