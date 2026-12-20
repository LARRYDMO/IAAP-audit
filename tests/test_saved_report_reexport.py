"""Archived reports must be readable without a writable database or altered text."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from playwright.sync_api import sync_playwright

from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder
from a11y_audit.server.review_repo import list_review_queue, recalculate_scan_outcomes


def test_report_and_review_queries_accept_readonly_archives(tmp_path: Path) -> None:
    database = tmp_path / "saved.db"
    original = tmp_path / "recorded"
    url = "https://example.test/saved"
    with closing(init_db(database)) as conn:
        scan = repo.create_scan(conn, [url], {"wcag_level": "AAA"}, str(original))
        repo.create_page(conn, scan, url)
        matrix = build_matrix(conn, scan)
        assert len(matrix) == 86
        assert conn.execute("SELECT COUNT(*) FROM criterion_coverage").fetchone()[0] == 86

    digest = hashlib.sha256(database.read_bytes()).digest()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        assert list_review_queue(conn, scan)["scan_id"] == scan
        assert build_matrix(conn, scan, persist=False) == matrix
        reviewed = recalculate_scan_outcomes(conn, scan)["coverage_matrix"]
        # Review adds presentation fields but retains each criterion and outcome.
        for before, after in zip(matrix, reviewed, strict=True):
            for key in ("criterion", "audit_outcome", "pages_executed", "check_ids"):
                assert after[key] == before[key]
        assert "Saved evidence from an unfinished scan" in builder.render_report_html(conn, scan)
        destination = tmp_path / "separate" / "report.pdf"
        builder.build_report(conn, scan, destination)
        exported = json.loads(destination.with_suffix(".json").read_text(encoding="utf-8"))
        assert len(exported["coverage_matrix"]) == 86
        assert exported["scan"]["status"] == "pending"
        assert conn.total_changes == 0
    assert hashlib.sha256(database.read_bytes()).digest() == digest
    assert not original.exists()


def test_report_preview_does_not_commit_callers_changes(tmp_path: Path) -> None:
    with closing(init_db(tmp_path / "pending.db")) as conn:
        scan = repo.create_scan(conn, ["https://example.test/"], {}, str(tmp_path))
        conn.commit()
        conn.execute("UPDATE scans SET status='running' WHERE id=?", (scan,))
        builder.render_report_html(conn, scan)
        assert conn.in_transaction
        conn.rollback()
        state = conn.execute("SELECT status FROM scans WHERE id=?", (scan,)).fetchone()
        assert state[0] == "pending"


def test_quoted_metadata_preserves_only_original_line_breaks() -> None:
    template = builder._template_environment().get_template("report_readable.html")
    # Exercise the actual macro independently of the report's other context fields.
    source = Path(template.filename).read_text(encoding="utf-8")
    start = source.index("{% macro metadata_text(")
    end = source.index("{% macro finding_card(")
    metadata = builder._template_environment().from_string(source[start:end]).module.metadata_text
    selector = 'a[data-name="A&B"]'
    url = "https://example.test/help"
    original = f"1. Navigate to '{url}'.\n2. Inspect '{selector}' in DOM.\n3. Check <label>."
    marked = str(metadata(original, selector, url))
    assert marked.count("<code>") == 2
    assert "<label>" not in marked
    assert html.unescape(marked.replace("<code>", "").replace("</code>", "")) == original


def test_jira_uses_recorded_fix_and_retest_without_visiting_evidence(tmp_path: Path) -> None:
    class UnrelatedEvidence(dict):
        def items(self):
            raise AssertionError("Jira export traversed a screenshot packet")

    finding = {
        "public_id": "A11Y-123",
        "recommendation": "Change foreground to #34434B on #A9B8BF.",
        "fix": {"specific": "Use a darker foreground.", "done_when": "Verify at least 4.5:1."},
        "verification_status": "NOT_VERIFIED",
        "detail": {"screenshots": UnrelatedEvidence(large=True)},
        "evidence": [UnrelatedEvidence(large=True)],
    }
    findings = [
        finding,
        {**finding, "recommendation": "", "occurrences": [{}, {}]},
        {"fix": {"specific": "=untrusted()", "done_when": "+untrusted()"}},
    ]
    output = builder.export_jira_csv(findings, tmp_path / "report.jira.csv")
    with output.open(newline="", encoding="utf-8") as stream:
        first, multiple, unsafe = csv.DictReader(stream)
    assert first["fix"] == finding["recommendation"]
    assert first["verification"] == "Verify at least 4.5:1."
    assert first["verification_status"] == "NOT_VERIFIED"
    assert multiple["fix"].startswith("Representative fix only.")
    assert multiple["fix"].endswith("Use a darker foreground.")
    assert multiple["verification"].startswith("Retest each recorded target separately.")
    assert unsafe["fix"] == "'=untrusted()" and unsafe["verification"] == "'+untrusted()"


def test_print_excerpts_preserve_escaped_source_on_screen() -> None:
    """Only long recorded snippets should be abbreviated in the PDF."""
    environment = builder._template_environment()
    path = Path(environment.get_template("report_readable.html").filename)
    source = path.read_text(encoding="utf-8")
    style = source.split("<style>", 1)[1].split("</style>", 1)[0]
    start = source.index("{% macro recorded_source(")
    end = source.index("{% macro metadata_text(")
    render = environment.from_string(source[start:end]).module.recorded_source
    options = "".join(f"<option>City {n}</option>\n" for n in range(120))
    short = '<input value="A&B">'
    long_line = "x" * 720 + "<script>throw Error()</script>"
    snippets = [short, options, long_line]
    markup = "".join(str(render("Recorded HTML", text)) for text in snippets)
    with sync_playwright() as playwright, closing(playwright.chromium.launch()) as browser:
        chromium_page = browser.new_page(java_script_enabled=False)
        chromium_page.set_content(f"<style>{style}</style>{markup}")
        assert chromium_page.locator("script,input,option").count() == 0
        code = chromium_page.locator("code")
        assert code.all_text_contents() == snippets
        notes = chromium_page.locator(".print-excerpt-note:visible")
        assert notes.count() == 0
        chromium_page.emulate_media(media="print")
        assert notes.count() == 2
        assert code.all_inner_texts() == [
            short, "".join(options.splitlines(True)[:12]), long_line[:720],
        ]
        chromium_page.emulate_media(media="screen")
        assert code.all_inner_texts() == snippets
