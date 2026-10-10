"""Integration tests for local-site discovery."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from a11y_audit.config import AppConfig
from a11y_audit.crawler.discovery import discover


class FixtureHandler(BaseHTTPRequestHandler):
    """Serve a small linked fixture site."""

    pages = {
        "/": '<a href="/one">one</a><a href="/two#section">two</a>',
        "/one": '<a href="/">home</a>',
        "/two": '<a href="/three">three</a>',
        "/three": "<p>done</p>",
        "/sitemap.xml": (
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>http://localhost:{port}/three</loc></url></urlset>"
        ),
    }
    port = 0

    def do_GET(self) -> None:  # noqa: N802
        body = self.pages.get(self.path, "<p>missing</p>").format(port=self.port)
        status = 200 if self.path in self.pages else 404
        self.send_response(status)
        content_type = "application/xml" if self.path.endswith(".xml") else "text/html"
        self.send_header("Content-Type", content_type)
        self.end_headers()
        self.wfile.write(body.encode())

    def log_message(self, format: str, *args: object) -> None:
        """Keep fixture-server output out of test logs."""


@pytest.fixture()
def fixture_server(monkeypatch):
    """Start a local fixture server and permit only its test hostname."""
    server = ThreadingHTTPServer(("localhost", 0), FixtureHandler)
    FixtureHandler.port = server.server_port
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        "a11y_audit.safety.resolve_and_check_host",
        lambda hostname: hostname == "localhost",
    )
    yield f"http://localhost:{server.server_port}/"
    server.shutdown()
    thread.join()


def test_discover_finds_linked_and_sitemap_pages(fixture_server):
    """Discovery follows links and includes sitemap entries."""
    config = AppConfig(max_pages_per_site=10, max_depth=3, page_delay_seconds=0)
    urls = discover([fixture_server], config, {"localhost"})
    assert {url.rsplit("/", 1)[-1] for url in urls} >= {"", "one", "two", "three"}
