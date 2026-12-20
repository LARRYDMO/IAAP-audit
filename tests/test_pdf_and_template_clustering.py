"""Tests for PDF accessibility checks, template clustering, and crawl coverage."""

import http.server
import io
import json
import sqlite3
import threading
from pathlib import Path

import pypdf
import pytest
from playwright.sync_api import sync_playwright

from a11y_audit import safety
from a11y_audit.checks.pdf_checker import (
    audit_pdf,
    check_embedded_viewer,
    load_pdf_finding_scope,
)
from a11y_audit.config import AppConfig
from a11y_audit.crawler.clustering import cluster_by_skeleton, cluster_discovered_urls
from a11y_audit.report.builder import render_report_html
from a11y_audit.scan import run_scan


@pytest.fixture(autouse=True)
def allow_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    """Permit scanning localhost test server during tests."""
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


def test_untagged_pdf_produces_fail_findings() -> None:
    """Test PDF that lacks tags, title, lang produces specific FAIL findings mapped to WCAG."""
    sample_pdf_path = Path(__file__).parent / "fixtures" / "sample.pdf"
    pdf_bytes = sample_pdf_path.read_bytes()

    res = audit_pdf(pdf_bytes, url="https://example.com/sample.pdf")
    assert res["summary"]["status"] == "FAIL"
    assert len(res["summary"]["issues"]) >= 3
    findings = res["findings"]
    findings_by_rule = {f["rule_id"]: f for f in findings}

    # 1.3.1 Untagged
    assert "pdf-tagged" in findings_by_rule
    assert findings_by_rule["pdf-tagged"]["result"] == "FAIL"
    assert findings_by_rule["pdf-tagged"]["criterion"] == "1.3.1"

    # 2.4.2 Title missing
    assert "pdf-title" in findings_by_rule
    assert findings_by_rule["pdf-title"]["result"] == "FAIL"
    assert findings_by_rule["pdf-title"]["criterion"] == "2.4.2"

    # 3.1.1 Natural language missing
    assert "pdf-lang" in findings_by_rule
    assert findings_by_rule["pdf-lang"]["result"] == "FAIL"
    assert findings_by_rule["pdf-lang"]["criterion"] == "3.1.1"

    # 1.1.1 Image-only / lacking text
    assert "pdf-image-only" in findings_by_rule
    assert findings_by_rule["pdf-image-only"]["result"] == "FAIL"
    assert findings_by_rule["pdf-image-only"]["criterion"] == "1.1.1"


