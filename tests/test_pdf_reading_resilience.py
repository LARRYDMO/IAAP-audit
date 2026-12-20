"""Actual PDF reading, explicit viewer discovery, bounded transport and temp cleanup."""

import http.server
import io
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import quote

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from a11y_audit.checks import pdf_checker
from a11y_audit.crawler.document_targets import pdf_target_url, single_wrapper_pdf
from a11y_audit.crawler.safe_fetch import FetchError, browser_fetch_bytes
from a11y_audit.db.models import init_db


@pytest.fixture
def readable_pdf():
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({
        NameObject('/F1'): writer._add_object(font),
    })})
    text = (b'Readable PDF document with actual selectable English words '
            b'for reliable text extraction.')
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F1 12 Tf 20 200 Td (' + text + b') Tj ET')
    page[NameObject('/Contents')] = writer._add_object(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


@pytest.fixture
def document_server(readable_pdf, monkeypatch):
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path.startswith('/viewer'):
                body = b'<html><iframe src="docs/report.pdf?token=signed-query"></iframe></html>'
                content_type = 'text/html'
            elif self.path.startswith('/download'):
                body = readable_pdf
                content_type = 'text/plain'
            elif self.path.startswith(('/docs/report.pdf', '/signed')):
                body = readable_pdf
                content_type = 'application/octet-stream'
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            if self.path.startswith('/download'):
                self.send_header('Content-Disposition', 'attachment; filename="policy.pdf"')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    # Only this controlled server is allowed to use loopback, within this test.
    monkeypatch.setattr('a11y_audit.safety.resolve_and_check_host',
                        lambda host: host == '127.0.0.1')
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f'http://127.0.0.1:{server.server_port}', requests
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


@pytest.mark.parametrize('path', ['/signed?Signature=keep-for-transport', '/download', '/viewer'])
def test_actual_http_downloads_are_read_and_query_identity_is_preserved(document_server, path):
    base, requests = document_server
    result = pdf_checker.download_and_audit_pdf(base + path, {'127.0.0.1'},
                                               host_page_url=base + '/page')
    summary = result['summary']
    assert summary['fetch_status'] == summary['parse_status'] == 'COMPLETED'
    assert summary['text_extraction_status'] == 'COMPLETED'
    assert summary['extracted_character_count'] > 60
    assert summary['extracted_word_count'] >= 12
    assert summary['is_image_only'] is False
    assert summary['temporary_download'] and summary['temporary_file_removed']
    assert requests[0] == path
    if path == '/viewer':
        assert requests == ['/viewer', '/docs/report.pdf?token=signed-query']
        assert summary['resolved_url'].endswith('/docs/report.pdf')
    assert 'signed-query' not in json.dumps(result)
    assert 'keep-for-transport' not in json.dumps(result)


@pytest.mark.parametrize('content_kind', ['readable', 'corrupt', 'encrypted', 'blank'])
def test_local_temporary_file_is_closed_and_removed_on_all_parse_outcomes(
    tmp_path, monkeypatch, readable_pdf, content_kind,
):
    original_reader = pdf_checker.pypdf.PdfReader
    inspected_paths = []

    def reader(stream, **kwargs):
        source = Path(stream.name)
        inspected_paths.append(source)
        assert source.is_file() and source.read_bytes()
        assert kwargs['strict'] is False
        return original_reader(stream, **kwargs)

    monkeypatch.setattr(pdf_checker.pypdf, 'PdfReader', reader)
    monkeypatch.setattr(pdf_checker.tempfile, 'tempdir', str(tmp_path))
    content = readable_pdf
    if content_kind == 'corrupt':
        content = b'%PDF-1.4\nthis is not a PDF body'
    elif content_kind in {'encrypted', 'blank'}:
        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        if content_kind == 'encrypted':
            writer.encrypt('nonempty-password')
        output = io.BytesIO()
        writer.write(output)
        content = output.getvalue()
    result = pdf_checker.audit_pdf(content, 'https://public.example/policy.pdf')
    assert len(inspected_paths) == 1
    assert not inspected_paths[0].exists()
    assert list(tmp_path.iterdir()) == []
    summary = result['summary']
    assert summary['temporary_file_removed']
    if content_kind in {'corrupt', 'encrypted'}:
        assert summary['parse_status'] == 'FAILED'
        assert summary['status'] == summary['accessibility_status'] == 'NOT_TESTED'
        assert result['findings'] == []
        assert summary['is_image_only'] is False
    if content_kind == 'encrypted':
        assert summary['parse_reason'] == 'PASSWORD_REQUIRED'


def test_empty_user_password_encrypted_pdf_remains_readable(readable_pdf):
    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(readable_pdf)))
    writer.encrypt('', owner_password='owner-password')
    output = io.BytesIO()
    writer.write(output)
    result = pdf_checker.audit_pdf(output.getvalue(), 'https://public.example/policy.pdf')
    assert result['summary']['parse_status'] == 'COMPLETED'
    assert result['summary']['text_extraction_status'] == 'COMPLETED'


