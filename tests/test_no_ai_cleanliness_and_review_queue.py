"""Tests for no-AI report cleanliness, unified manual review queue, and risk scaling."""

from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.report.builder import (
    RULE_MANUAL_REVIEW_GUIDANCE,
    build_manual_review_queue,
    build_report,
)
from a11y_audit.url_utils import sanitize_url


def test_s3_url_sanitization_removes_bucket_hostname() -> None:
    """Requirement 5: S3 filenames show only sanitized title/filename, not bucket hostname."""
    s3_raw = (
        "https://nbfc-arvesta-storage.s3.ap-south-1.amazonaws.com/policies/"
        "integrated-ombudsman-scheme-2026-mqz27uvw-4e9wio.pdf"
        "?X-Amz-Security-Token=secret123&X-Amz-Algorithm=AWS4-HMAC-SHA256"
    )
    sanitized = sanitize_url(s3_raw)
    assert "nbfc-arvesta-storage" not in sanitized
    assert "s3.ap-south-1.amazonaws.com" not in sanitized
    assert "secret123" not in sanitized
    assert sanitized == "integrated-ombudsman-scheme-2026-mqz27uvw-4e9wio.pdf"

    # With title parameter
    s3_with_title = (
        "https://my-bucket.s3.amazonaws.com/docs/file-123.pdf?title=Fair%20Practices%20Code"
    )
    sanitized_title = sanitize_url(s3_with_title)
    assert "my-bucket" not in sanitized_title
    assert sanitized_title == "Fair Practices Code"


def test_pdf_viewer_controls_obscured_risk_scaling_and_guidance() -> None:
    """Requirement 2 & 3: pdf-viewer-controls-obscured guidance and risk scaling."""
    # Guidance text check
    guidance = RULE_MANUAL_REVIEW_GUIDANCE.get("pdf-viewer-controls-obscured")
    assert guidance is not None
    assert "toolbar=0 hides zoom/search" in guidance["why_undecided"]
    assert "open the page, try browser zoom and keyboard PDF controls" in guidance["how_to_verify"]

    # Multi-page with workaround -> MEDIUM
    queue_with_workaround = build_manual_review_queue(
        inconclusive=[
            {
                "rule_id": "pdf-viewer-controls-obscured",
                "criterion": "1.4.4",
                "page_urls": [f"https://example.com/p{i}" for i in range(16)],
                "occurrence_count": 16,
                "detail": "Embedded PDF has toolbar=0. A direct Download PDF link exists.",
            }
        ],
        matrix=[],
    )
    assert len(queue_with_workaround) == 1
    assert queue_with_workaround[0]["risk"] == "MEDIUM"
    assert "toolbar=0 hides zoom/search" in queue_with_workaround[0]["reason_undecided"]

    # Multi-page without workaround -> HIGH
    queue_no_workaround = build_manual_review_queue(
        inconclusive=[
            {
                "rule_id": "pdf-viewer-controls-obscured",
                "criterion": "1.4.4",
                "page_urls": [f"https://example.com/p{i}" for i in range(16)],
                "occurrence_count": 16,
                "detail": "Embedded PDF has toolbar=0 and navpanes=0 with no other link.",
            }
        ],
        matrix=[],
    )
    assert len(queue_no_workaround) == 1
    assert queue_no_workaround[0]["risk"] == "HIGH"


def test_manual_review_queue_each_row_has_unique_text() -> None:
    """Requirement 2: Each queue row has unique why_undecided and action text."""
    inconclusive_items = [
        {
            "rule_id": "pdf-viewer-controls-obscured",
            "criterion": "1.4.4",
            "page_urls": ["https://example.com/viewer1", "https://example.com/viewer2"],
            "occurrence_count": 2,
            "detail": "toolbar=0 hides zoom",
        },
        {
            "rule_id": "alt-text-quality",
            "criterion": "1.1.1",
            "page_urls": ["https://example.com/home"],
            "occurrence_count": 1,
            "detail": "Alt text 'Logo' is generic",
        },
        {
            "rule_id": "pdf-embedded-lang-parts",
            "criterion": "3.1.2",
            "page_urls": ["https://example.com/viewer1"],
            "occurrence_count": 1,
            "detail": "Marathi doc in English page",
        },
        {
            "rule_id": "color-contrast",
            "criterion": "1.4.3",
            "page_urls": ["https://example.com/home"],
            "occurrence_count": 1,
            "detail": "Text over gradient",
        },
        {
            "rule_id": "unique-page-title",
            "criterion": "2.4.2",
            "page_urls": ["https://example.com/home", "https://example.com/about"],
            "occurrence_count": 2,
            "detail": "Duplicate titles",
        },
    ]

    matrix_items = [
        {
            "criterion": "2.1.1",
            "audit_outcome": "NEEDS_REVIEW",
            "title": "Keyboard",
            "manual_steps": ["Test all interactive controls via keyboard."],
        },
        {
            "criterion": "1.4.10",
            "audit_outcome": "NEEDS_REVIEW",
            "title": "Reflow",
            "manual_steps": ["Zoom to 320px width and check horizontal scroll."],
        },
    ]

    queue = build_manual_review_queue(inconclusive_items, matrix_items)
    assert len(queue) == 7

    reasons = [item["reason_undecided"] for item in queue]
    actions = [item["action"] for item in queue]

    # Strictly unique reasons and actions per row
    assert len(reasons) == len(set(reasons)), "Duplicate reason_undecided found in queue"
    assert len(actions) == len(set(actions)), "Duplicate action found in queue"


