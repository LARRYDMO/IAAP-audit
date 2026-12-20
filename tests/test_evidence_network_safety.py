"""Bounded resource transports used by render-quality PDF and image capture paths."""

import base64
import io
from email.message import Message
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from a11y_audit.crawler.render_quality import try_fetch_pdf_bytes
from a11y_audit.crawler.safe_fetch import FetchError
from a11y_audit.evidence.image import _fetch_image_bytes, capture_element_pixels
from tests.helpers import png_crop_b64


class _Response(io.BytesIO):
    def __init__(self, body, content_type):
        super().__init__(body)
        self.status = 200
        self.headers = {"Content-Type": content_type}


def _transport(monkeypatch, responses):
    requests = []

    def open_request(request, timeout):
        requests.append((request.full_url, timeout))
        result = responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: SimpleNamespace(
        open=open_request,
    ))
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host",
                        lambda host: host == "public.example")
    return requests


def _page():
    return SimpleNamespace(url="https://public.example/viewer", context=SimpleNamespace(
        cookies=lambda urls: [],
    ), request=SimpleNamespace(get=lambda *args, **kwargs: pytest.fail("unsafe browser fetch")))


def _private_redirect():
    headers = Message()
    headers["Location"] = "http://127.0.0.1/private?token=do-not-log"
    return HTTPError("https://public.example/file", 302, "Found", headers, io.BytesIO())


@pytest.mark.parametrize("kind", ["pdf", "image"])
def test_legacy_pdf_and_image_paths_authorize_redirect_before_private_request(
    monkeypatch, tmp_path, kind,
):
    requests = _transport(monkeypatch, [_private_redirect()])
    if kind == "pdf":
        assert try_fetch_pdf_bytes(_page(), "/file", tmp_path, page_id=1) is None
        assert not list(tmp_path.rglob("*.pdf"))
    else:
        with pytest.raises(FetchError, match="unsafe"):
            _fetch_image_bytes(_page(), "https://public.example/file")
    assert len(requests) == 1


def test_legacy_pdf_transport_keeps_signatures_internally_and_uses_numeric_artifact_name(
    monkeypatch, tmp_path,
):
    requests = _transport(monkeypatch, [_Response(b"%PDF-1.4\nbody", "application/pdf")])
    path = try_fetch_pdf_bytes(_page(), "/../../doc?signature=transport-only", tmp_path, page_id=7)
    assert path == tmp_path / "embedded_documents" / "page_7_embedded.pdf"
    assert path.read_bytes() == b"%PDF-1.4\nbody"
    assert requests[0][0].endswith("?signature=transport-only")
    assert 0 < requests[0][1] <= 10


@pytest.mark.parametrize("body,mime", [
    (b"<html>login</html>", "text/html"), (b"not a PDF", "application/pdf"),
    (b"%PDF-1.4\nbody", "text/html"),
])
def test_legacy_pdf_rejects_unexpected_content(monkeypatch, tmp_path, body, mime):
    _transport(monkeypatch, [_Response(body, mime)])
    assert try_fetch_pdf_bytes(_page(), "/doc", tmp_path) is None
    assert not list(tmp_path.rglob("*.pdf"))


def test_legacy_pdf_enforces_streaming_size_limit(monkeypatch, tmp_path):
    _transport(monkeypatch, [_Response(b"%PDF-1.4\nlarge", "application/pdf")])
    assert try_fetch_pdf_bytes(_page(), "/doc", tmp_path, max_bytes=5) is None
    assert not list(tmp_path.rglob("*.pdf"))


def test_image_transport_checks_mime_and_limits_time(monkeypatch):
    requests = _transport(monkeypatch, [_Response(b"<html>login</html>", "text/html")])
    with pytest.raises(FetchError, match="not an image"):
        _fetch_image_bytes(_page(), "https://public.example/image?token=transport-only")
    assert len(requests) == 1 and 0 < requests[0][1] <= 5


@pytest.mark.parametrize("source_kind", ["data", "blob"])
def test_local_data_and_blob_pixel_capture_does_not_use_resource_transport(
    monkeypatch, source_kind,
):
    encoded = png_crop_b64()
    data_url = "data:image/png;base64," + encoded
    from playwright.sync_api import sync_playwright

    monkeypatch.setattr("a11y_audit.evidence.image._fetch_image_bytes",
                        lambda *args: pytest.fail("local pixels triggered network fetch"))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            context = browser.new_context(service_workers="block")
            external_requests = []

            def block_external(route):
                external_requests.append(route.request.url)
                route.abort()

            context.route("**/*", block_external)
            page = context.new_page()
            page.set_content('<!doctype html><img id="image" alt="Local pixels">')
            if source_kind == "data":
                page.locator("#image").evaluate("(el,src) => el.src=src", data_url)
            else:
                page.locator("#image").evaluate("""(el,encoded) => {
                  const bytes=Uint8Array.from(atob(encoded),char=>char.charCodeAt(0));
                  el.src=URL.createObjectURL(new Blob([bytes],{type:'image/png'}));
                }""", encoded)
            page.locator("#image").evaluate("el => el.decode()")
            original = page.locator("#image").evaluate("el => el.outerHTML")
            result = capture_element_pixels(page, "#image")
            assert result.pixels_captured and result.crop_b64
            expected = "data_url" if source_kind == "data" else "canvas/SVG screenshot"
            assert result.capture_method == expected
            assert base64.b64decode(result.crop_b64)
            assert external_requests == []
            assert page.locator("#image").evaluate("el => el.outerHTML") == original
        finally:
            browser.close()


def test_pending_image_decode_is_bounded_and_preserves_missing_evidence() -> None:
    """A stalled image must not substitute a placeholder screenshot for real pixels."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page()
            page.route("**/*", lambda route: route.abort())
            page.set_content('<img id="pending" width="90" height="40" alt="Pending">')
            page.locator("#pending").evaluate("""img => {
              Object.defineProperty(img, 'complete', {value: false});
              img.decode = () => new Promise(resolve => setTimeout(resolve, 8000));
            }""")
            result = capture_element_pixels(page, "#pending")
            assert not result.pixels_captured and not result.crop_b64
            assert "decode timed out" in result.failure_reason
            assert "element screenshot" not in result.methods_tried
        finally:
            browser.close()