def test_repairable_pdf_header_prefix_is_read_with_non_strict_parser(monkeypatch, readable_pdf):
    from a11y_audit.crawler.safe_fetch import FetchResult

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', lambda url, *args, **kwargs:
                        FetchResult(b'\r\n' * 12 + readable_pdf, url, 'application/pdf', 200, 0))
    result = pdf_checker.download_and_audit_pdf('https://public.example/policy.pdf',
                                               {'public.example'})
    assert result['summary']['fetch_status'] == result['summary']['parse_status'] == 'COMPLETED'
    assert result['summary']['text_extraction_status'] == 'COMPLETED'


def test_viewer_hops_share_one_deadline_and_do_not_skip_body_limit(monkeypatch):
    from a11y_audit.crawler.safe_fetch import FetchResult

    clock = [0.0]
    requests = []
    monkeypatch.setattr(pdf_checker, 'monotonic', lambda: clock[0])
    monkeypatch.setattr(pdf_checker, 'validate_url', lambda *args: None)

    def viewer(url, authorized, **kwargs):
        kwargs['validate'](url, authorized)
        requests.append((url, kwargs['timeout_seconds']))
        clock[0] += 4
        target = 'final.pdf' if url.endswith('/next.pdf') else 'next.pdf'
        return FetchResult(f'<html><iframe src="{target}"></iframe></html>'.encode(), url,
                           'text/html', 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', viewer)
    result = pdf_checker.download_and_audit_pdf('https://public.example/viewer', {'public.example'},
                                               timeout_seconds=5)
    assert requests == [('https://public.example/viewer', 5),
                        ('https://public.example/next.pdf', 1)]
    assert result['summary']['status'] == 'NOT_TESTED'
    assert 'deadline exceeded' in result['summary']['error']

    clock[0] = 0
    requests.clear()
    result = pdf_checker.download_and_audit_pdf('https://public.example/viewer', {'public.example'},
                                               max_bytes=10, timeout_seconds=5)
    assert len(requests) == 1
    assert result['summary']['fetch_status'] == 'FAILED'
    assert 'size limit' in result['summary']['error']


def test_text_parser_exceptions_are_partial_checks_not_image_only(monkeypatch, readable_pdf):
    def broken(*args, **kwargs):
        raise ValueError('broken text operators')

    monkeypatch.setattr('pypdf._page.PageObject.extract_text', broken)
    monkeypatch.setitem(sys.modules, 'pdfminer.high_level',
                        SimpleNamespace(extract_text_to_fp=broken))
    monkeypatch.setitem(sys.modules, 'pdfminer.layout', SimpleNamespace(LAParams=lambda: None))
    result = pdf_checker.audit_pdf(readable_pdf, 'https://public.example/policy.pdf')
    summary = result['summary']
    assert summary['parse_status'] == 'COMPLETED'
    assert summary['accessibility_status'] == 'PARTIAL'
    assert summary['text_extraction_status'] == 'FAILED'
    assert summary['is_image_only'] is False
    assert summary['page_extraction'][0]['extraction_status'] == 'FAILED'
    assert not any(finding['rule_id'] == 'pdf-image-only' for finding in result['findings'])
    assert next(f for f in result['findings'] if f['rule_id'] == 'pdf-text-extraction')[
        'result'] == 'NEEDS_REVIEW'


def test_wrapper_targets_are_unambiguous_relative_and_http_only():
    base = 'https://public.example/pdfjs/web/viewer.html'
    raw = '../docs/policy.pdf?Signature=preserved'
    assert pdf_target_url('?file=' + quote(raw, safe=''), base) == (
        'https://public.example/pdfjs/docs/policy.pdf?Signature=preserved')
    assert pdf_target_url('blob:https://public.example/1234', base, declared_pdf=True) is None
    assert single_wrapper_pdf(b'<script>location="/invented.pdf"</script>', base) is None
    assert single_wrapper_pdf(b'<a href="one.pdf">one</a><a href="two.pdf">two</a>', base) is None


def test_published_download_queries_are_fetched_without_guessing_file_paths():
    base = 'https://public.example/page'
    for resource in ['/download?file=policy.pdf&Signature=keep-this',
                     '/direct.pdf?file=policy.pdf&Signature=keep-this']:
        assert pdf_target_url(resource, base) == 'https://public.example' + resource


def test_untrusted_embedded_wrapper_target_never_reaches_transport(monkeypatch, readable_pdf):
    from a11y_audit.crawler.safe_fetch import FetchResult

    requested = []

    def fetch(url, authorized, **kwargs):
        kwargs['validate'](url, authorized)
        requested.append(url)
        return FetchResult(b'<html><embed src="http://169.254.169.254/secret.pdf"></html>',
                           url, 'text/html', 200, 0)

    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)
    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', fetch)
    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.browser_fetch_bytes',
                        lambda *args, **kwargs: pytest.fail('unsafe retry'))
    result = pdf_checker.download_and_audit_pdf('https://public.example/viewer', {'public.example'},
                                               host_page_url='https://public.example/page',
                                               page=object())
    assert requested == ['https://public.example/viewer']
    assert result['summary']['status'] == 'NOT_TESTED'
    assert result['summary']['failure_url'] == 'http://169.254.169.254/secret.pdf'


