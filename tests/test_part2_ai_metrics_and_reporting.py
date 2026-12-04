"""Tests for Part 2: AI efficiency, metric reconciliation, and professional reporting.

Covers:
1. Metric reconciliation across PDF, HTML, and JSON.
2. AI call and inference counters (distinguishing requests, cache hits, prompts).
3. Exact model identity reporting.
4. AI cache reuse and invalidation across repeated components.
5. AI timeout and unavailable-model fallback to NEEDS_REVIEW.
6. Grouping genuinely equivalent review items across pages without Cartesian explosion.
7. Truthful finding statuses and verification state preservation.
8. Stable selector generation and WCAG 2.5.8 target size measurements/exceptions.
9. Reports generated with AI enabled vs disabled.
10. Generic operation across fixtures.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.decorative import classify_review_queue_images
from a11y_audit.ai.schemas import ImagePurposeDecision, TriageResult
from a11y_audit.ai.triage import triage_finding
from a11y_audit.checks.target_size import check_target_size
from a11y_audit.config import AppConfig
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db.models import init_db
from a11y_audit.evidence.packet import EvidencePacket
from a11y_audit.report.builder import _report_context, build_report
from tests.helpers import png_crop_b64


@pytest.fixture
def test_db(tmp_path: Path) -> sqlite3.Connection:
    """Create a temporary SQLite database initialized with schema."""
    db_file = tmp_path / "test_a11y.db"
    conn = init_db(db_file)
    conn.row_factory = sqlite3.Row
    return conn


def test_metric_reconciliation_total_criteria_and_outcomes(test_db: sqlite3.Connection) -> None:
    """Verify that all 55 criteria reconcile: executed + not_executed == 55 and outcomes sum up."""
    conn = test_db
    conn.execute(
        "INSERT INTO scans (id, urls, status) VALUES (1, 'https://example.com', 'completed')"
    )
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.com')")

    # Insert sample check results
    conn.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
        "VALUES (1, 'image-alt', '1.1.1', 'PASS', '{}')"
    )
    conn.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
        "VALUES (1, 'color-contrast', '1.4.3', 'FAIL', '{}')"
    )
    conn.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
        "VALUES (1, 'target-size', '2.5.8', 'PASS', '{}')"
    )
    conn.commit()

    matrix = build_matrix(conn, 1)
    assert len(matrix) == 55, "All 55 criteria must appear in matrix"

    context = _report_context(conn, 1, findings=[], inconclusive=[])
    auto_sum = context["automation_summary"]
    crit_met = context["criterion_metrics"]

    assert auto_sum["total_criteria"] == 55
    assert auto_sum["executed_count"] + auto_sum["not_executed_count"] == 55
    assert (
        auto_sum["outcome_pass"]
        + auto_sum["outcome_fail"]
        + auto_sum["outcome_review"]
        + auto_sum["outcome_na"]
        == auto_sum["executed_count"]
    )
    assert auto_sum["outcome_not_tested"] == auto_sum["not_executed_count"]
    assert crit_met["pass_count"] == auto_sum["outcome_pass"]
    assert crit_met["fail_count"] == auto_sum["outcome_fail"]
    assert crit_met["review_count"] == auto_sum["outcome_review"]


def test_ai_call_telemetry_counters_and_cache_hits(test_db: sqlite3.Connection) -> None:
    """Test AI wrapper telemetry: inferences, cache hits, prompts, and persistence."""
    conn = test_db
    conn.execute(
        "INSERT INTO scans (id, urls, status) VALUES (1, 'https://example.com', 'completed')"
    )
    conn.commit()
    config = AppConfig(model="qwen2.5:7b", vision_model="qwen2.5vl:7b")
    wrapper = AICallWrapper(config, conn=conn, scan_id=1)

    mock_resp = '{"verdict": "confirmed", "confidence": 0.95, "reason": "True barrier"}'
    wrapper.set_custom_caller(MagicMock(return_value=mock_resp))

    # Call 1: Cache Miss
    res1 = wrapper.ask(
        system="system prompt",
        user_text="user prompt 1",
        schema_cls=TriageResult,
        task_name="triage_task",
    )
    assert res1.cached is False
    assert wrapper.calls_made == 1
    assert wrapper.cache_hits == 0
    assert wrapper.cache_misses == 1
    assert wrapper.total_prompts == 1

    # Call 2: Cache Hit with same prompt
    res2 = wrapper.ask(
        system="system prompt",
        user_text="user prompt 1",
        schema_cls=TriageResult,
        task_name="triage_task",
    )
    assert res2.cached is True
    assert wrapper.calls_made == 1
    assert wrapper.cache_hits == 1
    assert wrapper.total_prompts == 2

    # Persist calls
    persisted = wrapper.persist_recorded_calls(conn, scan_id=1)
    assert persisted == 2

    rows = conn.execute("SELECT model_name, cache_hit FROM ai_runs WHERE scan_id = 1").fetchall()
    assert len(rows) == 2
    assert rows[0]["cache_hit"] == 0
    assert rows[1]["cache_hit"] == 1


def test_distinct_page_evidence_is_not_reused_in_review_queue(test_db: sqlite3.Connection) -> None:
    """Verify equivalent-looking images on different pages retain separate review evidence."""
    conn = test_db
    conn.execute(
        "INSERT INTO scans (id, urls, status) VALUES (1, 'https://example.com', 'completed')"
    )
    for i in range(1, 6):
        conn.execute(
            f"INSERT INTO pages (id, scan_id, url) VALUES ({i}, 1, 'https://example.com/p{i}')"
        )
        # 5 visually identical images still have distinct page context and element state.
        detail_json = json.dumps(
            {
                "html": '<img src="/assets/logo.png" alt="">',
                "src": "/assets/logo.png",
                "screenshot_crop_b64": png_crop_b64(),
                "width": 120,
                "height": 40,
                "surrounding_text": "Company home page",
                "parent_accessible_name": "Company home",
            }
        )
        conn.execute(
            f"INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail) "
            f"VALUES ({i}, {i}, 'alt-text-quality', '1.1.1', 'NEEDS_REVIEW', '{detail_json}')"
        )
    conn.commit()

    config = AppConfig(model="qwen2.5:7b", vision_model="qwen2.5vl:7b")
    wrapper = AICallWrapper(config, conn=conn, scan_id=1)

    mock_decision = ImagePurposeDecision(
        classification="informative",
        confidence=0.92,
        reason="Corporate brand logo conveying organization identity.",
        suggested_alt="Example Corp logo",
    )

    with patch(
        "a11y_audit.ai.decorative.classify_image_purpose", return_value=mock_decision
    ) as mock_call:
        stats = classify_review_queue_images(conn, scan_id=1, caller=wrapper)
        # Actual page URLs remain semantic evidence even when image pixels match.
        assert mock_call.call_count == 5
        assert {call.kwargs["evidence_metadata"]["page_url"]
                for call in mock_call.call_args_list} == {
                    f"https://example.com/p{i}" for i in range(1, 6)
                }
        assert stats["vision_classified"] == 5

    # Check that all 5 results received the classification and clean instruction
    results = conn.execute(
        "SELECT detail, result FROM check_results WHERE rule_id = 'alt-text-quality'"
    ).fetchall()
    assert len(results) == 5
    for r in results:
        assert r["result"] == "NEEDS_REVIEW"
        d = json.loads(r["detail"])
        assert d["ai_classification"] == "informative"
        assert d["ai_reason"] == "Corporate brand logo conveying organization identity."
        assert d["human_check"].startswith("Manually inspect the image")
        # No duplicate reasoning in observations
        assert len(d["observations"]) == 1
        assert "AI classification: informative" in d["observations"][0]


def test_triage_deduplication_and_model_reporting(test_db: sqlite3.Connection) -> None:
    """Verify triage finding strips ephemeral finding_id and records exact model tag."""
    config = AppConfig(model="qwen2.5:7b", vision_model="qwen2.5vl:7b")
    wrapper = AICallWrapper(config)

    mock_resp = json.dumps({
        "verdict": "LIKELY_FALSE_POSITIVE", "confidence": 0.90,
        "reasoning": "Nav link", "evidence_used": ["computed", "target_html"],
        "false_positive_reason": "Navigation context", "root_cause": None,
        "remediation": None, "manual_review_required": False, "wcag_relevance": "2.4.4",
    })
    wrapper.set_custom_caller(MagicMock(return_value=mock_resp))

    from a11y_audit.ai.schemas import ComputedProperties

    comp = ComputedProperties(
        color="rgb(0, 0, 255)",
        parent_text_color="rgb(0, 0, 0)",
        role="link",
        is_inside_nav_or_footer=True,
        is_inside_text_block=False,
    )

    packet1 = EvidencePacket(
        finding_id="A11Y-2026-000101",
        wcag="2.4.4",
        rule="link-button-clarity",
        page_url="https://example.com/page1",
        target_html="<a href='/details'>View more</a>",
        ancestor_chain=["main", "section"],
        computed=comp,
    )
    res1 = triage_finding(wrapper, packet1)
    assert res1.verdict == "likely_false_positive"
    assert res1.model_name == "qwen2.5:7b"

    # A different page context is distinct evidence and must not reuse the prior result.
    packet2 = EvidencePacket(
        finding_id="A11Y-2026-000999",
        wcag="2.4.4",
        rule="link-button-clarity",
        page_url="https://example.com/page2",
        target_html="<a href='/details'>View more</a>",
        ancestor_chain=["main", "section"],
        computed=comp,
    )
    res2 = triage_finding(wrapper, packet2)
    # A matching component on a different page still has different evidence.
    assert wrapper.calls_made == 2
    assert wrapper.cache_hits == 0
    assert res2.verdict == "likely_false_positive"
    assert triage_finding(wrapper, packet2).verdict == "likely_false_positive"
    assert wrapper.calls_made == 2 and wrapper.cache_hits == 1


def test_target_size_stable_selectors_and_exceptions() -> None:
    """Test WCAG 2.5.8 target size logic with inline exception and stable selector."""
    mock_page = MagicMock()
    # Mock targets: 1 small standalone button, 1 small inline link (passes under inline exception)
    mock_page.evaluate.return_value = [
        {
            "index": 0,
            "selector": "a[href='/privacy']",
            "tag": "a",
            "text": "Privacy Policy",
            "rect": {
                "left": 10,
                "top": 10,
                "right": 25,
                "bottom": 25,
                "width": 15.0,
                "height": 15.0,
            },
            "inlineException": True,
            "spacingException": False,
        },
        {
            "index": 1,
            "selector": "#submit-btn",
            "tag": "button",
            "text": "Go",
            "rect": {
                "left": 50,
                "top": 50,
                "right": 66,
                "bottom": 66,
                "width": 16.0,
                "height": 16.0,
            },
            "inlineException": False,
            "spacingException": False,
        },
    ]

    results = check_target_size(mock_page, conn=None, page_id=1)
    assert len(results) == 2
    # First item passes due to inline exception
    assert results[0]["result"] == "PASS"
    assert results[0]["selector"] == "a[href='/privacy']"
    assert results[0]["detail"]["target_measurements"]["inline_exception"] is True

    # Second item fails (button under 24px without exception)
    assert results[1]["result"] == "FAIL"
    assert results[1]["selector"] == "#submit-btn"
    assert results[1]["detail"]["target_measurements"]["width"] == 16.0


def test_report_export_canonical_pdf_html_json(tmp_path: Path, test_db: sqlite3.Connection) -> None:
    """Verify build_report writes PDF, HTML, and canonical JSON from the same data model."""
    conn = test_db
    conn.execute(
        "INSERT INTO scans (id, urls, status) VALUES (1, 'https://example.com', 'completed')"
    )
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.com')")
    conn.commit()

    pdf_path = tmp_path / "test_report.pdf"
    with patch("a11y_audit.report.builder.export_pdf") as mock_pdf:
        build_report(conn, 1, pdf_path)
        mock_pdf.assert_called_once()

    html_path = pdf_path.with_suffix(".html")
    json_path = pdf_path.with_suffix(".json")

    assert html_path.exists()
    assert json_path.exists()

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert "automation_summary" in data
    assert "criterion_metrics" in data
    assert "ai_metrics" in data
    assert data["automation_summary"]["total_criteria"] == 55
