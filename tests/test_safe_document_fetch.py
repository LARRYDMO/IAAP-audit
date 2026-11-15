"""Redirect authorization, streaming limits, and document reference accounting."""

import hashlib
import io
import json
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from a11y_audit.checks.pdf_checker import (
    audit_page_pdf_documents,
    compute_pdf_document_counts,
    download_and_audit_pdf,
    group_pdf_findings,
    load_pdf_finding_scope,
    load_pdf_stage_counts,
)
from a11y_audit.crawler.safe_fetch import FetchError, FetchResult, fetch_bytes
from a11y_audit.db.models import init_db
from a11y_audit.safety import SafetyError


class Response(io.BytesIO):
    def __init__(self, content=b"%PDF-1.4\n", *, content_type="application/pdf", declared=None):
        super().__init__(content)
        self.status = 200
        self.headers = {"Content-Type": content_type}
        if declared is not None:
            self.headers["Content-Length"] = str(declared)
        self.read_limits = []

    def read(self, size=-1):
        self.read_limits.append(size)
        return super().read(size)


def _redirect(url, location):
    headers = Message()
    headers["Location"] = location
    return HTTPError(url, 302, "Found", headers, io.BytesIO())


def _transport(monkeypatch, responses):
    requests = []

    def open_request(request, timeout):
        requests.append((request.full_url, timeout))
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: SimpleNamespace(
        open=open_request,
    ))
    return requests


def test_every_redirect_hop_is_authorized_before_request(monkeypatch):
    transport_secret = "signed-transport-secret-7bc4"
    start = f"https://public.example/report.pdf?signature={transport_secret}"
    blocked_target = "http://127.0.0.1/admin"
    requests = _transport(monkeypatch, [_redirect(start, blocked_target)])
    checked = []

    def validate(url, authorized):
        checked.append(url)
        if "127.0.0.1" in url:
            raise SafetyError("blocked private IP")

    with pytest.raises(FetchError, match="unsafe/unauthorized address") as failure:
        fetch_bytes(start, {"public.example"}, max_bytes=100, validate=validate)
    assert [url for url, _ in requests] == [start]
    assert checked == [start, blocked_target]
    assert failure.value.url == blocked_target
    assert transport_secret not in str(failure.value)
    assert transport_secret not in failure.value.url


def test_relative_redirect_preserves_signed_transport_and_bounded_stream(monkeypatch):
    first = "https://example.test/link"
    body = Response(b"%PDF-1.4\nbody")
    requests = _transport(monkeypatch, [_redirect(first, "/doc.pdf?token=secret"), body])
    checked = []
    result = fetch_bytes(first, {"example.test"}, max_bytes=30,
                         validate=lambda url, auth: checked.append(url))
    assert result.content == b"%PDF-1.4\nbody" and result.redirect_count == 1
    assert checked == [request[0] for request in requests]
    assert requests[-1][0].endswith("?token=secret")
    assert all(0 < limit <= 31 for limit in body.read_limits)


@pytest.mark.parametrize("declared", [None, 1000])
def test_response_body_limit_is_enforced_before_or_during_stream(monkeypatch, declared):
    body = Response(b"x" * 40, declared=declared)
    _transport(monkeypatch, [body])
    with pytest.raises(FetchError, match="size limit"):
        fetch_bytes("https://example.test/doc", {"example.test"}, max_bytes=10,
                    validate=lambda *args: None)
    assert not body.read_limits if declared else body.read_limits == [11]


def test_redirect_loop_and_incomplete_body_are_explicit_failures(monkeypatch):
    url = "https://example.test/doc"
    requests = _transport(monkeypatch, [_redirect(url, url)])
    with pytest.raises(FetchError, match="redirect loop"):
        fetch_bytes(url, {"example.test"}, max_bytes=10, validate=lambda *args: None)
    assert len(requests) == 1
    _transport(monkeypatch, [Response(b"short", declared=9)])
    with pytest.raises(FetchError, match="incomplete"):
        fetch_bytes(url, {"example.test"}, max_bytes=10, validate=lambda *args: None)


