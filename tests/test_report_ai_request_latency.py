"""Report latency reflects sent inference attempts, including unsuccessful requests."""

import json

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _render_report_context, _report_context


def _add_run(conn, *, latency, cached=0, retried=0, parsed=None, state="COMPLETED"):
    conn.execute(
        "INSERT INTO ai_runs (scan_id, analyzer, rule_id, model_name, cache_hit, retried, "
        "latency_seconds, parsed_decision, final_state) VALUES "
        "(1, 'triage', 'image-alt', 'synthetic-model', ?, ?, ?, ?, ?)",
        (cached, retried, latency, json.dumps(parsed) if parsed is not None else None, state),
    )


def _scan(tmp_path):
    conn = init_db(tmp_path / "latency.db")
    conn.execute("INSERT INTO scans (id, urls, status) VALUES (1, '[]', 'COMPLETED')")
    return conn


def test_report_excludes_blocked_and_cached_latency_but_counts_sent_timeout(tmp_path):
    conn = _scan(tmp_path)
    for _ in range(14):
        _add_run(conn, latency=7, parsed={"_audit": {"request_sent": True}})
    _add_run(
        conn,
        latency=130.692,
        state="AI_ERROR",
        parsed={"_audit": {"request_sent": True}, "timed_out": True},
    )
    for _ in range(106):
        _add_run(
            conn,
            latency=0.125,
            retried=1,
            state="AI_ERROR",
            parsed={"_audit": {"request_sent": False}, "request_sent": True},
        )
    _add_run(conn, latency=55, cached=1, parsed={"_audit": {"request_sent": True}})

    context = _report_context(
        conn,
        1,
        findings=[],
        inconclusive=[],
        timings={
            "ai_inference_seconds": 252.4,
            "ai_suggestions_generated": 20,
            "ai_suggestions_displayed": 20,
        },
    )
    profile = context["scan_metrics"]["ai_request_profile"]
    metrics = context["ai_metrics"]
    assert profile["model_latency_seconds"] == metrics["summed_model_latency_seconds"] == 228.692
    assert profile["average_latency_seconds"] == 15.246
    assert profile["minimum_latency_seconds"] == 7
    assert profile["maximum_latency_seconds"] == 130.692
    assert profile["wall_clock_inference_seconds"] == 252.4
    assert metrics["wall_clock_inference_seconds"] == 252.4
    assert profile["retried_requests"] == 0
    assert metrics["blocked_without_request"] == 106
    assert metrics["timeout_count"] == 1
    assert metrics["failed_attempts"] == 1
    assert metrics["suggestions_generated"] == metrics["suggestions_displayed"] == 0
    assert metrics["legacy_generation_counters"] == {
        "ai_suggestions_generated": 20,
        "ai_suggestions_displayed": 20,
    }
    rendered = _render_report_context(context, report_detail="technical")
    assert "Appendix: AI tool health" in rendered
    assert "<strong>15</strong> sent attempts" in rendered
    assert "106 blocked before a request was sent" in rendered
    assert "0 fix snippets displayed" in rendered


@pytest.mark.parametrize(
    "timing_key",
    ["ai_inference_seconds", "ai_stage_seconds", "ai_pass_seconds"],
)
def test_request_latency_legacy_fallback_and_walltime_aliases(tmp_path, timing_key):
    conn = _scan(tmp_path)
    _add_run(conn, latency=2)
    _add_run(conn, latency=4, retried=1, parsed={"_audit": "historical"})
    _add_run(conn, latency=50, parsed={"request_sent": False})
    context = _report_context(
        conn,
        1,
        findings=[],
        inconclusive=[],
        timings={timing_key: 9},
    )
    profile = context["scan_metrics"]["ai_request_profile"]
    assert profile["model_latency_seconds"] == 6
    assert profile["average_latency_seconds"] == 3
    assert profile["minimum_latency_seconds"] == 2
    assert profile["maximum_latency_seconds"] == 4
    assert profile["retried_requests"] == 1
    assert profile["wall_clock_inference_seconds"] == 9


def test_no_sent_requests_has_no_request_latency(tmp_path):
    conn = _scan(tmp_path)
    _add_run(conn, latency=12, parsed={"_audit": {"request_sent": False}})
    _add_run(conn, latency=20, cached=1)
    context = _report_context(conn, 1, findings=[], inconclusive=[])
    profile = context["scan_metrics"]["ai_request_profile"]
    assert profile["model_latency_seconds"] == 0
    assert profile["average_latency_seconds"] == 0
    assert profile["minimum_latency_seconds"] == 0
    assert profile["maximum_latency_seconds"] == 0