def test_tagged_titled_accessible_pdf_passes() -> None:
    """Run against a tagged, titled, accessible PDF -> passes with 0 FAIL findings."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(
            "<html><head><title>Accessible Doc</title></head><body>"
            "<h1>Accessible Document Heading</h1>"
            "<p>"
            + "This is an accessible English PDF with plenty of words to satisfy thresholds. " * 6
            + "</p></body></html>"
        )
        raw_pdf = page.pdf()
        browser.close()

    reader = pypdf.PdfReader(io.BytesIO(raw_pdf))
    writer = pypdf.PdfWriter()
    writer.append(reader)
    writer.add_metadata({"/Title": "Annual Financial Report 2026"})
    writer.root_object.update(
        {
            pypdf.generic.NameObject("/MarkInfo"): pypdf.generic.DictionaryObject(
                {pypdf.generic.NameObject("/Marked"): pypdf.generic.BooleanObject(True)}
            ),
            pypdf.generic.NameObject("/StructTreeRoot"): pypdf.generic.DictionaryObject(
                {
                    pypdf.generic.NameObject("/K"): pypdf.generic.DictionaryObject(
                        {pypdf.generic.NameObject("/S"): pypdf.generic.NameObject("/Document")}
                    )
                }
            ),
            pypdf.generic.NameObject("/Lang"): pypdf.generic.TextStringObject("en"),
            pypdf.generic.NameObject("/ViewerPreferences"): pypdf.generic.DictionaryObject(
                {pypdf.generic.NameObject("/DisplayDocTitle"): pypdf.generic.BooleanObject(True)}
            ),
        }
    )
    buf = io.BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    res = audit_pdf(pdf_bytes, url="https://example.com/accessible.pdf")
    assert res["summary"]["status"] == "PASS"
    assert len(res["summary"]["issues"]) == 0
    findings = res["findings"]

    fails = [f for f in findings if f["result"] == "FAIL"]
    assert len(fails) == 0, f"Expected 0 failures but got: {fails}"

    passes = [f for f in findings if f["result"] == "PASS"]
    passed_rules = {p["rule_id"] for p in passes}
    assert "pdf-tagged" in passed_rules
    assert "pdf-title" in passed_rules
    assert "pdf-lang" in passed_rules


def test_hindi_pdf_detected_and_flags_language_of_parts() -> None:
    """Hindi/Marathi PDF triggers Devanagari detection and 3.1.2 review on English page."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        hindi_text = (
            "यह एक परीक्षण दस्तावेज है जो हिंदी भाषा में लिखा गया है। "
            "इसमें पर्याप्त शब्द हैं ताकि भाषा पहचान सही ढंग से काम कर सके। "
        ) * 5
        page.set_content(
            "<html><head><title>Hindi Document</title></head><body>"
            f"<h1>दस्तावेज</h1><p>{hindi_text}</p></body></html>"
        )
        raw_pdf = page.pdf()
        browser.close()

    reader = pypdf.PdfReader(io.BytesIO(raw_pdf))
    writer = pypdf.PdfWriter()
    writer.append(reader)
    writer.add_metadata({"/Title": "हिंदी रिपोर्ट"})
    writer.root_object.update(
        {
            pypdf.generic.NameObject("/MarkInfo"): pypdf.generic.DictionaryObject(
                {pypdf.generic.NameObject("/Marked"): pypdf.generic.BooleanObject(True)}
            ),
            pypdf.generic.NameObject("/StructTreeRoot"): pypdf.generic.DictionaryObject({}),
            pypdf.generic.NameObject("/Lang"): pypdf.generic.TextStringObject("hi"),
            pypdf.generic.NameObject("/ViewerPreferences"): pypdf.generic.DictionaryObject(
                {pypdf.generic.NameObject("/DisplayDocTitle"): pypdf.generic.BooleanObject(True)}
            ),
        }
    )
    buf = io.BytesIO()
    writer.write(buf)

    res = audit_pdf(
        buf.getvalue(),
        url="https://example.com/hindi.pdf",
        host_page_url="https://example.com/en-portal",
        host_page_lang="en",
    )
    findings = res["findings"]
    rules = {f["rule_id"]: f for f in findings}

    assert "pdf-lang" in rules
    assert rules["pdf-lang"]["result"] == "PASS"

    # WCAG 3.1.2 Language of parts review
    assert "pdf-embedded-lang-parts" in rules
    assert rules["pdf-embedded-lang-parts"]["result"] == "NEEDS_REVIEW"
    assert rules["pdf-embedded-lang-parts"]["criterion"] == "3.1.2"


def test_embedded_viewer_controls_heuristic() -> None:
    """Check embedded viewer reporting toolbar=0&navpanes=0 under 1.4.4 & 2.4.5."""
    findings = check_embedded_viewer(
        iframe_src="/pdfjs/web/viewer.html?file=/doc.pdf#toolbar=0&navpanes=0",
        iframe_title="Policy Viewer",
        host_page_url="https://example.com/policy",
        has_download_link=False,
    )
    assert len(findings) == 1
    f = findings[0]
    assert f["rule_id"] == "pdf-viewer-controls-obscured"
    assert f["criterion"] == "1.4.4"
    assert f["result"] == "NEEDS_REVIEW"
    assert "No direct 'Download PDF' alternative link" in f["description"]


def test_template_clustering_deduplicates_url_list() -> None:
    """Clustering 16 URLs sharing /policy-viewer?id=... groups them into 1 cluster."""
    urls = [f"https://example.com/policy-viewer?id={i}" for i in range(1, 17)]
    sampled_urls, clusters_map = cluster_discovered_urls(urls, max_per_cluster=3)

    assert len(clusters_map) == 1
    c = list(clusters_map.values())[0]
    assert c.cluster_size == 16
    assert len(c.sampled_urls) == 3
    assert len(c.all_urls) == 16
    assert c.path_pattern == "/policy-viewer"
    assert len(sampled_urls) == 3


