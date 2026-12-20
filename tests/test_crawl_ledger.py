"""Each discovered URL retains an honest disposition and referring-page evidence."""

import json
from contextlib import nullcontext
from threading import Barrier, get_ident
from types import SimpleNamespace

import pytest

from a11y_audit.config import AppConfig
from a11y_audit.crawler.clustering import cluster_discovered_urls
from a11y_audit.crawler.discovery import discover
from a11y_audit.crawler.ledger import load_crawl_ledger, persist_crawl_ledger, transition_crawl_url
from a11y_audit.db.models import init_db
from a11y_audit.safety import SafetyError


class Page:
    def __init__(self, url, links=(), status=200):
        self.url = url
        self.links = links
        self.last_response_status = status

    def locator(self, selector):
        links = [] if selector == "iframe[src]" else self.links
        return SimpleNamespace(evaluate_all=lambda script: links, count=lambda: 0)

    def close(self):
        pass


def _fixture(monkeypatch, *, max_pages=10, max_depth=3):
    root = "https://example.test/"
    links = [root + "alias1", root + "alias2", root + "ok", root + "failure",
             root + "doc.pdf?token=private", "https://outside.test/", root + "blocked"]

    def validate(url, authorized):
        if url.endswith("blocked"):
            raise SafetyError("blocked by fixture policy")

    def load(context, url, *args, **kwargs):
        if "alias" in url:
            return Page(root + "ok")
        if url.endswith("failure"):
            return Page(url, status=500)
        return Page(url, links if url == root else [])

    monkeypatch.setattr("a11y_audit.crawler.discovery.validate_url", validate)
    monkeypatch.setattr(
        "a11y_audit.crawler.discovery.chromium_context", lambda cfg: nullcontext(None)
    )
    monkeypatch.setattr("a11y_audit.crawler.discovery.load_page", load)
    monkeypatch.setattr("a11y_audit.crawler.discovery._sitemap_urls", lambda *args: [])
    timings = SimpleNamespace(operation_durations=[])
    config = AppConfig(max_pages_per_site=max_pages, max_depth=max_depth, page_delay_seconds=0)
    found = discover([root], config, {"example.test"}, timings=timings)
    return root, found, timings


def test_http_failure_redirect_duplicate_and_skip_reasons_are_accounted(monkeypatch):
    root, found, timings = _fixture(monkeypatch)
    items = {item["url"]: item for item in timings.crawl_ledger}
    assert found == [root, root + "ok"]
    assert items[root + "failure"]["state"] == "FAILED"
    assert items[root + "failure"]["http_status"] == 500
    assert items[root + "alias1"]["state"] == "REDIRECTED"
    assert items[root + "alias2"]["state"] == "DUPLICATE"
    assert items[root + "ok"]["state"] == "DISCOVERED"
    assert items[root + "ok"]["loaded"] is True
    assert items[root + "doc.pdf?token=private"]["state"] == "SKIPPED"
    assert items["https://outside.test/"]["category"] == "OUT_OF_SCOPE"
    assert items[root + "blocked"]["state"] == "BLOCKED"
    assert all(item["reason"] for item in items.values())
    assert all(item["state"] != "INSPECTED" for item in items.values())


def test_default_scan_selects_every_page_in_a_deep_cycle(monkeypatch: pytest.MonkeyPatch) -> None:
    """A shared template and a link back to the start must preserve every distinct page."""
    urls = [f"https://example.test/items/{i:02d}" for i in range(60)]
    next_url = dict(zip(urls, urls[1:] + urls[:1], strict=True))
    visited: list[str] = []

    def load(_context: object, url: str, *_args: object, **_kwargs: object) -> Page:
        visited.append(url)
        return Page(url, [next_url[url]])

    monkeypatch.setattr("a11y_audit.crawler.discovery.validate_url", lambda url, allowed: None)
    monkeypatch.setattr("a11y_audit.crawler.discovery.chromium_context", lambda cfg: nullcontext())
    monkeypatch.setattr("a11y_audit.crawler.discovery.load_page", load)
    monkeypatch.setattr("a11y_audit.crawler.discovery._sitemap_urls", lambda *args: [])

    found = discover([urls[0]], AppConfig(page_delay_seconds=0), {"example.test"})
    assert visited == urls
    assert found == urls
    selected, clusters = cluster_discovered_urls(found, skeletons=dict.fromkeys(found, "main(a)"))
    assert len(clusters) == 1
    assert selected == urls