def test_no_ai_report_contains_no_banned_strings(tmp_path: Path) -> None:
    """Requirement 1: In no-AI mode, assert none of the banned strings appear."""
    from a11y_audit.db.models import init_db

    conn = init_db(":memory:")
    conn.row_factory = sqlite3.Row

    # Insert a scan record in no-AI mode
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (created_at, status, urls, output_dir, runtime_seconds) "
        "VALUES ('2026-10-31 12:00:00', 'completed', '[\"https://example.com\"]', ?, 5.0)",
        (str(tmp_path),),
    )
    scan_id = cur.lastrowid
    assert scan_id is not None

    # Insert page
    cur.execute(
        "INSERT INTO pages (scan_id, url, status, title) "
        "VALUES (?, 'https://example.com', 'ok', 'Example Home')",
        (scan_id,),
    )
    page_id = cur.lastrowid

    # Insert check result and finding for a review rule
    cur.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, confidence, detail) "
        "VALUES (?, 'unique-page-title', '2.4.2', 'NEEDS_REVIEW', 0.0, ?)",
        (page_id, '{"title": "Duplicate title on pages"}'),
    )
    cr_id = cur.lastrowid

    cur.execute(
        "INSERT INTO findings ("
        "public_id, check_result_id, fingerprint, rule_id, wcag_criterion, status, "
        "severity, priority, title, description) "
        "VALUES ('A11Y-TEST-001', ?, 'fp-unique-page-title', 'unique-page-title', "
        "'2.4.2', 'NEEDS_REVIEW', 'MEDIUM', 'P3', 'Duplicate page title', 'Verify uniqueness')",
        (cr_id,),
    )
    conn.commit()

    # Build report without AI
    pdf_out = tmp_path / "test_report.pdf"
    html_content = build_report(
        conn=conn,
        scan_id=scan_id,
        output_pdf=pdf_out,
        timings={},
    )

    banned_substrings = [
        "AI-SUGGESTED",
        "AI Rationale",
        "No image-capable model is configured",
        "No vision model is configured",
    ]

    for banned in banned_substrings:
        assert banned.lower() not in html_content.lower(), (
            f"Banned string '{banned}' was found in no-AI report HTML!"
        )

    # Assert no Accept / Reject buttons in HTML
    assert not re.search(r"<button[^>]*>\s*(?:Accept|Reject)\s*</button>", html_content, re.I), (
        "Accept/Reject buttons should not exist in no-AI report HTML!"
    )

    # Assert review finding has amber style and does not say 'fails'
    assert "review-finding" in html_content
    review_article = re.search(
        r'<article class="finding review-finding".*?</article>',
        html_content,
        re.DOTALL,
    )
    assert review_article is not None
    assert "fails unique-page-title" not in review_article.group(0).lower()

    # Also verify PDF file if generated
    if pdf_out.exists():
        import pypdf

        reader = pypdf.PdfReader(str(pdf_out))
        pdf_text = " ".join(p.extract_text() for p in reader.pages)
        for banned in banned_substrings:
            assert banned.lower() not in pdf_text.lower(), (
                f"Banned string '{banned}' found in no-AI PDF text!"
            )
        assert "accept" not in pdf_text.lower() or "acceptable" in pdf_text.lower()
        assert "reject" not in pdf_text.lower()


def test_matrix_notes_remove_repeated_boilerplate(tmp_path: Path) -> None:
    """Requirement 6: Matrix notes remove repeated 'evaluated on X of Y pages'."""
    from a11y_audit.db.models import init_db

    conn = init_db(":memory:")
    conn.row_factory = sqlite3.Row

    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (created_at, status, urls, output_dir, runtime_seconds) "
        "VALUES ('2026-10-31 12:00:00', 'completed', '[\"https://example.com\"]', ?, 5.0)",
        (str(tmp_path),),
    )
    scan_id = cur.lastrowid
    assert scan_id is not None

    cur.execute(
        "INSERT INTO pages (scan_id, url, status, title) "
        "VALUES (?, 'https://example.com', 'ok', 'Example Home')",
        (scan_id,),
    )
    conn.commit()

    matrix = build_matrix(conn, scan_id)
    assert len(matrix) == 55

    for row in matrix:
        notes = row.get("notes", "")
        # Boilerplate 'evaluated on X of Y pages' must NOT be in row notes
        assert "evaluated on" not in notes.lower(), (
            f"Row {row['criterion']} contains repeated boilerplate: {notes}"
        )