def test_template_clustering_can_group_by_dom_skeleton() -> None:
    """Rendered DOM skeletons, rather than paths, define template groups."""
    sampled, clusters = cluster_by_skeleton(
        {
            "https://example.test/a": "body(header nav main)",
            "https://example.test/b": "body(header nav main)",
            "https://example.test/c": "body(main footer)",
        },
        max_per_cluster=1,
    )
    assert len(clusters) == 2
    assert len(sampled) == 2
    assert sorted(cluster.cluster_size for cluster in clusters.values()) == [1, 2]


class MultiViewerHandler(http.server.BaseHTTPRequestHandler):
    """Local HTTP server serving 16 policy-viewer pages with an embedded PDF viewer."""

    def do_GET(self) -> None:
        if self.path.startswith("/policy-viewer"):
            import urllib.parse

            parsed_url = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed_url.query)
            doc_id = qs.get("id", ["1"])[0]
            distinct = "distinct" in qs
            pdf_path = f"/files/policy_{doc_id}.pdf" if distinct else "/files/policy.pdf"
            body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Policy Viewer - Document {doc_id}</title>
</head>
<body>
  <header>
    <nav><a href="#main-content">Skip to content</a></nav>
  </header>
  <main>
    <h1>Document Viewer {doc_id}</h1>
    <a href="{pdf_path}">Download Policy PDF {doc_id}</a>
    <iframe src="/viewer?file={pdf_path}#toolbar=0&navpanes=0"
            title="PDF Document Viewer {doc_id}"></iframe>
  </main>
  <footer><p>&copy; 2026 Test Organization</p></footer>
</body>
</html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body.encode("utf-8"))))
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
        elif self.path.startswith("/files/policy"):
            sample_pdf_path = Path(__file__).parent / "fixtures" / "sample.pdf"
            content = sample_pdf_path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        elif self.path.startswith("/viewer"):
            body = "<html><body>Viewer Shell</body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body.encode("utf-8"))))
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args: object) -> None:
        pass


@pytest.fixture(scope="module")
def multi_viewer_server() -> tuple[str, int]:
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MultiViewerHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield ("127.0.0.1", port)
    server.shutdown()


def test_multi_viewer_scan_reports_one_template_finding_with_16_urls(
    multi_viewer_server: tuple[str, int], tmp_path: Path
) -> None:
    """Sixteen observed viewer references share one PDF and one redacted display path."""
    host, port = multi_viewer_server
    urls = [f"http://{host}:{port}/policy-viewer?id={i}" for i in range(1, 17)]
    authorized = {host, f"{host}:{port}"}

    cfg = AppConfig()
    cfg.database_path = str(tmp_path / "audit.db")
    cfg.page_delay_seconds = 0.0
    cfg.ai_analysis_enabled = False

    result = run_scan(
        urls=urls,
        config=cfg,
        authorized=authorized,
        output_dir=tmp_path,
        no_ai=True,
    )

    db_path = tmp_path / "audit.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    # 1. Verify Crawl Coverage
    cov_row = conn.execute(
        "SELECT * FROM crawl_coverage WHERE scan_id = ?", (result.scan_id,)
    ).fetchone()
    assert cov_row is not None
    assert cov_row["discovered_count"] >= 16
    # Each viewer has an iframe: upstream deliberately inspects every interactive
    # page, even when its template matches. Document identity still deduplicates.
    assert cov_row["sampled_count"] == cov_row["discovered_count"] == 17
    assert cov_row["skipped_template_count"] == 0

    # 2. Verify Template Cluster recorded
    t_rows = conn.execute(
        "SELECT * FROM template_clusters WHERE scan_id = ?", (result.scan_id,)
    ).fetchall()
    assert len(t_rows) >= 1
    main_cluster = t_rows[0]
    assert main_cluster["cluster_size"] == 16
    assert main_cluster["sampled_count"] == 16

    # 3. Count measured page references independently of redacted display URLs.
    f_rows = conn.execute(
        "SELECT * FROM findings WHERE rule_id = 'pdf-tagged'",
    ).fetchall()

    assert len(f_rows) == 1, f"Expected 1 grouped template finding, got {len(f_rows)}"
    f = f_rows[0]
    assert f["occurrence_count"] == 16
    aff_urls = json.loads(f["affected_urls"])
    assert len(aff_urls) == 1
    scope = load_pdf_finding_scope(conn, result.scan_id, "pdf-tagged")
    assert scope["document_count"] == 1
    assert scope["host_reference_count"] == len(scope["host_page_ids"]) == 16
    assert len(scope["display_host_urls"]) == 1
    assert (
        len(
            conn.execute(
                "SELECT DISTINCT page_id FROM finding_occurrences WHERE finding_id = ?",
                (f["id"],),
            ).fetchall()
        )
        == 16
    )

    cr_rows = conn.execute(
        "SELECT * FROM check_results WHERE rule_id = 'pdf-viewer-controls-obscured'",
    ).fetchall()
    assert len(cr_rows) >= 1

    # 4. Verify Document Audits recorded the PDF evaluation
    doc_rows = conn.execute(
        "SELECT * FROM document_audits WHERE scan_id = ?", (result.scan_id,)
    ).fetchall()
    assert len(doc_rows) >= 1
    doc = doc_rows[0]
    assert doc["is_tagged"] == 0
    assert doc["has_title"] == 0

    # 5. Render HTML report and verify coverage and template banners
    html = render_report_html(conn, result.scan_id)
    assert "Discovery / inspection:" in html
    assert f"{cov_row['discovered_count']} discovered; {cov_row['sampled_count']} sampled" in html
    assert "JSON URL inventory retains every candidate disposition" in html
    assert "16 host references" in html
    assert "Document accessibility" in html
    assert "PDF Document Viewer" in html or "policy.pdf" in html or "sample.pdf" in html