def test_limit_and_depth_skip_every_unvisited_discovered_url(monkeypatch):
    root, found, timings = _fixture(monkeypatch, max_pages=1)
    assert found == [root]
    same_domain = [item for item in timings.crawl_ledger if item["url"].startswith(root)
                   and item["url"] != root]
    assert all(item["state"] in {"SKIPPED", "BLOCKED"} for item in same_domain)
    assert any(item["category"] == "SKIPPED_LIMIT" for item in same_domain)
    _, _, depth_timings = _fixture(monkeypatch, max_depth=0)
    assert any(item["category"] == "SKIPPED_DEPTH" for item in depth_timings.crawl_ledger)


def test_persisted_ledger_keeps_query_identity_without_persisting_secrets(tmp_path):
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, '[]')")
    first = "https://example.test/items?page=1&token=private"
    second = "https://example.test/items?page=2&token=private"
    persist_crawl_ledger(conn, 1, [
        {"url": first, "state": "DISCOVERED", "reason": "Checks pending", "loaded": True},
        {"url": second, "state": "DISCOVERED", "reason": "Checks pending", "loaded": True},
    ])
    initial = load_crawl_ledger(conn, 1)
    assert initial["total"] == 2 and initial["inspected"] == 0
    transition_crawl_url(conn, 1, first, "INSPECTED", "Deterministic checks completed")
    transition_crawl_url(conn, 1, second, "SKIPPED", "Scan budget exhausted")
    final = load_crawl_ledger(conn, 1)
    assert final["counts"] == {"INSPECTED": 1, "SKIPPED": 1}
    assert final["inspected"] == final["not_inspected"] == 1
    assert "private" not in json.dumps(final)
    assert "?page" not in json.dumps(final)


def test_parallel_discovery_matches_serial_ledger_and_respects_the_site_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Keep ledger order and page choices stable despite overlapping discovery loads."""
    root = "https://example.test/"
    links = [root + name for name in ("a", "b", "c", "d", "e")]
    monkeypatch.setattr("a11y_audit.crawler.discovery.validate_url", lambda *_: None)
    monkeypatch.setattr(
        "a11y_audit.crawler.discovery.chromium_context", lambda _: nullcontext(get_ident()),
    )

    def run(workers: int) -> tuple[list[str], list[dict]]:
        joined = Barrier(workers, timeout=10)
        visits: list[str] = []
        maps: list[str] = []

        def load(owner: int, url: str, *_args: object, **_kwargs: object) -> Page:
            assert owner == get_ident()
            visits.append(url)
            if url == root:
                return Page(url, links)
            joined.wait()
            if url == links[0]:
                return Page(root + "redirected", [links[-1]])
            if url == links[1]:
                return Page(url, status=503)
            return Page(url, [links[-1]])

        def sitemap(page: Page, *_: object) -> list[str]:
            maps.append(page.url)
            return [links[0]]

        monkeypatch.setattr("a11y_audit.crawler.discovery.load_page", load)
        monkeypatch.setattr("a11y_audit.crawler.discovery._sitemap_urls", sitemap)
        timings = SimpleNamespace(operation_durations=[])
        cfg = AppConfig(max_pages_per_site=4, max_concurrent_pages=workers, page_delay_seconds=0)
        found = discover([root], cfg, {"example.test"}, timings=timings)
        assert maps == [root]
        assert sorted(visits) == [root, *links[:3]]
        assert found == [root, links[2], root + "redirected"]
        return found, timings.crawl_ledger

    assert run(1) == run(3)


def test_no_new_navigation_if_budget_expires_during_rate_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Queued jobs must recheck the budget once their browser can navigate."""
    root = "https://example.test/"
    now = [1.0]
    urls: list[str] = []

    def load(context: object, url: str, *_args: object, **_kwargs: object) -> Page:
        urls.append(url)
        return Page(url, [root + "next"])

    monkeypatch.setattr("a11y_audit.crawler.discovery.perf_counter", lambda: now[0])
    monkeypatch.setattr("a11y_audit.crawler.worker_pool.monotonic", lambda: now[0])
    monkeypatch.setattr(
        "a11y_audit.crawler.worker_pool.sleep", lambda dt: now.__setitem__(0, now[0] + dt),
    )
    monkeypatch.setattr("a11y_audit.crawler.discovery.validate_url", lambda *_: None)
    monkeypatch.setattr("a11y_audit.crawler.discovery.chromium_context", lambda _: nullcontext())
    monkeypatch.setattr("a11y_audit.crawler.discovery.load_page", load)
    monkeypatch.setattr("a11y_audit.crawler.discovery._sitemap_urls", lambda *_: [])
    timings = SimpleNamespace(operation_durations=[])
    cfg = AppConfig(total_budget_seconds=0.5, page_delay_seconds=1)
    assert discover([root], cfg, {"example.test"}, timings=timings) == [root]
    assert urls == [root]
    assert timings.crawl_ledger[1]["category"] == "SKIPPED_BUDGET"
    assert any(e["operation"] == "rate_limit_delay" for e in timings.operation_durations)
