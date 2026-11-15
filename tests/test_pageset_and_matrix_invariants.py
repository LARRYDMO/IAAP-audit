"""Tests for PageSet model, matrix worst-of aggregation invariants, and cross-page criteria."""

import json
import sqlite3
from pathlib import Path

from a11y_audit.checks.cross_page import check_cross_page
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.pageset import PageSet


def _create_test_scan(tmp_path: Path) -> tuple[sqlite3.Connection, int]:
    """Helper to initialize a test DB with a scan."""
    db_path = tmp_path / "test.db"
    conn = init_db(str(db_path))
    scan_id = repo.create_scan(
        conn,
        ["https://example.com/"],
        {"model": "test"},
        str(tmp_path),
    )
    return conn, scan_id


def test_pageset_model_and_summary_label(tmp_path: Path) -> None:
    """PageSet partitions discovered, sampled, inherited, and opaque pages."""
    conn, scan_id = _create_test_scan(tmp_path)

    # 1 home page inspected (OK)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    # 1 policy page inspected (embedded document)
    p2 = repo.create_page(conn, scan_id, "https://example.com/viewer/1")
    conn.execute(
        "UPDATE pages SET status = 'completed', "
        "render_quality = 'EMBEDDED_DOCUMENT_OPAQUE' WHERE id = ?",
        (p2,),
    )

    # 2 policy pages skipped as same template
    p3 = repo.create_page(conn, scan_id, "https://example.com/viewer/2")
    conn.execute(
        "UPDATE pages SET status = 'skipped_template_cluster', "
        "template_id = 'tmpl_123' WHERE id = ?",
        (p3,),
    )
    p4 = repo.create_page(conn, scan_id, "https://example.com/viewer/3")
    conn.execute(
        "UPDATE pages SET status = 'skipped_template_cluster', "
        "template_id = 'tmpl_123' WHERE id = ?",
        (p4,),
    )
    # Add a check result for 1.4.3 on p1
    repo.add_check_result(
        conn,
        p1,
        rule_id="color-contrast",
        result="PASS",
        criterion="1.4.3",
    )
    conn.commit()

    page_set = PageSet.from_db(conn, scan_id)
    assert page_set.discovered_count == 4
    assert page_set.sampled_count == 2
    assert page_set.inherited_count == 2
    assert page_set.opaque_count == 1
    assert page_set.inspectable_count == 2
    assert "2 audit attempts of 4 discovered" in page_set.summary_label
    assert "2 skipped as same template" in page_set.summary_label

    matrix = build_matrix(conn, scan_id, page_set=page_set)
    # Scope note must report "evaluated on X of Y pages" with Y = 2 (inspected only)
    m143 = [m for m in matrix if m["criterion"] == "1.4.3"][0]
    scope_note = m143.get("sample_note", "")
    assert "of 2 pages" in scope_note
    assert "of 4 pages" not in scope_note
    # Notes column is clean of repeated boilerplate
    assert "evaluated on" not in m143["notes"].lower()


def test_matrix_worst_of_aggregation_invariant(tmp_path: Path) -> None:
    """INVARIANT TEST: Any criterion with a finding or review item CAN NEVER be PASS or N/A."""
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    # Add a PASS check result for 1.4.4
    repo.add_check_result(
        conn,
        p1,
        rule_id="resize-text",
        result="PASS",
        criterion="1.4.4",
    )

    # Add a REVIEW check result for 1.4.4 (e.g. pdf-viewer-controls-obscured)
    repo.add_check_result(
        conn,
        p1,
        rule_id="pdf-viewer-controls-obscured",
        result="NEEDS_REVIEW",
        criterion="1.4.4",
    )

    # Add a PASS check for 1.4.3 and a finding for 1.4.3
    cr_id = repo.add_check_result(
        conn,
        p1,
        rule_id="color-contrast",
        result="FAIL",
        criterion="1.4.3",
    )
    repo.add_finding(
        conn,
        fingerprint="fp_123",
        title="Contrast failure",
        check_result_id=cr_id,
        severity="MEDIUM",
        wcag_criterion="1.4.3",
        rule_id="color-contrast",
        selector=".low-contrast",
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)

    # Invariant assertion across entire matrix
    for item in matrix:
        crit = item["criterion"]
        outcome = item["audit_outcome"]

        # If outcome is PASS or NOT_APPLICABLE:
        if outcome in ("PASS", "NOT_APPLICABLE", "N/A"):
            # Must not have any active findings
            active_findings = conn.execute(
                """
                SELECT id, severity, status FROM findings
                WHERE wcag_criterion = ? AND status NOT IN ('LIKELY_FALSE_POSITIVE', 'RESOLVED')
                """,
                (crit,),
            ).fetchall()
            assert not active_findings, (
                f"Criterion {crit} has outcome {outcome} but active findings exist!"
            )

            # Must not have any review or fail check results
            bad_results = conn.execute(
                """
                SELECT id, rule_id, result FROM check_results
                WHERE criterion = ? AND result IN ('FAIL', 'NEEDS_REVIEW', 'INCONCLUSIVE')
                """,
                (crit,),
            ).fetchall()
            assert not bad_results, (
                f"Criterion {crit} has outcome {outcome} but check results {bad_results} exist!"
            )

    # Specifically verify 1.4.4 is NEEDS_REVIEW and NOT PASS
    m144 = [m for m in matrix if m["criterion"] == "1.4.4"][0]
    assert m144["audit_outcome"] == "NEEDS_REVIEW"
    assert m144["audit_outcome"] != "PASS"

    # Specifically verify 1.4.3 is FAIL and NOT PASS
    m143 = [m for m in matrix if m["criterion"] == "1.4.3"][0]
    assert m143["audit_outcome"] == "FAIL"