def test_16_viewer_pages_produce_16_pdf_rows(
    multi_viewer_server: tuple[str, int], tmp_path: Path
) -> None:
    """16 viewer pages linking to 16 distinct PDFs produce 16 PDF rows in report."""
    host, port = multi_viewer_server
    urls = [f"http://{host}:{port}/policy-viewer?id={i}&distinct=1" for i in range(1, 17)]
    authorized = {host, f"{host}:{port}"}

    cfg = AppConfig()
    cfg.database_path = str(tmp_path / "audit_16.db")
    cfg.page_delay_seconds = 0.0
    cfg.ai_analysis_enabled = False

    result = run_scan(
        urls=urls,
        config=cfg,
        authorized=authorized,
        output_dir=tmp_path,
        no_ai=True,
    )

    conn = sqlite3.connect(str(tmp_path / "audit_16.db"))
    conn.row_factory = sqlite3.Row

    # 1. 16 distinct PDF documents audited
    doc_rows = conn.execute(
        "SELECT * FROM document_audits WHERE scan_id = ? ORDER BY id", (result.scan_id,)
    ).fetchall()
    assert len(doc_rows) == 16, f"Expected 16 distinct PDF rows, got {len(doc_rows)}"
    scope = load_pdf_finding_scope(conn, result.scan_id, "pdf-lang")
    assert scope["document_count"] == 16
    assert scope["host_reference_count"] == len(scope["host_page_ids"]) == 16
    assert len(scope["display_host_urls"]) == 1

    # 2. Every untagged/missing title PDF has status FAIL
    for r in doc_rows:
        raw = json.loads(r["raw_details"])
        assert raw["summary"]["status"] == "FAIL"
        assert len(raw["summary"]["issues"]) > 0

    # 3. Grouped findings created for 16 PDFs
    grouped_lang = conn.execute(
        "SELECT * FROM findings WHERE public_id = 'F-PDF-LANG-GROUPED'"
    ).fetchone()
    assert grouped_lang is not None
    assert "16 of 16 documents have no document language" in grouped_lang["title"]

    # 4. Render HTML report and verify 16 PDF rows in Document Accessibility table
    html = render_report_html(conn, result.scan_id)
    assert "Document accessibility" in html
    assert "16 of 16 documents have no document language" in html
    assert "'element'" not in html
    assert "Manual fix required: Manual" not in html
    assert "hosted on 0 pages" not in html
    for i in range(1, 17):
        assert f"policy_{i}.pdf" in html
    assert "Pages with text:" in html
    assert "16 documents, 16 host references" in html
