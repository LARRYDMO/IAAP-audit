"""Tests for accessible report rendering and wording safeguards."""

import base64
import hashlib
import json
import re
import sqlite3

import pytest
from PIL import Image

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import (
    add_check_result,
    add_evidence,
    add_finding,
    create_page,
    create_scan,
)
from a11y_audit.decision.occurrences import attach_occurrence_evidence
from a11y_audit.report.builder import (
    _validate_check_accounting,
    _validate_report_accounting,
    render_report_html,
)


def test_report_accounting_rejects_summary_matrix_mismatch():
    """A stale summary must fail report generation rather than misstate outcomes."""
    matrix = [
        {
            "criterion": f"criterion-{index}",
            "audit_outcome": "NOT_TESTED",
            "execution_status": "NOT_EXECUTED",
        }
        for index in range(55)
    ]
    criteria = {
        "pass_count": 0,
        "fail_count": 0,
        "review_count": 0,
        "not_applicable_count": 0,
        "not_tested_count": 55,
    }
    automation = {
        "outcome_pass": 0,
        "outcome_fail": 0,
        "outcome_review": 0,
        "outcome_na": 0,
        "outcome_not_tested": 55,
        "executed_count": 0,
        "not_executed_count": 55,
    }
    outcomes = {"NOT_TESTED": 55}
    _validate_report_accounting(matrix, criteria, automation, outcomes)
    automation["outcome_pass"] = 1
    with pytest.raises(ValueError, match="Automation summary for PASS"):
        _validate_report_accounting(matrix, criteria, automation, outcomes)


def test_check_accounting_uses_exact_stored_review_and_inconclusive_counts():
    """Combined review metrics reconcile to distinct outcomes stored in the database."""
    metrics = {
        "pass_count": 2,
        "fail_count": 1,
        "needs_review_count": 3,
        "not_applicable_count": 1,
        "not_tested_count": 0,
        "error_count": 0,
        "skipped_count": 0,
        "ai_error_count": 0,
    }
    counts = {"PASS": 2, "FAIL": 1, "NEEDS_REVIEW": 1, "INCONCLUSIVE": 2, "NOT_APPLICABLE": 1}
    _validate_check_accounting(metrics, counts)
    counts["INCONCLUSIVE"] = 1
    with pytest.raises(ValueError, match="Stored check outcomes for NEEDS_REVIEW"):
        _validate_check_accounting(metrics, counts)


def _report_db(tmp_path):
    """Create a scan with one failed and one inconclusive result."""
    conn: sqlite3.Connection = init_db(tmp_path / "report.db")
    scan_id = create_scan(
        conn,
        ["https://example.test"],
        {"target_criteria": ["1.1.1", "2.4.4"]},
        str(tmp_path),
    )
    page_id = create_page(conn, scan_id, "https://example.test")
    failed = add_check_result(
        conn, page_id, "image-alt", "FAIL", 1.0, '{"help":"Images need alternate text"}', "1.1.1"
    )
    finding_id = add_finding(
        conn,
        "fingerprint",
        "Images need alternate text",
        check_result_id=failed,
        severity="HIGH",
        description="An image is missing an accessible text alternative.",
        recommendation="Add meaningful alternative text.",
        wcag_criterion="1.1.1",
        public_id="A11Y-2026-000001",
    )
    add_evidence(
        conn,
        "screenshot",
        finding_id=finding_id,
        page_id=page_id,
        file_path="evidence/image.png",
    )
    add_check_result(conn, page_id, "custom-context", "INCONCLUSIVE", None, None, "2.4.4")
    return conn, scan_id


def test_rendered_report_contains_required_sections_and_no_banned_words(tmp_path):
    """The report has structure and never uses prohibited claims."""
    conn, scan_id = _report_db(tmp_path)
    rendered = render_report_html(conn, scan_id)
    text = re.sub(r"<[^>]+>", " ", rendered)
    assert "Executive summary" in text
    assert "Automated coverage disclosure" in text
    assert "NEEDS_REVIEW items" in text
    assert not re.search(r"\bcompliant\b|(?<!CPACC/WAS )\bcertified\b", text, re.IGNORECASE)
    assert "not a WCAG 2.2 conformance claim" in text
    # This fixture deliberately records a nonexistent image path. Do not print a broken image.
    assert "Screenshot unavailable:" in rendered
    assert "This is a document or page-level check; no element screenshot was recorded." in rendered
    assert "no pixel location is inferred." in rendered
    assert 'src="evidence/image.png"' not in rendered
    assert "<h1" in rendered and "<h2" in rendered
    conn.close()