@pytest.mark.parametrize("content,content_type", [
    (b"<html>login required</html>", "text/html"),
    (b"not a PDF", "application/pdf"),
])
def test_non_pdf_response_never_runs_accessibility_checks(monkeypatch, content, content_type):
    monkeypatch.setattr("a11y_audit.crawler.safe_fetch.fetch_bytes", lambda *args, **kwargs:
                        FetchResult(content, args[0], content_type, 200, 0))
    result = download_and_audit_pdf("https://example.test/doc.pdf?token=secret", {"example.test"})
    assert result["summary"]["status"] == "NOT_TESTED"
    assert result["summary"]["stages"]["accessibility_checks"] == "NOT_TESTED"
    assert result["findings"] == []
    assert "secret" not in json.dumps(result)


def test_browser_cookies_are_copied_without_unbounded_browser_body(monkeypatch):
    captured_handlers = []
    page = SimpleNamespace(context=SimpleNamespace(cookies=lambda urls: [{
        "name": "session", "value": "private", "domain": "example.test", "path": "/",
        "secure": True, "expires": -1,
    }]))
    monkeypatch.setattr("urllib.request.build_opener", lambda *handlers: (
        captured_handlers.extend(handlers)
        or SimpleNamespace(open=lambda *args, **kwargs: Response())
    ))
    fetch_bytes("https://example.test/doc.pdf", {"example.test"}, max_bytes=100,
                page=page, validate=lambda *args: None)
    jar = captured_handlers[1].cookiejar
    assert [(cookie.name, cookie.domain, cookie.secure) for cookie in jar] == [
        ("session", "example.test", True),
    ]


def test_document_identity_and_all_referring_pages(tmp_path, monkeypatch):
    content = (Path(__file__).parent / "fixtures" / "sample.pdf").read_bytes()
    fetched_urls = []

    def fetch(url, *args, **kwargs):
        fetched_urls.append(url)
        return FetchResult(content, url, "application/pdf", 200, 0)

    monkeypatch.setattr("a11y_audit.crawler.safe_fetch.fetch_bytes", fetch)
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    urls = ["https://example.test/report.pdf", "https://example.test/report.pdf",
            "https://different.test/report.pdf"]
    for index, target in enumerate(urls, start=1):
        host_url = f"https://example.test/page{index}"
        conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (?, 1, ?)", (index, host_url))
        page = SimpleNamespace(url=host_url, evaluate=lambda script, target=target:
                               "en" if "document.documentElement.lang" in script else
                               [{"type": "link", "src": target}])
        audit_page_pdf_documents(page, conn, index, 1, tmp_path,
                                 {"example.test", "different.test"})
    rows = conn.execute("SELECT * FROM document_audits ORDER BY id").fetchall()
    assert len(rows) == len(fetched_urls) == 2
    first = json.loads(rows[0]["raw_details"])["summary"]
    assert first["host_page_ids"] == [1, 2]
    assert first["host_page_urls"] == ["https://example.test/page1", "https://example.test/page2"]
    assert first["resource_key"] == hashlib.sha256(urls[0].encode()).hexdigest()
    counts = compute_pdf_document_counts(rows)
    assert counts["document_count"] == 2 and counts["host_page_count"] == 3
    scope = load_pdf_finding_scope(conn, 1, "pdf-tagged")
    assert scope["document_count"] == 2 and scope["host_reference_count"] == 3
    assert scope["host_page_ids"] == [1, 2, 3]
    assert conn.execute("SELECT COUNT(DISTINCT page_id) FROM check_results").fetchone()[0] == 3
    original_evidence = conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0]
    original_finding_ids = {row[0] for row in conn.execute("SELECT id FROM findings")}
    group_pdf_findings(conn, 1)
    assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == original_evidence
    grouped_id = conn.execute(
        "SELECT id FROM findings WHERE public_id = 'F-PDF-TAGGED-GROUPED'"
    ).fetchone()[0]
    actual_pages = {row[0] for row in conn.execute(
        "SELECT DISTINCT page_id FROM finding_occurrences WHERE finding_id = ?", (grouped_id,),
    )}
    assert actual_pages == {1, 2, 3}
    measured_scope = load_pdf_finding_scope(conn, 1, "pdf-tagged", grouped_id)
    assert measured_scope["scope_known"] is True
    assert measured_scope["document_count"] == 2
    assert measured_scope["host_reference_count"] == 3
    redirected = {
        row[0] for row in conn.execute("SELECT original_finding_id FROM finding_redirects")
    }
    remaining = {row[0] for row in conn.execute("SELECT id FROM findings")}
    assert original_finding_ids <= redirected | remaining


