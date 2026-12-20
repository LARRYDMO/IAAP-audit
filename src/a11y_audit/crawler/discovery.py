"""Same-domain URL discovery within the authorized crawl scope."""

import logging
from collections import Counter, deque
from collections.abc import Iterable
from pathlib import Path
from time import perf_counter, sleep
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

from ..config import AppConfig
from ..safety import SafetyError, validate_url
from .browser import chromium_context, load_page
from .safe_fetch import fetch_bytes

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


def _sitemap_urls(
    page: object, base_url: str, authorized: set[str] | None = None,
) -> list[str]:
    """Read sitemap URLs from the site's conventional sitemap endpoint."""
    sitemap_url = urljoin(base_url, "/sitemap.xml")
    try:
        response = fetch_bytes(
            sitemap_url, authorized or {urlparse(base_url).hostname or ""},
            max_bytes=2 * 1024 * 1024, timeout_seconds=10, page=page,
        )
    except Exception as exc:
        LOGGER.warning(
            "Sitemap fetch failed for %s; continuing with page-link discovery: %s",
            sitemap_url,
            type(exc).__name__,
        )
        return []
    try:
        root = ElementTree.fromstring(response.content)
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

    found: set[str] = set()
    seed_sites = {_domain_base(urlparse(url).hostname or "") for url in seeds}
    attempts: Counter[str] = Counter()
    limit = config.max_pages_per_site

    def site_for(target: str) -> str:
        # Keep www and linked subdomains inside the originating site's allowance.
        host = _domain_base(urlparse(target).hostname or "")
        return min(
            (site for site in seed_sites if host == site or host.endswith(f".{site}")),
            key=len, default=host,
        )
    queued: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    discovered_all: set[str] = set(seeds)
    blocked_map: dict[str, str] = {}
    ledger: dict[str, dict] = {}
    sitemap_origins: set[str] = set()
    page_skeletons: dict[str, str] = {}
    page_content: dict[str, dict] = {}
    page_interactive_profiles: dict[str, dict] = {}
    page_http_statuses: dict[str, int] = {}
    primary_nav_urls: set[str] = set()

    def record(
        url: str, state: str, reason: str, *, referrer: str | None = None, **details,
    ) -> None:
        item = ledger.setdefault(url, {"url": url, "referrers": [],
                                       "duplicate_references": 0, "loaded": False})
        category = state
        if state.startswith("SKIPPED_") or state == "OUT_OF_SCOPE":
            state = "SKIPPED"
        item.update(state=state, category=category, reason=reason, **details)
        if referrer and referrer not in item["referrers"]:
            item["referrers"].append(referrer)

    for url in seeds:
        if url not in queued:
            queued.add(url)
            queue.append((url, 0))
            record(url, "QUEUED", "Seed URL queued for discovery")

    startup_started = perf_counter()
    with chromium_context(config) as context:
        _record_operation(timings, "crawler", "browser_context_startup", "", startup_started)
        last_navigation: float | None = None
        while queue:
            url, depth = queue.popleft()
            if url in found:
                continue
            site = site_for(url)
            if limit is not None and attempts[site] >= limit:
                record(url, "SKIPPED_LIMIT", "Configured per-site page limit reached")
                continue
            if last_navigation is not None and config.page_delay_seconds:
                delay_started = perf_counter()
                wait = config.page_delay_seconds - (delay_started - last_navigation)
                if wait > 0:
                    sleep(wait)
                    _record_operation(timings, "crawler", "rate_limit_delay", url, delay_started)
            if (config.total_budget_seconds is not None
                    and perf_counter() - startup_started >= config.total_budget_seconds):
                record(url, "SKIPPED_BUDGET", "Crawl time budget exhausted")
                for pending_url, _pending_depth in queue:
                    if pending_url not in found:
                        record(pending_url, "SKIPPED_BUDGET", "Crawl time budget exhausted")
                queue.clear()
                break
            # A failed request still consumes a slot in an explicit client limit.
            attempts[site] += 1
            last_navigation = perf_counter()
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
                    blocked_map[url] = f"Navigation failed: {type(exc).__name__}"
                record(url, "FAILED", blocked_map[url])
                continue
            final_url = normalize_url(page.url)
            resp_status = getattr(page, "last_response_status", 200)
            discovered_all.add(final_url)
            try:
                validate_url(final_url, authorized)
            except SafetyError as exc:
                blocked_map[final_url] = f"Safety error: {exc}"
                record(url, "BLOCKED", "Redirect destination failed authorization or safety",
                       final_url=final_url)
                page.close()
                continue

            if isinstance(resp_status, int) and resp_status >= 400:
                if resp_status in (401, 403):
                    blocked_map[final_url] = f"Authentication required ({resp_status})"
                elif resp_status == 404:
                    blocked_map[final_url] = "Page not found (404)"
                elif resp_status >= 500:
                    blocked_map[final_url] = f"Server error ({resp_status})"
                else:
                    blocked_map[final_url] = f"HTTP error {resp_status}"
                record(final_url, "FAILED", blocked_map[final_url],
                       http_status=resp_status, loaded=True,
                       navigation_metadata=getattr(page, 'audit_navigation', {}))
                if final_url != url:
                    record(url, "REDIRECTED", "Redirected to a failed URL", final_url=final_url,
                           http_status=resp_status)
                page.close()
                continue
            if final_url != url:
                record(url, "REDIRECTED", "Redirected during discovery", final_url=final_url,
                       http_status=resp_status)
            if final_url in found:
                if final_url != url:
                    record(url, "DUPLICATE", "Redirect target was already loaded",
                           final_url=final_url, http_status=resp_status)
                page.close()
                continue
            found.add(final_url)
            if isinstance(resp_status, int):
                page_http_statuses[final_url] = resp_status
            from .clustering import extract_dom_skeleton, extract_interactive_profile

            observed_skeleton = extract_dom_skeleton(page)
            if observed_skeleton not in {"", "body()", "main()"}:
                page_skeletons[final_url] = observed_skeleton
            profile = extract_interactive_profile(page)
            page_interactive_profiles[final_url] = profile
            for nav_href in profile.get("primary_nav_links") or []:
                try:
                    primary_nav_urls.add(normalize_url(urldefrag(nav_href)[0]))
                except ValueError:
                    continue
            from .page_state import page_content_signals

            page_content[final_url] = page_content_signals(page)
            record(final_url, "DISCOVERED", "Loaded for discovery; accessibility checks pending",
                   loaded=True, http_status=resp_status)

            seed_host = urlparse(final_url).hostname or ""
            sitemap_started = perf_counter()
            parsed_final = urlparse(final_url)
            origin = f"{parsed_final.scheme}://{parsed_final.netloc}"
            # A sitemap is an origin-level source. Replaying it for every page
            # multiplies the ledger and referrer list on large, unsampled scans.
            candidates: list[str] = []
            if origin not in sitemap_origins:
                sitemap_origins.add(origin)
                candidates.extend(_sitemap_urls(page, final_url, authorized))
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
                        '[role="tab"][aria-controls], button[aria-controls]'
                    )
                    tab_count = min(tab_locators.count(), 10)
                    for i in range(tab_count):
                        try:
                            disclosure = tab_locators.nth(i)
                            allowed = disclosure.evaluate(r"""el => {
                                const ids = (el.getAttribute('aria-controls') || '')
                                    .trim().split(/\s+/);
                                return el.isConnected && !el.disabled &&
                                    !(el.tagName === 'BUTTON' && el.form && el.type === 'submit') &&
                                    ids.length > 0 && ids.every(
                                        id => id && document.getElementById(id));
                            }""")
                            if not allowed:
                                continue
                            original_url = page.url

                            def guard_action(route, current_page=page):
                                request = route.request
                                if (request.method not in {'GET', 'HEAD'} or
                                    (request.is_navigation_request() and
                                     request.frame == current_page.main_frame)):
                                    route.abort()
                                else:
                                    route.continue_()

                            page.route('**/*', guard_action)
                            # Delayed callbacks can run after click() returns.
                            # Keep this guard until the discovery page closes.
                            disclosure.click(timeout=1000)
                            page.wait_for_timeout(350)
                            if page.url != original_url:
                                record(final_url, 'DISCOVERED',
                                       'Disclosure changed the URL; dynamic extraction stopped',
                                       loaded=True, final_url=normalize_url(page.url))
                                break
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

            at_depth_limit = config.max_depth is not None and depth >= config.max_depth
            for candidate in sorted(candidates):
                try:
                    normalized = normalize_url(urldefrag(candidate)[0])
                except ValueError:
                    record(candidate, "BLOCKED", "Invalid URL", referrer=final_url)
                    continue
                if normalized in ledger:
                    ledger[normalized]["duplicate_references"] += 1
                    refs = ledger[normalized]["referrers"]
                    if final_url not in refs:
                        refs.append(final_url)
                    if ledger[normalized]["category"] != "SKIPPED_DEPTH" or at_depth_limit:
                        continue
                if not is_http_url(normalized):
                    record(normalized, "SKIPPED_NON_HTTP", "URL is not HTTP or HTTPS",
                           referrer=final_url)
                    continue
                if not _same_domain(normalized, seed_host):
                    record(normalized, "OUT_OF_SCOPE", "Outside seed domain", referrer=final_url)
                    continue
                if normalized not in queued:
                    discovered_all.add(normalized)
                    if Path(urlparse(normalized).path).suffix.lower() in _NON_HTML_EXTENSIONS:
                        record(normalized, "SKIPPED_NON_HTML", "Resource is not an HTML page",
                               referrer=final_url)
                        continue
                    try:
                        validate_url(normalized, authorized)
                    except SafetyError as exc:
                        blocked_map[normalized] = f"Blocked by safety check: {exc}"
                        record(normalized, "BLOCKED", "Authorization or safety check failed",
                               referrer=final_url)
                        continue
                    if at_depth_limit:
                        record(normalized, "SKIPPED_DEPTH", "Maximum crawl depth reached",
                               referrer=final_url)
                        continue
                    queued.add(normalized)
                    queue.append((normalized, depth + 1))
                    record(normalized, "QUEUED", "Discovered link queued", referrer=final_url)
    if timings is not None:
        timings.crawl_ledger = list(ledger.values())  # type: ignore[attr-defined]
        timings.page_skeletons = page_skeletons  # type: ignore[attr-defined]
        timings.page_content = page_content  # type: ignore[attr-defined]
        timings.page_interactive_profiles = page_interactive_profiles  # type: ignore[attr-defined]
        timings.page_http_statuses = page_http_statuses  # type: ignore[attr-defined]
        timings.primary_nav_urls = sorted(primary_nav_urls)  # type: ignore[attr-defined]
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
