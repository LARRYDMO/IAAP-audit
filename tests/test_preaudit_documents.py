"""Document allowlists must fix real retrieval without weakening private-address guards."""

import io
from unittest.mock import MagicMock
from urllib.error import URLError

import pytest
from pypdf import PdfWriter

from a11y_audit.checks.pdf_checker import download_and_audit_pdf
from a11y_audit.crawler.document_policy import document_validator
from a11y_audit.crawler.safe_fetch import FetchError, FetchResult, fetch_bytes
from a11y_audit.safety import SafetyError


def _pdf():
    out = io.BytesIO()
    writer = PdfWriter()
    for _ in range(21):
        writer.add_blank_page(width=300, height=300)
    writer.write(out)
    return out.getvalue()


def test_seed_www_apex_and_explicit_subdomain_policy(monkeypatch):
    monkeypatch.setattr('a11y_audit.safety.resolve_and_check_host', lambda host: True)
    check = document_validator('https://www.public.example/page', {'www.public.example'},
                               ['*.documents.example'])
    for url in ['https://public.example/a.pdf', 'https://www.public.example/a.pdf',
                'https://cdn.documents.example/a.pdf']:
        check(url, set())
    for url in ['https://documents.example/a.pdf', 'https://evilpublic.example/a.pdf',
                'https://documents.example.attacker.test/a.pdf']:
        with pytest.raises(SafetyError, match='host mismatch'):
            check(url, set())


def test_explicit_host_does_not_allow_metadata_address():
    check = document_validator('https://public.example/page', {'public.example'},
                               ['169.254.169.254'])
    with pytest.raises(SafetyError, match='blocked'):
        check('http://169.254.169.254/latest/meta-data/', set())


def test_document_host_rejection_is_specific_and_never_retried(monkeypatch):
    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.browser_fetch_bytes',
                        lambda *args, **kwargs: pytest.fail('unsafe browser retry'))
    result = download_and_audit_pdf('https://not-authorized.example/a.pdf', {'public.example'},
                                    host_page_url='https://public.example/page', page=object())
    summary = result['summary']
    assert 'Document host mismatch: not-authorized.example' in summary['error']
    assert summary['resolved_url'] == 'https://not-authorized.example/a.pdf'
    assert summary['accessibility_status'] == 'NOT_TESTED'


def test_docsend_is_an_unretrievable_viewer_not_an_unsafe_pdf():
    result = download_and_audit_pdf('https://docsend.com/view/example', {'public.example'},
                                    host_page_url='https://public.example/page',
                                    allowed_document_hosts=['docsend.com'])
    assert result['summary']['retrieval_status'] == 'NOT_RETRIEVABLE'
    assert 'third-party viewer' in result['summary']['error']