def test_downloaded_unparseable_pdf_has_separate_stage_counts(tmp_path, monkeypatch):
    monkeypatch.setattr("a11y_audit.crawler.safe_fetch.fetch_bytes", lambda *args, **kwargs:
                        FetchResult(b"%PDF-invalid", args[0], "application/pdf", 200, 0))
    result = download_and_audit_pdf("https://example.test/broken.pdf", {"example.test"})
    summary = result["summary"]
    assert summary["fetch_status"] == "COMPLETED" and summary["parse_status"] == "FAILED"
    assert summary["status"] == "NOT_TESTED" and result["findings"] == []
    conn = init_db(tmp_path / "stages.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    conn.execute(
        "INSERT INTO document_audits (scan_id, url, file_size_bytes, raw_details) "
        "VALUES (1, ?, ?, ?)",
        (summary["url"], summary["file_size_bytes"], json.dumps(result)),
    )
    stages = load_pdf_stage_counts(conn, 1)
    assert stages["fetched"] == stages["parse_failed"] == stages["not_tested"] == 1
    assert stages["failed_fetch"] == stages["parsed"] == stages["checks_completed"] == 0


def test_grouped_manual_pdf_checks_keep_actual_review_evidence_without_prior_findings(tmp_path):
    conn = init_db(tmp_path / "review.db")
    conn.execute("INSERT INTO scans (id, urls, status) VALUES (1, '[]', 'pending')")
    for index in (1, 2):
        conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (?, 1, ?)",
                     (index, f"https://example.test/page{index}"))
        finding = {"rule_id": "pdf-bookmarks", "result": "NEEDS_REVIEW",
                   "selector": "pdf:catalog/Outlines", "document_resource_key": f"doc-{index}"}
        raw = {"summary": {"status": "REVIEW", "resource_key": f"doc-{index}",
                           "host_page_ids": [index]}, "findings": [finding]}
        conn.execute(
            "INSERT INTO document_audits (scan_id,page_id,url,file_size_bytes,is_tagged,"
            "has_title,display_doc_title,catalog_lang,lang_match,raw_details) "
            "VALUES (1,?,?,10,1,1,1,'en',1,?)",
            (index, f"https://example.test/doc{index}.pdf", json.dumps(raw)),
        )
        conn.execute(
            "INSERT INTO check_results (page_id,rule_id,result,detail) "
            "VALUES (?,'pdf-bookmarks','NEEDS_REVIEW',?)", (index, json.dumps(finding)),
        )
    group_pdf_findings(conn, 1)
    grouped = conn.execute("SELECT * FROM findings WHERE rule_id='pdf-bookmarks'").fetchone()
    assert grouped["finding_status"] == "NEEDS_REVIEW"
    assert grouped["occurrence_count"] == 2
    check = conn.execute("SELECT result FROM check_results WHERE id=?",
                         (grouped["check_result_id"],)).fetchone()
    assert check["result"] == "NEEDS_REVIEW"
    scope = load_pdf_finding_scope(conn, 1, "pdf-bookmarks", grouped["id"])
    assert scope["document_count"] == scope["host_reference_count"] == 2
