"""Bounded same-domain URL discovery."""

import logging
from collections import deque
from collections.abc import Iterable
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

from ..config import AppConfig
from ..safety import SafetyError, validate_url
from .browser import chromium_context, load_page

_NON_HTML_EXTENSIONS = {
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".mp4",
    ".mp3",
    ".wav",
    ".avi",
    ".mov",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".pptx",
    ".ppt",
    ".xml",
}

LOGGER = logging.getLogger(__name__)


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


def _domain_base(host: str) -> str:
    host = host.lower().rstrip(".")
    if host.startswith("www."):
        return host[4:]
    return host


def _same_domain(url: str, seed_host: str) -> bool:
    hostname = (urlparse(url).hostname or "").lower().rstrip(".")
    seed = seed_host.lower().rstrip(".")
    if hostname == seed:
        return True
    base_seed = _domain_base(seed)
    base_host = _domain_base(hostname)
    return base_host == base_seed or hostname.endswith(f".{base_seed}")


def _sitemap_urls(page: object, base_url: str) -> list[str]:
    """Read sitemap URLs from the site's conventional sitemap endpoint."""
    request = getattr(page, "request", None)
    if request is None:
        return []
    sitemap_url = urljoin(base_url, "/sitemap.xml")
    try:
        response = request.get(sitemap_url)
    except Exception as exc:
        LOGGER.warning(
            "Sitemap fetch failed for %s; continuing with page-link discovery: %s",
            sitemap_url,
            exc,
        )
        return []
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
    *,
    timings: object | None = None,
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
    discovered_all: set[str] = set(seeds)
    blocked_map: dict[str, str] = {}

    for url in seeds:
        if url not in queued:
            queued.add(url)
            queue.append((url, 0))

    startup_started = perf_counter()
    with chromium_context(config) as context:
        _record_operation(timings, "crawler", "browser_context_startup", "", startup_started)
        while queue and len(found) < config.max_pages_per_site:
            url, depth = queue.popleft()
            if url in found:
                continue
            try:
                page = load_page(
                    context,
                    url,
                    config,
                    authorized,
                    timings=timings,
                    profile_stage="crawler_navigation",
                )
            except Exception as exc:
                err_str = str(exc)
                if "401" in err_str or "403" in err_str:
                    blocked_map[url] = "Authentication required (401/403)"
                elif "404" in err_str:
                    blocked_map[url] = "Page not found (404)"
                elif "500" in err_str or "502" in err_str or "503" in err_str:
                    blocked_map[url] = "Server error (5xx)"
                else:
                    blocked_map[url] = f"Error: {exc}"
                continue
            final_url = normalize_url(page.url)
            resp_status = getattr(page, "last_response_status", 200)
            try:
                validate_url(final_url, authorized)
            except SafetyError as exc:
                blocked_map[final_url] = f"Safety error: {exc}"
                page.close()
                continue

            if final_url not in found:
                found.append(final_url)
                discovered_all.add(final_url)

            if isinstance(resp_status, int) and resp_status >= 400:
                if resp_status in (401, 403):
                    blocked_map[final_url] = f"Authentication required ({resp_status})"
                elif resp_status == 404:
                    blocked_map[final_url] = "Page not found (404)"
                elif resp_status >= 500:
                    blocked_map[final_url] = f"Server error ({resp_status})"
                else:
                    blocked_map[final_url] = f"HTTP error {resp_status}"
                page.close()
                continue

            if len(found) >= config.max_pages_per_site or depth >= config.max_depth:
                page.close()
                continue

            seed_host = urlparse(final_url).hostname or ""
            sitemap_started = perf_counter()
            candidates = _sitemap_urls(page, final_url)
            _record_operation(timings, "crawler", "sitemap_fetch_parse", final_url, sitemap_started)
            try:
                links_started = perf_counter()
                link_selector = (
                    "a[href], nav a[href], footer a[href], "
                    "[role='navigation'] a[href], [role='contentinfo'] a[href]"
                )
                page_links = set(
                    page.locator(link_selector).evaluate_all(
                        "(links) => links.map((link) => link.href)"
                    )
                )
                try:
                    iframe_links = set(
                        page.locator("iframe[src]").evaluate_all(
                            "(frames) => frames.map((f) => f.src || f.getAttribute('src'))"
                        )
                    )
                    page_links.update(f for f in iframe_links if f)
                except Exception:
                    pass

                # Reveal dynamic routes in SPAs with interactive tabs / disclosure buttons
                try:
                    tab_locators = page.locator(
                        '[role="tab"], button[aria-controls], button[aria-expanded], nav button, '
                        'button:has-text("Policy"), button:has-text("Policies"), '
                        'button:has-text("Reporting"), button:has-text("Interest"), '
                        'button:has-text("Overview"), button:has-text("Investor")'
                    )
                    tab_count = min(tab_locators.count(), 10)
                    for i in range(tab_count):
                        try:
                            tab_locators.nth(i).click(timeout=1000)
                            page.wait_for_timeout(350)
                            more = page.locator("a[href]").evaluate_all(
                                "(links) => links.map((link) => link.href)"
                            )
                            page_links.update(more)
                        except Exception:
                            continue
                except Exception:
                    pass

                candidates.extend(urljoin(final_url, href) for href in page_links)
                _record_operation(timings, "crawler", "extract_links", final_url, links_started)
            except Exception:
                _record_operation(
                    timings, "crawler", "extract_links_error", final_url, links_started
                )
            finally:
                page.close()

            for candidate in sorted(candidates):
                normalized = normalize_url(urldefrag(candidate)[0])
                if (
                    normalized not in queued
                    and _same_domain(normalized, seed_host)
                    and is_http_url(normalized)
                ):
                    discovered_all.add(normalized)
                    if Path(urlparse(normalized).path).suffix.lower() in _NON_HTML_EXTENSIONS:
                        continue
                    try:
                        validate_url(normalized, authorized)
                    except SafetyError as exc:
                        blocked_map[normalized] = f"Blocked by safety check: {exc}"
                        continue
                    queued.add(normalized)
                    queue.append((normalized, depth + 1))
            delay = max(0.0, config.page_delay_seconds)
            delay_started = perf_counter()
            sleep(delay)
            _record_operation(timings, "crawler", "rate_limit_delay", final_url, delay_started)

    if timings is not None:
        timings.discovered_urls = sorted(discovered_all)  # type: ignore[attr-defined]
        timings.blocked_urls = blocked_map  # type: ignore[attr-defined]
        timings.discovered_count = len(discovered_all)  # type: ignore[attr-defined]

    return sorted(found)


def _record_operation(
    timings: object | None,
    stage: str,
    operation: str,
    page_url: str,
    started: float,
) -> None:
    """Record a crawler operation timing without coupling to the scan module."""
    if timings is None:
        return
    events = getattr(timings, "operation_durations", None)
    if events is not None:
        events.append(
            {
                "stage": stage,
                "operation": operation,
                "page_url": page_url,
                "seconds": round(perf_counter() - started, 4),
            }
        )


def is_http_url(url: str) -> bool:
    """Return whether a URL uses HTTP or HTTPS."""
    return urlparse(url).scheme.lower() in {"http", "https"}