def test_single_page_scan_reports_cross_page_not_tested(tmp_path: Path) -> None:
    """A single-page scan reports cross-page criteria (3.2.6, 3.2.3, 3.2.4, 2.4.5) as NOT_TESTED."""
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    page_shapes = [
        {
            "url": "https://example.com/",
            "title": "Home",
            "nav": ["Home", "About"],
            "help": [{"section": "footer", "text": "Contact Us"}],
            "render_quality": "OK",
        }
    ]
    check_cross_page(page_shapes, conn, scan_id)
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    by_id = {item["criterion"]: item for item in matrix}

    expected_note = "Cross-page evaluation requires at least 2 inspected comparable pages"
    assert by_id["3.2.6"]["audit_outcome"] == "NOT_TESTED"
    assert expected_note in by_id["3.2.6"]["notes"]

    assert by_id["3.2.3"]["audit_outcome"] == "NOT_TESTED"
    assert expected_note in by_id["3.2.3"]["notes"]

    assert by_id["3.2.4"]["audit_outcome"] == "NOT_TESTED"
    assert by_id["2.4.5"]["audit_outcome"] == "NOT_TESTED"


def test_two_page_scan_produces_real_cross_page_result(tmp_path: Path) -> None:
    """Fixtures with two pages produce a real 3.2.3 and 3.2.6 outcome (PASS or REVIEW)."""
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/p1")
    p2 = repo.create_page(conn, scan_id, "https://example.com/p2")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id IN (?, ?)",
        (p1, p2),
    )

    # Consistent navigation order across both pages
    page_shapes = [
        {
            "url": "https://example.com/p1",
            "title": "Page 1",
            "nav": ["Home", "Products", "Contact"],
            "help": [{"section": "footer", "text": "Support"}],
            "render_quality": "OK",
        },
        {
            "url": "https://example.com/p2",
            "title": "Page 2",
            "nav": ["Home", "Products", "Contact"],
            "help": [{"section": "footer", "text": "Support"}],
            "render_quality": "OK",
        },
    ]
    check_cross_page(page_shapes, conn, scan_id)
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    by_id = {item["criterion"]: item for item in matrix}

    assert by_id["3.2.3"]["audit_outcome"] == "PASS"
    assert by_id["3.2.4"]["audit_outcome"] == "PASS"
    assert by_id["3.2.6"]["audit_outcome"] == "PASS"


