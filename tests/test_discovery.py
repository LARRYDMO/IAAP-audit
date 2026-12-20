"""Integration tests for local-site discovery."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest

from a11y_audit.config import AppConfig
from a11y_audit.crawler.discovery import _sitemap_urls, discover, normalize_url
from a11y_audit.safety import authorize_scan_target


class FixtureHandler(BaseHTTPRequestHandler):
    """Serve a small linked fixture site."""

    pages = {
        "/": (
            '<a href="/one">one</a><a href="/two#section">two</a>'
            '<a href="/items?page=2">items</a><a href="/items?page=2">items again</a>'
        ),
        "/one": '<a href="/">home</a>',
        "/two": '<a href="/three">three</a>',
        "/three": "<p>done</p>",
        "/items": "<p>Query-paginated items</p>",
        "/sitemap.xml": (
            '<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            "<url><loc>http://localhost:{port}/three</loc></url></urlset>"
        ),
    }
    port = 0

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/one?from=redirect")
            self.end_headers()
            return
        body = self.pages.get(path, "<p>missing</p>").format(port=self.port)
        status = 200 if path in self.pages else 404
        self.send_response(status)
        content_type = "application/xml" if path.endswith(".xml") else "text/html"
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


def test_same_domain_handles_www_and_subdomains():
    """_same_domain matches across www/non-www and subdomains."""
    from a11y_audit.crawler.discovery import _same_domain

    assert _same_domain("https://example.com/page", "www.example.com")
    assert _same_domain("https://www.example.com/page", "example.com")
    assert _same_domain("https://blog.example.com/page", "example.com")
    assert not _same_domain("https://other.com/page", "example.com")


def test_normalization_preserves_ipv6_and_cross_scheme_ports() -> None:
    """Only the scheme's default port may be discarded."""
    assert normalize_url("https://[2001:db8::1]:443/#link") == "https://[2001:db8::1]/"
    assert normalize_url("https://[2001:db8::1]:80/x") == "https://[2001:db8::1]:80/x"
    assert normalize_url("http://example.test:443/") == "http://example.test:443/"


@pytest.mark.parametrize("public_asset", [False, True])
def test_one_off_scan_checks_direct_and_redirected_requests_before_sending(
    fixture_server: str, monkeypatch: pytest.MonkeyPatch, public_asset: bool,
) -> None:
    """Two aliases of one local test server model approved and third-party hosts."""
    other = fixture_server.replace("localhost", "127.0.0.1")
    allowed = {"localhost", "127.0.0.1"} if public_asset else {"localhost"}
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", allowed.__contains__)
    requests: list[str] = []
    original = FixtureHandler.do_GET

    def serve(handler: FixtureHandler) -> None:
        requests.append(handler.path)
        if handler.path in {"/change-site", "/change-asset"}:
            handler.send_response(302)
            handler.send_header("Location", other + handler.path.removeprefix("/change-"))
            handler.end_headers()
        else:
            original(handler)

    monkeypatch.setattr(FixtureHandler, "do_GET", serve)
    monkeypatch.setitem(
        FixtureHandler.pages, "/guard",
        f'<img src="{other}direct"><img src="/change-asset"><a href="/change-site">Next</a>',
    )
    seed = fixture_server + "guard"
    found = discover(
        [seed], AppConfig(page_delay_seconds=0, page_timeout_ms=5000),
        authorize_scan_target(seed),
    )
    assert seed in found
    assert "/change-site" in requests and "/change-asset" in requests
    assert "/site" not in requests
    assert ("/direct" in requests) is public_asset
    assert ("/asset" in requests) is public_asset