def test_cors_fallback_streams_and_never_buffers_playwright_request_body(monkeypatch):
    class Response(io.BytesIO):
        status = 200
        headers = {}

        def read(self, size=-1):
            assert size <= 11
            return super().read(size)

    page = SimpleNamespace(
        evaluate=lambda *args: {'cors_or_network_error': True},
        request=SimpleNamespace(get=lambda *args, **kwargs: pytest.fail('unbounded request API')),
    )
    monkeypatch.setattr('urllib.request.build_opener', lambda *args: SimpleNamespace(
        open=lambda *args, **kwargs: Response(b'x' * 1000)))
    with pytest.raises(FetchError, match='size limit'):
        browser_fetch_bytes(page, 'https://public.example/doc.pdf', {'public.example'},
                            max_bytes=10, validate=lambda *args: None)


def test_download_link_and_object_embed_inventory_reach_actual_parser(
    tmp_path, document_server,
):
    from playwright.sync_api import sync_playwright

    base, requests = document_server
    conn = init_db(tmp_path / 'audit.db')
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, ?)", (base + '/page',))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.set_content(f'<a type="application/pdf" href="{base}/signed?Signature=alpha">PDF</a>'
                         f'<a download="policy.pdf" href="{base}/download">Download</a>'
                         f'<object type="application/pdf" data="{base}/docs/report.pdf"></object>'
                         f'<embed type="application/pdf" src="{base}/signed?Signature=beta">')
        # set_content has about:blank URL; supply the real host while using actual DOM extraction.
        page_proxy = SimpleNamespace(url=base + '/page', evaluate=page.evaluate,
                                     context=page.context)
        pdf_checker.audit_page_pdf_documents(page_proxy, conn, 1, 1, tmp_path, {'127.0.0.1'})
        browser.close()
    rows = conn.execute('SELECT raw_details FROM document_audits').fetchall()
    assert len(rows) == 4
    summaries = [json.loads(row[0])['summary'] for row in rows]
    assert all(s['text_extraction_status'] == 'COMPLETED' for s in summaries)
    assert len({s['resource_key'] for s in summaries}) == 4
    assert any('Signature=alpha' in request for request in requests)
    assert any('Signature=beta' in request for request in requests)
    conn.close()


def test_cors_fallback_preserves_http_failure_without_unbounded_body(monkeypatch):
    def unavailable(*args, **kwargs):
        raise HTTPError('https://public.example/a.pdf', 404, 'Not Found', {}, io.BytesIO())

    monkeypatch.setattr('urllib.request.build_opener', lambda *args: SimpleNamespace(
        open=unavailable))
    with pytest.raises(FetchError, match='HTTP 404'):
        browser_fetch_bytes(SimpleNamespace(), 'https://public.example/a.pdf', {'public.example'},
                            max_bytes=100, validate=lambda *args: None)