def test_browser_retry_audits_pdf_and_records_transport(monkeypatch):
    from playwright.sync_api import sync_playwright

    pdf = _pdf()
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)

    def denied(*args, **kwargs):
        raise FetchError('HTTP 403', url='https://public.example/a.pdf')

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', denied)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.route('**/*', lambda route: route.fulfill(
            status=200, content_type='application/pdf' if route.request.url.endswith('.pdf')
            else 'text/html', body=pdf if route.request.url.endswith('.pdf')
            else '<main>Page</main>'))
        page.goto('https://public.example/page')
        result = download_and_audit_pdf('https://public.example/a.pdf', {'public.example'},
                                        host_page_url=page.url, page=page)
        browser.close()
    assert result['summary']['fetch_status'] == 'COMPLETED'
    assert result['summary']['parse_status'] == 'COMPLETED'
    assert result['summary']['accessibility_status'] == 'COMPLETED'
    assert result['summary']['transport_attempts'][1]['transport'] == 'browser_context'
    assert {'pdf-tagged', 'pdf-lang', 'pdf-bookmarks'} <= {
        finding['rule_id'] for finding in result['findings']
    }


def test_same_host_and_explicit_cdn_reach_parser(monkeypatch):
    def fetch(url, authorized, **kwargs):
        kwargs['validate'](url, authorized)
        return FetchResult(_pdf(), url, 'application/pdf', 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', fetch)
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)
    for url in ['https://public.example/a.pdf', 'https://cdn.example/a.pdf']:
        result = download_and_audit_pdf(url, {'public.example'},
                                        host_page_url='https://www.public.example/page',
                                        allowed_document_hosts=['cdn.example'])
        assert result['summary']['parse_status'] == 'COMPLETED'


def test_redirect_network_failure_retains_actual_failed_hop_url(monkeypatch):
    redirect = MagicMock()
    redirect.status = 302
    redirect.headers = {'Location': 'https://cdn.example/doc.pdf'}
    redirect.__enter__.return_value = redirect
    opener = MagicMock()
    opener.open.side_effect = [redirect, URLError('connection failed')]
    monkeypatch.setattr('urllib.request.build_opener', lambda *args: opener)
    with pytest.raises(FetchError) as error:
        fetch_bytes('https://public.example/source.pdf', {'public.example'},
                    max_bytes=100, validate=lambda *args: None)
    assert error.value.url == 'https://cdn.example/doc.pdf'


def test_browser_retry_after_redirect_uses_failed_allowed_cdn_hop(monkeypatch):
    redirect = MagicMock()
    redirect.status = 302
    redirect.headers = {'Location': 'https://cdn.example/doc.pdf'}
    redirect.__enter__.return_value = redirect
    opener = MagicMock()
    opener.open.side_effect = [redirect, URLError('connection failed')]
    monkeypatch.setattr('urllib.request.build_opener', lambda *args: opener)
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)
    retried = []

    def browser_retry(page, url, authorized, **kwargs):
        kwargs['validate'](url, authorized)
        retried.append(url)
        return FetchResult(_pdf(), url, 'application/pdf', 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.browser_fetch_bytes', browser_retry)
    result = download_and_audit_pdf(
        'https://public.example/source.pdf', {'public.example'},
        host_page_url='https://public.example/page', page=object(),
        allowed_document_hosts=['cdn.example'],
    )
    assert retried == ['https://cdn.example/doc.pdf']
    assert result['summary']['parse_status'] == 'COMPLETED'
    assert result['summary']['final_url'] == 'https://cdn.example/doc.pdf'


def test_document_failure_summary_exposes_specific_failed_redirect_url(monkeypatch):
    def failed(*args, **kwargs):
        raise FetchError('unsafe/unauthorized address: Document host mismatch',
                         url='https://untrusted.example/rejected.pdf')

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', failed)
    result = download_and_audit_pdf(
        'https://public.example/source.pdf', {'public.example'},
        host_page_url='https://public.example/page', page=object(),
    )
    assert result['summary']['requested_url'] == 'https://public.example/source.pdf'
    assert result['summary']['resolved_url'] == 'https://untrusted.example/rejected.pdf'
    assert result['summary']['failure_url'] == 'https://untrusted.example/rejected.pdf'
    assert result['summary']['fetch_status'] == 'FAILED'


@pytest.mark.parametrize('initial_type', ['text/html', 'application/pdf'])
def test_http_200_challenge_retries_once_in_real_browser_context(monkeypatch, initial_type):
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)

    def challenge(url, authorized, **kwargs):
        kwargs['validate'](url, authorized)
        return FetchResult(b'<html>Verify your browser</html>', url, initial_type, 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', challenge)
    requests = []
    pdf = _pdf()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        context = browser.new_context(service_workers='block')
        context.add_cookies([{'name': 'document_session', 'value': 'browser-session',
                             'domain': 'public.example', 'path': '/', 'secure': True}])
        page = context.new_page()

        def serve(route):
            if route.request.url.endswith('.pdf'):
                requests.append(route.request)
                route.fulfill(status=200, content_type='application/pdf', body=pdf)
            else:
                route.fulfill(status=200, content_type='text/html', body='<main>Page</main>')

        page.route('**/*', serve)
        page.goto('https://public.example/page')
        result = download_and_audit_pdf('https://public.example/a.pdf', {'public.example'},
                                        host_page_url=page.url, page=page)
        assert len(requests) == 1
        assert 'document_session=browser-session' in requests[0].all_headers().get('cookie', '')
        context.close()
        browser.close()
    assert result['summary']['parse_status'] == 'COMPLETED'
    attempts = result['summary']['transport_attempts']
    assert [attempt['status'] for attempt in attempts] == ['FAILED', 'COMPLETED']
    assert attempts[0]['reason'] == ('response Content-Type is not a PDF document'
                                    if initial_type == 'text/html'
                                    else 'response does not have a PDF header')


def test_browser_challenge_response_is_revalidated_and_not_retried_again(monkeypatch):
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)
    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', lambda *args, **kwargs:
                        FetchResult(b'<html>Challenge</html>', 'https://public.example/a.pdf',
                                    'text/html', 200, 0))
    calls = []

    def browser_retry(page, url, authorized, **kwargs):
        calls.append(url)
        return FetchResult(b'Not a PDF', url, 'application/pdf', 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.browser_fetch_bytes', browser_retry)
    result = download_and_audit_pdf('https://public.example/a.pdf', {'public.example'},
                                    host_page_url='https://public.example/page', page=object())
    summary = result['summary']
    assert calls == ['https://public.example/a.pdf']
    assert summary['fetch_status'] == 'FAILED' and summary['parse_status'] == 'NOT_TESTED'
    assert [item['status'] for item in summary['transport_attempts']] == ['FAILED', 'FAILED']
    assert 'response does not have a PDF header' in summary['transport_attempts'][1]['reason']
    assert summary['failure_url'] == 'https://public.example/a.pdf'


def test_content_retry_shares_deadline_and_never_retries_size_rejections(monkeypatch):
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.validate_url', lambda *args: None)
    clock = [0.0]
    monkeypatch.setattr('a11y_audit.checks.pdf_checker.monotonic', lambda: clock[0])
    timeouts = []

    def challenge(url, authorized, **kwargs):
        clock[0] = 14.5
        return FetchResult(b'<html>Challenge</html>', url, 'text/html', 200, 0)

    def browser_retry(page, url, authorized, **kwargs):
        timeouts.append(kwargs['timeout_seconds'])
        return FetchResult(_pdf(), url, 'application/pdf', 200, 0)

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', challenge)
    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.browser_fetch_bytes', browser_retry)
    result = download_and_audit_pdf('https://public.example/a.pdf', {'public.example'},
                                    host_page_url='https://public.example/page', page=object(),
                                    timeout_seconds=15)
    assert result['summary']['parse_status'] == 'COMPLETED'
    assert timeouts == [.5]

    def too_large(*args, **kwargs):
        raise FetchError('document exceeds size limit', url='https://public.example/a.pdf')

    monkeypatch.setattr('a11y_audit.crawler.safe_fetch.fetch_bytes', too_large)
    result = download_and_audit_pdf('https://public.example/a.pdf', {'public.example'},
                                    host_page_url='https://public.example/page', page=object())
    assert result['summary']['fetch_status'] == 'FAILED'
    assert timeouts == [.5]
    assert len(result['summary']['transport_attempts']) == 1
