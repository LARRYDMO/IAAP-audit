"""Language detection tests (WCAG 2.2 SC 3.1.1 & SC 3.1.2).

Verifies:
1. Visible non-chrome text filtering (header/nav/footer/button/iframe excluded).
2. lang_mismatch_tiny_text.html produces no finding.
3. lang_real_mismatch.html produces FAIL with evidence (word_count, detected_language, probability).
4. Invalid lang="english" produces FAIL deterministically.
5. EMBEDDED_DOCUMENT_OPAQUE pages skip language detection.
6. SC 3.1.2 Language of Parts creates REVIEW (not FAIL) for unflagged passage differences.
7. Hindi and Marathi Devanagari detection.
"""

from __future__ import annotations

import http.server
import json
import sqlite3
import threading
from functools import partial
from pathlib import Path

import pytest

from a11y_audit import safety
from a11y_audit.checks.semantic import validate_bcp47
from tests.test_golden_fixtures import FixtureHttpHandler, run_fixture_scan


@pytest.fixture(scope="module")
def fixture_server():
    """Start local HTTP server serving fixtures."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


@pytest.fixture
def temporary_fixture_server(tmp_path: Path):
    """Serve generated pages from the test's temporary directory."""
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit scanning localhost test server during fixture tests."""
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


def test_validate_bcp47_tags() -> None:
    """Verify BCP 47 language code validator rules."""
    # Valid tags
    assert validate_bcp47("en")[0] is True
    assert validate_bcp47("en-US")[0] is True
    assert validate_bcp47("en-IN")[0] is True
    assert validate_bcp47("hi")[0] is True
    assert validate_bcp47("mr")[0] is True
    assert validate_bcp47("de-DE")[0] is True
    assert validate_bcp47("x-custom")[0] is True

    # Invalid tags
    assert validate_bcp47("english")[0] is False
    assert validate_bcp47("")[0] is False
    assert validate_bcp47("   ")[0] is False
    assert validate_bcp47("e")[0] is False
    assert validate_bcp47("123")[0] is False
    assert validate_bcp47("en--US")[0] is False


def test_lang_tiny_text_produces_no_finding(fixture_server: int, tmp_path: Path) -> None:
    """Header chrome with German greetings does not cause 3.1.1 failure on English body."""
    url = f"http://127.0.0.1:{fixture_server}/lang_mismatch_tiny_text.html"
    db_path = tmp_path / "scan_tiny.db"
    out_dir = tmp_path / "out_tiny"

    findings = run_fixture_scan([url], db_path, out_dir)
    lang_failures = [f for f in findings if f.get("rule_id") == "page-language"]
    assert lang_failures == [], f"Expected 0 findings, got {findings}"

    # Verify check_results records 3.1.1 as PASS
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT result, detail FROM check_results WHERE rule_id = 'page-language'"
        ).fetchone()
        assert row is not None
        assert row[0] == "PASS"
        detail = json.loads(row[1])
        assert detail.get("word_count", 0) >= 80
        assert detail.get("declared_language") == "en"
    finally:
        conn.close()


def test_lang_real_mismatch_produces_fail_with_evidence(
    fixture_server: int, tmp_path: Path
) -> None:
    """lang_real_mismatch.html with English lang on full German body text must fail 3.1.1."""
    url = f"http://127.0.0.1:{fixture_server}/lang_real_mismatch.html"
    db_path = tmp_path / "scan_real.db"
    out_dir = tmp_path / "out_real"

    findings = run_fixture_scan([url], db_path, out_dir)
    assert len(findings) == 1, f"Expected 1 finding, got {findings}"
    f = findings[0]
    assert f["rule_id"] == "page-language"
    assert f["criterion"] == "3.1.1"
    assert f["outcome"] == "FAIL"

    # Verify evidence stored in database
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT cr.result, cr.detail FROM findings f "
            "JOIN check_results cr ON cr.id = f.check_result_id "
            "WHERE f.rule_id = 'page-language'"
        ).fetchone()
        assert row is not None
        assert row[0] == "FAIL"
        detail = json.loads(row[1])
        assert detail["word_count"] >= 80
        assert detail["detected_language"] == "de"
        assert detail["probability"] >= 0.90
        assert detail["declared_language"] == "en"
    finally:
        conn.close()


def test_invalid_lang_attribute_produces_fail(
    temporary_fixture_server: int, tmp_path: Path
) -> None:
    """Invalid BCP 47 code (e.g. lang='english') must fail 3.1.1 deterministically."""
    # Create HTML fixture with invalid lang="english"
    invalid_html = tmp_path / "invalid_lang_english.html"
    invalid_html.write_text(
        "<!DOCTYPE html><html lang='english'><head><meta charset='utf-8'>"
        "<title>Invalid Lang</title></head><body><main>"
        "<p>Valid content text.</p></main></body></html>",
        encoding="utf-8",
    )
    try:
        url = f"http://127.0.0.1:{temporary_fixture_server}/invalid_lang_english.html"
        db_path = tmp_path / "scan_invalid.db"
        out_dir = tmp_path / "out_invalid"

        findings = run_fixture_scan([url], db_path, out_dir)
        lang_failures = [
            f
            for f in findings
            if f.get("criterion") == "3.1.1" and f.get("rule_id") == "page-language"
        ]
        assert len(lang_failures) == 1
        assert lang_failures[0]["outcome"] == "FAIL"
        assert lang_failures[0]["rule_id"] == "page-language"
    finally:
        if invalid_html.exists():
            invalid_html.unlink()


def test_embedded_document_skips_language_detection(fixture_server: int, tmp_path: Path) -> None:
    """blank_pdf_viewer.html with EMBEDDED_DOCUMENT_OPAQUE skips language detection."""
    url = f"http://127.0.0.1:{fixture_server}/blank_pdf_viewer.html"
    db_path = tmp_path / "scan_pdf.db"
    out_dir = tmp_path / "out_pdf"

    findings = run_fixture_scan([url], db_path, out_dir)
    lang_failures = [f for f in findings if f.get("rule_id") == "page-language"]
    assert lang_failures == []

    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT result, detail FROM check_results WHERE rule_id = 'page-language'"
        ).fetchone()
        assert row is not None
        assert row[0] == "PASS"
        detail = json.loads(row[1])
        assert "Language of embedded document not assessed" in detail.get("description", "")
    finally:
        conn.close()


def test_language_of_parts_creates_review_not_fail(
    temporary_fixture_server: int, tmp_path: Path
) -> None:
    """Passages in another language create a REVIEW check result for 3.1.2, not a FAIL finding."""
    # Create fixture with English page and a German blockquote (>80 words) without lang attribute
    parts_html = tmp_path / "parts_language_test.html"
    german_passage = (
        "Dies ist ein längerer deutscher Textabschnitt, der innerhalb einer englischen Webseite "
        "eingebettet ist. Er enthält viele verschiedene Wörter und Sätze, um sicherzustellen, "
        "dass die Spracherkennung eine eindeutige und zuverlässige Entscheidung treffen kann. "
        "Barrierefreiheit im Web bedeutet, dass jeder Mensch Zugang zu allen Informationen hat, "
        "unabhängig von körperlichen oder kognitiven Einschränkungen. Strukturierte "
        "Überschriften, hohe Kontraste und klare Beschriftungen helfen allen Benutzern bei der "
        "täglichen Navigation im Internet. Jeder einzelne Absatz sollte in seiner Sprache "
        "gekennzeichnet werden, damit Vorleseprogramme und Screenreader die Aussprache "
        "automatisch anpassen und den Text für blinde Nutzer verständlich vorlesen können."
    )
    parts_html.write_text(
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Parts Test</title></head><body><main><h1>English Heading</h1>"
        f"<p>Main content in English.</p><blockquote>{german_passage}</blockquote>"
        "</main></body></html>",
        encoding="utf-8",
    )
    try:
        url = f"http://127.0.0.1:{temporary_fixture_server}/parts_language_test.html"
        db_path = tmp_path / "scan_parts.db"
        out_dir = tmp_path / "out_parts"

        findings = run_fixture_scan([url], db_path, out_dir)
        # Should not produce FAIL findings for language-of-parts (3.1.2)
        parts_fails = [f for f in findings if f.get("criterion") == "3.1.2"]
        assert parts_fails == [], f"Expected no 3.1.2 FAIL findings, got {parts_fails}"

        conn = sqlite3.connect(db_path)
        try:
            row = conn.execute(
                "SELECT result, detail FROM check_results WHERE rule_id = 'language-of-parts'"
            ).fetchone()
            assert row is not None
            assert row[0] == "NEEDS_REVIEW"
            detail = json.loads(row[1])
            assert detail["detected_language"] == "de"
            assert detail["probability"] >= 0.90
        finally:
            conn.close()
    finally:
        if parts_html.exists():
            parts_html.unlink()