def test_discovery_does_not_activate_arbitrary_keyword_buttons(fixture_server, monkeypatch):
    monkeypatch.setitem(
        FixtureHandler.pages,
        "/actions",
        (
            '<nav><button type="button" onclick="location.href=\'/danger\'">'
            "Investor Policy</button>"
            '<button type="button" aria-controls="panel" aria-expanded="false" '
            "onclick=\"document.getElementById('panel').innerHTML='<a href=/revealed>Read</a>'\">"
            'Show documents</button><div id="panel"></div></nav>'
        ),
    )
    url = fixture_server.rstrip("/") + "/actions"
    urls = discover([url], AppConfig(max_pages_per_site=1, page_delay_seconds=0), {"localhost"})
    assert urls == [url]
    # The safe disclosure should expose a candidate while navigation buttons are ignored.
    timings = SimpleNamespace(operation_durations=[])
    discover(
        [url], AppConfig(max_pages_per_site=1, page_delay_seconds=0), {"localhost"}, timings=timings
    )
    recorded = {r["url"] for r in timings.crawl_ledger}
    assert fixture_server.rstrip("/") + "/revealed" in recorded
    assert fixture_server.rstrip("/") + "/danger" not in recorded


def test_discovery_keeps_redirect_query_and_deduplicates_repeated_links(fixture_server):
    """Redirect targets and query variants remain in the crawl inventory once each."""
    config = AppConfig(max_pages_per_site=5, max_depth=0, page_delay_seconds=0)
    urls = discover([fixture_server.rstrip("/") + "/redirect"], config, {"localhost"})
    assert urls == [fixture_server.rstrip("/") + "/one?from=redirect"]

    config.max_depth = 1
    urls = discover([fixture_server], config, {"localhost"})
    assert urls.count(fixture_server.rstrip("/") + "/items?page=2") == 1


def test_disclosure_delayed_post_is_blocked_until_discovery_page_closes(
    fixture_server, monkeypatch
):
    posts = []

    def post(handler):
        posts.append(handler.path)
        handler.send_response(204)
        handler.end_headers()

    monkeypatch.setattr(FixtureHandler, "do_POST", post, raising=False)
    monkeypatch.setitem(
        FixtureHandler.pages,
        "/delayed-action",
        (
            '<button type="button" aria-controls="panel" '
            "onclick=\"setTimeout(() => fetch('/write', {{method:'POST'}}), 100)\">Show</button>"
            '<div id="panel">Details</div>'
        ),
    )
    discover(
        [fixture_server.rstrip("/") + "/delayed-action"],
        AppConfig(max_pages_per_site=1, page_delay_seconds=0),
        {"localhost"},
    )
    assert posts == []


def test_sitemap_network_failure_does_not_abort_discovery(caplog, monkeypatch):
    """A transient sitemap failure falls back to normal page-link discovery."""

    def fail(*args, **kwargs) -> None:
        raise RuntimeError("APIRequestContext.get: socket hang up")

    monkeypatch.setattr("a11y_audit.crawler.discovery.fetch_bytes", fail)
    page = SimpleNamespace(request=SimpleNamespace(get=fail))
    with caplog.at_level("WARNING"):
        assert _sitemap_urls(page, "https://www.neo.group/") == []
    assert "continuing with page-link discovery" in caplog.text


def test_disclosure_replacement_does_not_wait_on_missing_controls() -> None:
    """When one click replaces an entire menu, avoid waiting on detached siblings."""
    from a11y_audit.crawler.discovery import _disclosure_links

    controls = [0, 1, 2, 3, 4, 5]
    requested: list[int] = []
    guards: list[str] = []

    def nth(index: int) -> SimpleNamespace:
        requested.append(index)
        return SimpleNamespace(
            evaluate=lambda _, timeout: timeout == 1000,
            click=lambda timeout: controls.clear(),
        )

    tabs = SimpleNamespace(count=lambda: len(controls), nth=nth)
    anchors = SimpleNamespace(evaluate_all=lambda _: ["https://example.test/revealed"])
    page = SimpleNamespace(
        url="https://example.test/",
        locator=lambda selector: anchors if selector == "a[href]" else tabs,
        wait_for_timeout=lambda _: None,
        route=lambda pattern, _: guards.append(pattern),
    )
    links: set[str] = set()
    assert _disclosure_links(page, links) == ""
    assert links == {"https://example.test/revealed"}
    assert requested == [0]
    assert guards == ["**/*"]
