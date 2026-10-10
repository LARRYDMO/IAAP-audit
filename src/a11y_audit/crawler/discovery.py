"""Bounded same-domain URL discovery."""

from collections import deque
from collections.abc import Iterable
from time import sleep
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

from ..config import AppConfig
from ..safety import validate_url
from .browser import chromium_context, load_page


def normalize_url(url: str) -> str:
    """Normalize a crawl URL by removing fragments and default ports."""
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port
    if port in {80, 443} and parsed.scheme.lower() in {"http", "https"}:
        port = None
    netloc = hostname if port is None else f"{hostname}:{port}"
    path = parsed.path or "/"
    return urlunparse((parsed.scheme.lower(), netloc, path, "", parsed.query, ""))


def _same_domain(url: str, seed_host: str) -> bool:
    hostname = (urlparse(url).hostname or "").lower().rstrip(".")
    seed = seed_host.lower().rstrip(".")
    return hostname == seed or hostname.endswith(f".{seed}")


def _sitemap_urls(page: object, base_url: str) -> list[str]:
    """Read sitemap URLs from the site's conventional sitemap endpoint."""
    request = getattr(page, "request", None)
    if request is None:
        return []
    response = request.get(urljoin(base_url, "/sitemap.xml"))
    if not response or not response.ok:
        return []
    try:
        root = ElementTree.fromstring(response.text())
    except ElementTree.ParseError:
        return []
    return [
        normalize_url(location.text.strip())
        for location in root.iter()
        if location.tag.rsplit("}", 1)[-1] == "loc" and location.text
    ]


def discover(
    seed_urls: Iterable[str],
    config: AppConfig,
    authorized: set[str],
) -> list[str]:
    """Crawl authorized sites and return normalized, de-duplicated page URLs."""
    seeds = [normalize_url(url) for url in seed_urls]
    if not seeds:
        return []
    for url in seeds:
        validate_url(url, authorized)

    found: list[str] = []
    queued: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    for url in seeds:
        if url not in queued:
            queued.add(url)
            queue.append((url, 0))

    with chromium_context(config) as context:
        while queue and len(found) < config.max_pages_per_site:
            url, depth = queue.popleft()
            if url in found:
                continue
            page = load_page(context, url, config, authorized)
            final_url = normalize_url(page.url)
            validate_url(final_url, authorized)
            found.append(final_url)

            if len(found) >= config.max_pages_per_site or depth >= config.max_depth:
                page.close()
                continue

            seed_host = urlparse(final_url).hostname or ""
            candidates = _sitemap_urls(page, final_url)
            candidates.extend(
                urljoin(final_url, href)
                for href in page.locator("a[href]").evaluate_all(
                    "(links) => links.map((link) => link.href)"
                )
            )
            page.close()

            for candidate in candidates:
                normalized = normalize_url(urldefrag(candidate)[0])
                if (
                    normalized not in queued
                    and _same_domain(normalized, seed_host)
                    and is_http_url(normalized)
                ):
                    validate_url(normalized, authorized)
                    queued.add(normalized)
                    queue.append((normalized, depth + 1))
            sleep(max(0.0, config.page_delay_seconds))
    return found


def is_http_url(url: str) -> bool:
    """Return whether a URL uses HTTP or HTTPS."""
    return urlparse(url).scheme.lower() in {"http", "https"}