def test_provable_na_for_131_and_332(tmp_path: Path) -> None:
    """1.3.1 can never be N/A on a page with content; 3.3.2 is N/A only if no forms exist."""
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    # 1. Page with content: if 0 checks pass, 1.3.1 is NOT_TESTED (never PASS on 0 pages, never N/A)
    repo.add_check_result(
        conn,
        p1,
        rule_id="label",
        result="NOT_APPLICABLE",
        criterion="1.3.1",
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    by_id = {item["criterion"]: item for item in matrix}
    assert by_id["1.3.1"]["audit_outcome"] != "NOT_APPLICABLE"
    assert by_id["1.3.1"]["audit_outcome"] == "NOT_TESTED"
    # The label probe executed and found no applicable controls. That counts as
    # one checked page, while its N/A result cannot establish a 1.3.1 verdict.
    assert by_id["1.3.1"]["pages_executed"] == 1
    assert by_id["1.3.1"]["pages_checked"] == 1

    # 2. When a 1.3.1 check actually PASSES on an inspected page (pages >= 1): 1.3.1 is PASS
    repo.add_check_result(
        conn,
        p1,
        rule_id="label",
        result="PASS",
        criterion="1.3.1",
    )
    conn.commit()
    matrix_pass = build_matrix(conn, scan_id)
    by_id_pass = {item["criterion"]: item for item in matrix_pass}
    assert by_id_pass["1.3.1"]["audit_outcome"] == "PASS"
    assert by_id_pass["1.3.1"]["pages_executed"] == 1

    # 3. Page without form controls: 3.3.2 is provably NOT_APPLICABLE
    repo.add_check_result(
        conn,
        p1,
        rule_id="form-field-multiple-labels",
        result="NOT_APPLICABLE",
        criterion="3.3.2",
        detail=json.dumps({"selectors_checked": ["input", "select", "label"]}),
    )
    conn.commit()

    matrix2 = build_matrix(conn, scan_id)
    by_id2 = {item["criterion"]: item for item in matrix2}
    assert by_id2["3.3.2"]["audit_outcome"] == "NOT_APPLICABLE"
    assert "No form controls found on inspected pages" in by_id2["3.3.2"]["notes"]

    # 4. If a label / form control check PASSED (form control present), 3.3.2 is PASS, not N/A
    repo.add_check_result(
        conn,
        p1,
        rule_id="form-field-multiple-labels",
        result="PASS",
        criterion="3.3.2",
        detail=json.dumps({"controlCount": 1, "inputCount": 1}),
    )
    conn.commit()

    matrix3 = build_matrix(conn, scan_id)
    by_id3 = {item["criterion"]: item for item in matrix3}
    assert by_id3["3.3.2"]["audit_outcome"] == "PASS"
    assert by_id3["3.3.2"]["audit_outcome"] != "NOT_APPLICABLE"


def test_invariant_outcome_pass_requires_pages_executed_ge_1(tmp_path: Path) -> None:
    """INVARIANT TEST: Any criterion with outcome PASS requires pages_executed >= 1 and evidence.

    Fails if any criterion reports PASS with 0 pages executed.
    """
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    # 1. Add check result with NOT_TESTED (0 pages executed)
    repo.add_check_result(
        conn,
        p1,
        rule_id="target-size",
        result="NOT_TESTED",
        criterion="2.5.8",
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    for item in matrix:
        crit = item["criterion"]
        outcome = item["audit_outcome"]
        pages_executed = item.get("pages_executed", 0)

        # Invariant check: PASS requires pages_executed >= 1
        if outcome == "PASS":
            assert pages_executed >= 1, (
                f"Invariant violation: Criterion {crit} has PASS but pages_executed is "
                f"{pages_executed}!"
            )
            assert item.get("check_ids"), (
                f"Invariant violation: Criterion {crit} has outcome PASS but check_ids is empty!"
            )

        # Invariant check: pages_executed == 0 cannot be PASS
        if pages_executed == 0:
            assert outcome != "PASS", (
                f"Invariant violation: Criterion {crit} has 0 pages executed but outcome is PASS!"
            )


def test_form_error_identification_331_and_333_rules(tmp_path: Path) -> None:
    """3.3.1 and 3.3.3 are PASS only if error state was triggered; else N/A or NOT_TESTED."""
    conn, scan_id = _create_test_scan(tmp_path)
    p1 = repo.create_page(conn, scan_id, "https://example.com/")
    conn.execute(
        "UPDATE pages SET status = 'completed', render_quality = 'OK' WHERE id = ?",
        (p1,),
    )

    # Case 1: Form controls exist but NO error state was triggered -> NOT_TESTED, NOT PASS
    repo.add_check_result(
        conn,
        p1,
        rule_id="form-error-identification",
        result="NOT_TESTED",
        criterion="3.3.1",
        detail=json.dumps({"inputCount": 2, "formCount": 1, "error_state_triggered": False}),
    )
    repo.add_check_result(
        conn,
        p1,
        rule_id="form-error-helpfulness",
        result="NOT_TESTED",
        criterion="3.3.3",
        detail=json.dumps({"inputCount": 2, "formCount": 1, "error_state_triggered": False}),
    )
    conn.commit()

    matrix1 = build_matrix(conn, scan_id)
    by_id1 = {item["criterion"]: item for item in matrix1}
    assert by_id1["3.3.1"]["audit_outcome"] == "NOT_TESTED"
    assert by_id1["3.3.1"]["audit_outcome"] != "PASS"
    assert by_id1["3.3.3"]["audit_outcome"] == "NOT_TESTED"
    assert by_id1["3.3.3"]["audit_outcome"] != "PASS"

    # Case 2: Error state was triggered and observed -> PASS
    repo.add_check_result(
        conn,
        p1,
        rule_id="form-error-identification",
        result="PASS",
        criterion="3.3.1",
        detail=json.dumps({"inputCount": 2, "error_state_triggered": True, "error_observed": True}),
    )
    conn.commit()

    matrix2 = build_matrix(conn, scan_id)
    by_id2 = {item["criterion"]: item for item in matrix2}
    assert by_id2["3.3.1"]["audit_outcome"] == "PASS"
    assert by_id2["3.3.1"]["pages_executed"] >= 1
