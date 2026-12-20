"""Browser-to-report regressions for AI advice and deterministic provider isolation."""

import csv
import json

import pytest
from pypdf import PdfReader

from a11y_audit.config import AppConfig
from a11y_audit.db.models import get_connection
from a11y_audit.scan import run_scan


@pytest.mark.parametrize("mode", ["deterministic", "full"])
def test_advisory_false_positive_cannot_hide_a_detector_failure(tmp_path, monkeypatch, mode):
    from a11y_audit.ai.schemas import TriageResult
    from a11y_audit.checks._common import persist_result
    from a11y_audit.crawler.execution import mark_execution_stage

    url = "https://pipeline-fixture.test/page"
    markup = (
        '<!doctype html><html lang="en"><head><title>Advisory fixture</title></head>'
        "<body><main><h1>Advisory fixture</h1><p>Read "
        '<a id="target" href="/help" style="text-decoration:none;color:#777">help</a>'
        "</p></main></body></html>"
    )

    def load(context, requested, *args, **kwargs):
        context.route(
            "**/*", lambda route: route.fulfill(status=200, content_type="text/html", body=markup)
        )
        page = context.new_page()
        page.goto(requested)
        return page

    def checks(page, conn, page_id, *args, execution=None, **kwargs):
        persist_result(
            conn,
            page_id,
            rule_id="color-alone",
            result="FAIL",
            selector="#target",
            criterion="1.4.1",
            detail={
                "title": "Observed link lacks an additional visual cue",
                "html": '<a id="target" href="/help">help</a>',
                "description": "Synthetic detector observation for pipeline isolation.",
            },
        )
        conn.execute("UPDATE pages SET render_quality='OK' WHERE id=?", (page_id,))
        if execution is not None:
            execution["render_quality"] = "OK"
            mark_execution_stage(execution, "deterministic_pipeline")

    triaged = []

    def triage(caller, packets, **kwargs):
        triaged.extend(packets)
        return {
            p.finding_id: TriageResult(
                verdict="likely_false_positive",
                confidence=0.99,
                reason="Synthetic model advisory used only to test outcome isolation.",
                source="ai-triage",
                model_name="fixture-model",
                ai_status="COMPLETED",
            )
            for p in packets
        }

    def forbidden(*args, **kwargs):
        raise AssertionError("Test must not contact an AI provider")

    monkeypatch.setattr("a11y_audit.scan.discover", lambda *args, **kwargs: [url])
    monkeypatch.setattr("a11y_audit.scan.load_page", load)
    monkeypatch.setattr("a11y_audit.scan._run_deterministic", checks)
    monkeypatch.setattr("a11y_audit.ai.triage.batch_triage_packets", triage)
    monkeypatch.setattr("a11y_audit.ai.ollama_client.OllamaClient.request_content", forbidden)
    monkeypatch.setattr("a11y_audit.ai.ollama_client.OllamaClient.ensure_model", forbidden)
    report = tmp_path / "report.pdf"
    config = AppConfig(database_path=str(tmp_path / "audit.db"), ai_max_inference_calls=0,
                       minimum_rendered_text_characters=0)
    result = run_scan(
        [url],
        config,
        authorized={"pipeline-fixture.test"},
        output_dir=tmp_path / "output",
        report_path=report,
        mode=mode,
    )
    assert bool(triaged) == (mode == "full")
    with get_connection(config.database_path) as conn:
        row = conn.execute(
            "SELECT f.finding_status,cr.result FROM findings f "
            "JOIN check_results cr ON cr.id=f.check_result_id "
            "WHERE f.rule_id='color-alone'"
        ).fetchone()
        assert row["finding_status"] == "OPEN" and row["result"] == "FAIL"
    payload = json.loads(report.with_suffix(".json").read_text(encoding="utf-8"))
    finding = next(f for f in payload["findings"] if f["rule_id"] == "color-alone")
    assert finding["finding_status"] == "OPEN"
    assert not payload["likely_false_positives"]
    assert (
        next(r for r in payload["coverage_matrix"] if r["criterion"] == "1.4.1")["audit_outcome"]
        == "FAIL"
    )
    assert payload["ai_advisories"]["generated"] == int(mode == "full")
    assert payload["ai_advisories"]["review_decisions"] == 0
    assert payload["page_execution_summary"]["fully_audited"] == 1
    assert payload["screenshot_accounting"]["reconciles"]
    with report.with_suffix(".jira.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert any("color-alone" in str(row) for row in csv.DictReader(handle))
    html = report.with_suffix(".html").read_text(encoding="utf-8")
    text = "\n".join(page.extract_text() or "" for page in PdfReader(report).pages)
    assert f'id="finding-{finding["id"]}"' in html
    assert finding["title"] in html
    assert finding["id"] in text and "OPEN" in text
    printed = " ".join(text.split())
    assert f"AI advisories: {payload['report_metrics']['advisories']} displayed" in printed
    assert "1 full automated pipeline completed" in printed
    assert result.timings["ai_requests_sent"] == 0
