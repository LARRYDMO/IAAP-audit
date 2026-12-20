"""Tests verifying AI resolution rate, calls, cache hits, runtime, ai_error count,
and criterion-level pass rate in the report header and summary.
"""

import json
import sqlite3
from pathlib import Path

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_finding, create_page, create_scan
from a11y_audit.decision.lifecycle import transition_finding
from a11y_audit.report.builder import render_report_html


def test_report_header_and_summary_contains_ai_and_criterion_metrics(tmp_path: Path):
    """Report header and executive summary must display AI stats and criterion pass rates."""
    conn: sqlite3.Connection = init_db(tmp_path / "header_summary_test.db")
    scan_id = create_scan(
        conn,
        ["https://example.test"],
        {"target_criteria": ["1.1.1", "1.4.3", "2.1.1"]},
        str(tmp_path),
    )
    # Set runtime in scans table
    conn.execute(
        "UPDATE scans SET runtime_seconds = 42.50 WHERE id = ?",
        (scan_id,),
    )
    page_id = create_page(conn, scan_id, "https://example.test")

    # Check 1: 1.1.1 PASS
    add_check_result(conn, page_id, "image-alt", "PASS", 1.0, "{}", "1.1.1")

    # Check 2: 1.4.3 FAIL with finding
    cr_fail = add_check_result(
        conn,
        page_id,
        "color-alone",
        "FAIL",
        1.0,
        json.dumps({"description": "Link distinguished only by color"}),
        "1.4.3",
    )
    f1 = add_finding(
        conn,
        "fp1",
        "Link distinguished only by color",
        check_result_id=cr_fail,
        severity="HIGH",
        wcag_criterion="1.4.3",
        rule_id="color-alone",
        public_id="A11Y-2026-000001",
        source="ai-triage",
    )
    # Triaged as false positive
    conn.execute(
        """
        UPDATE findings
        SET status = 'LIKELY_FALSE_POSITIVE', triage_verdict = 'likely_false_positive',
            triage_confidence = 0.95, triage_reason = 'Surrounded by underline'
        WHERE id = ?
        """,
        (f1,),
    )
    transition_finding(
        conn,
        f1,
        finding_status="FALSE_POSITIVE",
        actor="ai-triage",
        reason="Surrounded by underline",
    )

    # Check 3: 2.1.1 FAIL with finding triaged as confirmed
    cr_fail2 = add_check_result(conn, page_id, "keyboard-reachable", "FAIL", 1.0, "{}", "2.1.1")
    f2 = add_finding(
        conn,
        "fp2",
        "Control not reachable by keyboard",
        check_result_id=cr_fail2,
        severity="CRITICAL",
        wcag_criterion="2.1.1",
        rule_id="keyboard-reachable",
        public_id="A11Y-2026-000002",
        source="ai-triage",
    )
    conn.execute(
        """
        UPDATE findings
        SET triage_verdict = 'confirmed', triage_confidence = 0.90
        WHERE id = ?
        """,
        (f2,),
    )

    # Record AI runs: 2 model calls, 1 cache hit, 1 ai_error
    conn.execute(
        """
        INSERT INTO ai_runs (
            scan_id, analyzer, rule_id, model_name, prompt_version,
            raw_model_output, parsed_decision, confidence, final_state,
            cache_hit, malformed, latency_seconds
        ) VALUES
        (?, 'triage', 'color-alone', 'qwen2.5:7b', 'v1', '{}', '{}', 0.95, 'COMPLETED', 0, 0, 1.2),
        (?, 'triage', 'keyboard-reachable', 'qwen2.5:7b',
         'v1', '{}', '{}', 0.90, 'COMPLETED', 0, 0, 1.4),
        (?, 'triage', 'color-alone', 'qwen2.5:7b', 'v1', '{}', '{}', 0.95, 'COMPLETED', 1, 0, 0.0),
        (?, 'triage', 'bad-syntax', 'qwen2.5:7b', 'v1', 'err', '{}', 0.0, 'ERROR', 0, 1, 0.5)
        """,
        (scan_id, scan_id, scan_id, scan_id),
    )
    conn.commit()

    rendered = render_report_html(
        conn,
        scan_id,
        timings={"total_seconds": 42.50, "ai_call_count": 3},
        report_detail="technical",
    )

    # 1. AI Resolution Rate: (1 confirmed + 1 false_positive) / 2 heuristic findings = 100.0%
    assert "Resolution rate:" in rendered or "AI Resolution Rate:" in rendered
    assert "100.0%" in rendered or "(2/2)" in rendered

    # 2. AI calls and cache hits
    assert "AI calls:" in rendered or "AI Calls:" in rendered
    assert "Cache hits:" in rendered or "Cache Hits:" in rendered

    # 3. Total runtime
    assert "Total Runtime:" in rendered or "Runtime:" in rendered
    assert "42.50s" in rendered or "42.5s" in rendered

    # 4. ai_error count
    assert "AI errors:" in rendered or "AI Errors:" in rendered or "ai_error" in rendered

    # 5. Criterion outcomes are counts, not an overall accessibility score.
    assert "Automated outcome distribution (not an accessibility score)" in rendered
    assert "Automated PASS outcomes" in rendered
    assert "PASS" in rendered and "FAIL" in rendered

    # 6. Element outcomes remain explicitly automated and separate from criteria.
    assert "Element check outcomes" in rendered

    conn.close()
