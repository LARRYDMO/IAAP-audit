"""Tests for PDF fetch resilience, no-scheme validation, unreachable NOT_TESTED status,
removal of pdf-unreachable from SC 1.3.1, and matrix roll-up for fetched documents.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from a11y_audit.checks.pdf_checker import audit_pdf, download_and_audit_pdf
from a11y_audit.coverage.matrix import build_matrix


def test_fetch_input_with_no_scheme_raises_value_error() -> None:
    """Requirement 1: Add a test that fails if the fetch input has no scheme."""
    with pytest.raises(ValueError, match="must have http or https scheme"):
        download_and_audit_pdf(
            "public-disclosure-on-liquidity-risk.pdf",
            authorized={"example.com"},
        )

    with pytest.raises(ValueError, match="must have http or https scheme"):
        download_and_audit_pdf(
            "/policies/afspl-fair-practice-code.pdf",
            authorized={"example.com"},
        )


def test_unreachable_pdf_returns_not_tested_never_fail_and_no_sc131_finding() -> None:
    """Requirement 2 & 3: Unreachable URL sets status to NOT_TESTED with 'could not fetch: <reason>'
    and produces NO pdf-unreachable finding under SC 1.3.1 and NO FAIL on empty bytes.
    """
    res = download_and_audit_pdf(
        "http://unreachable-domain-123456.invalid/document.pdf",
        authorized={"unreachable-domain-123456.invalid"},
    )
    summary = res["summary"]
    # Status must be NOT_TESTED, never FAIL
    assert summary["status"] == "NOT_TESTED"
    assert "could not fetch" in summary["error"]
    assert any("could not fetch" in issue for issue in summary["issues"])

    # Must NOT have run tag/lang checks on empty bytes
    assert summary["page_count"] == 0
    assert summary["file_size_bytes"] == 0

    # Requirement 3: No pdf-unreachable finding under SC 1.3.1
    findings = res.get("findings", [])
    assert not any(f.get("rule_id") == "pdf-unreachable" for f in findings)
    assert not any(f.get("criterion") == "1.3.1" for f in findings)


def test_fixture_pdf_with_no_lang_gives_fail() -> None:
    """Acceptance: A fixture PDF with no /Lang gives FAIL."""
    sample_pdf_path = Path(__file__).parent / "fixtures" / "sample.pdf"
    pdf_bytes = sample_pdf_path.read_bytes()

    res = audit_pdf(pdf_bytes, url="https://example.com/sample.pdf")
    summary = res["summary"]
    assert summary["status"] == "FAIL"

    lang_findings = [f for f in res["findings"] if f.get("rule_id") == "pdf-lang"]
    assert len(lang_findings) == 1
    assert lang_findings[0]["result"] == "FAIL"
    assert lang_findings[0]["criterion"] == "3.1.1"


def test_matrix_shows_documents_fetched_and_failed_and_derives_outcome_from_fetched_only() -> None:
    """Requirement 7: Matrix 1.3.1 / 2.4.2 / 3.1.1 / 3.1.2 must show
    'documents: N fetched, M failed' and derive their outcome from fetched documents only.
    """
    from a11y_audit.db.models import init_db

    conn = init_db(":memory:")
    conn.execute("INSERT INTO scans (id, urls, output_dir) VALUES (1, 'https://example.com', '.')")
    conn.execute(
        """
        INSERT INTO pages (id, scan_id, url, status, render_quality)
        VALUES (10, 1, 'https://example.com', 'completed', 'OK')
        """
    )

    # Insert 1 fetched passing doc, 1 fetched doc failing title, and 1 unfetched failed-download doc
    fetched_pass_raw = json.dumps({"summary": {"status": "PASS"}, "findings": []})
    fetched_fail_title_raw = json.dumps({
        "summary": {"status": "FAIL", "has_title": False, "display_doc_title": False},
        "findings": [{"rule_id": "pdf-title", "criterion": "2.4.2", "result": "FAIL"}],
    })
    unfetched_doc_raw = json.dumps({
        "summary": {"status": "NOT_TESTED", "error": "could not fetch: HTTP 404 Not Found"},
        "findings": [],
    })

    conn.execute(
        """
        INSERT INTO document_audits (
            scan_id, page_id, url, file_name, title, page_count, file_size_bytes,
            is_tagged, has_title, display_doc_title, catalog_lang, detected_lang, lang_match,
            raw_details
        ) VALUES (1, 10, 'doc1.pdf', 'doc1.pdf', 'Doc 1', 5, 50000, 1, 1, 1, 'en', 'en', 1, ?)
        """,
        (fetched_pass_raw,),
    )
    conn.execute(
        """
        INSERT INTO document_audits (
            scan_id, page_id, url, file_name, title, page_count, file_size_bytes,
            is_tagged, has_title, display_doc_title, catalog_lang, detected_lang, lang_match,
            raw_details
        ) VALUES (1, 10, 'doc2.pdf', 'doc2.pdf', 'Doc 2', 5, 50000, 1, 0, 0, 'en', 'en', 1, ?)
        """,
        (fetched_fail_title_raw,),
    )
    conn.execute(
        """
        INSERT INTO document_audits (
            scan_id, page_id, url, file_name, title, page_count, file_size_bytes,
            is_tagged, has_title, display_doc_title, catalog_lang, detected_lang, lang_match,
            raw_details
        ) VALUES (
            1, 10, 'doc3_unfetched.pdf', 'doc3_unfetched.pdf', 'Doc 3',
            0, 0, 0, 0, 0, '', '', 0, ?
        )
        """,
        (unfetched_doc_raw,),
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id=1)
    by_crit = {item["criterion"]: item for item in matrix}

    # Verify notes contain 'documents: 2 fetched, 1 failed'
    for crit_id in ("1.3.1", "2.4.2", "3.1.1", "3.1.2"):
        item = by_crit[crit_id]
        note = item.get("coverage_note", "") or item.get("sample_note", "")
        err_msg = f"Expected fetched count in {crit_id} note, got: {note}"
        assert "documents: 2 fetched, 1 failed" in note, err_msg

    # 2.4.2 outcome must be FAIL because doc2 (fetched) failed title
    assert by_crit["2.4.2"]["audit_outcome"] == "FAIL"

    # 3.1.1 outcome: doc1 and doc2 (fetched) have valid lang, so document check didn't fail it
    # Unfetched doc3 with size=0 / NOT_TESTED did NOT trigger a false failure on 3.1.1!
    assert by_crit["3.1.1"]["audit_outcome"] != "FAIL"