def test_evidence_images_embedded_as_data_uris(tmp_path):
    """Own-target screenshot bytes embed exactly after explicit occurrence association."""
    conn: sqlite3.Connection = init_db(tmp_path / "report_img.db")
    page_url = "https://example.test/"
    selector = "#missing-alt"
    source_html = '<img id="missing-alt" src="element-0.png">'
    scan_id = create_scan(
        conn,
        [page_url],
        {"target_criteria": ["1.1.1"]},
        str(tmp_path),
    )
    page_id = create_page(conn, scan_id, page_url)
    failed = add_check_result(
        conn,
        page_id,
        "image-alt",
        "FAIL",
        1.0,
        json.dumps({"help": "Images need alternate text", "selector": selector}),
        "1.1.1",
    )
    finding_id = add_finding(
        conn,
        "fingerprint",
        "Images need alternate text",
        check_result_id=failed,
        severity="HIGH",
        wcag_criterion="1.1.1",
        rule_id="image-alt",
        selector=selector,
        dom_snippet=source_html,
    )
    img_file = tmp_path / "element-0.png"
    Image.new("RGB", (30, 20), "red").save(img_file, format="PNG")
    original_bytes = img_file.read_bytes()
    evidence_id = add_evidence(
        conn,
        "element_screenshot",
        finding_id=finding_id,
        page_id=page_id,
        # This generated PNG records target identity, not browser geometry.
        content=json.dumps({"selector": selector, "page_url": page_url}),
        file_path=str(img_file),
        sha256=hashlib.sha256(original_bytes).hexdigest(),
    )
    attach_occurrence_evidence(
        conn, finding_id, [evidence_id], check_result_id=failed, page_url=page_url
    )
    conn.commit()
    occurrence = conn.execute(
        "SELECT selector,html,page_id,page_url,check_result_id,evidence_ids "
        "FROM finding_occurrences WHERE finding_id=?",
        (finding_id,),
    ).fetchone()
    assert occurrence["selector"] == selector
    assert occurrence["html"] == source_html
    assert occurrence["page_id"] == page_id
    assert occurrence["page_url"] == page_url
    assert occurrence["check_result_id"] == failed
    assert json.loads(occurrence["evidence_ids"]) == [evidence_id]
    rendered = render_report_html(conn, scan_id)
    assert "data:image/png;base64," in rendered
    targets = re.findall(
        r'<section class="target-evidence"[^>]*>(.*?)</section>', rendered, re.DOTALL
    )
    assert len(targets) == 1
    target = targets[0]
    assert f"<code>{selector}</code>" in target
    assert page_url in target
    assert f"Evidence {evidence_id}." in target
    embedded = re.findall(r'<img\b[^>]*\bsrc="data:image/png;base64,([^"]+)"', target)
    assert len(embedded) == 1
    assert base64.b64decode(embedded[0], validate=True) == original_bytes
    assert "Recorded viewport position:" not in target
    assert "Viewport:" not in target
    conn.close()


def test_validate_pdf_post_render_catches_prohibited_patterns(tmp_path, monkeypatch):
    """validate_pdf_post_render fails the build if prohibited patterns appear in PDF text."""
    import pypdf
    import pytest

    from a11y_audit.report.builder import validate_pdf_post_render

    dummy_pdf = tmp_path / "test.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4 dummy")

    for bad_text in [
        'aria-label="<rule-id>"',
        'aria-label="link-name"',
        "accessible-fix",
        "<!--",
        "Once the HTML",
        "```",
        "WCAG 2.1",
        "Concise description",
    ]:

        class MockPage:
            def __init__(self, text):
                self._text = text

            def extract_text(self):
                return f"Sample report content with {self._text} inside."

        class MockReader:
            def __init__(self, path, t=bad_text):
                self.pages = [MockPage(t)]

        monkeypatch.setattr(pypdf, "PdfReader", MockReader)
        with pytest.raises(ValueError) as excinfo:
            validate_pdf_post_render(dummy_pdf)
        assert "Post-render PDF check failed" in str(excinfo.value)

    # Clean PDF text passes without error
    class CleanPage:
        def extract_text(self):
            return "Sample clean report content targeting WCAG 2.2 with verified fixes."

    class CleanReader:
        def __init__(self, path):
            self.pages = [CleanPage()]

    monkeypatch.setattr(pypdf, "PdfReader", CleanReader)
    validate_pdf_post_render(dummy_pdf)
