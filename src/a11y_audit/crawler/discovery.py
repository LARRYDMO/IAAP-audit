"""Same-domain URL discovery within the authorized crawl scope."""

import logging
from collections import Counter, deque
from collections.abc import Iterable, Iterator
from concurrent.futures import Future
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from time import perf_counter
from typing import Any
from urllib.parse import urldefrag, urljoin, urlparse, urlunparse
from xml.etree import ElementTree

from ..config import AppConfig
from ..safety import SafetyError, validate_url
from .browser import chromium_context, load_page
from .clustering import extract_dom_skeleton, extract_interactive_profile
from .page_state import page_content_signals
from .safe_fetch import fetch_bytes
from .worker_pool import BrowserWorkerPool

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
    if port == {"http": 80, "https": 443}.get(parsed.scheme.lower()):
        port = None
    if ":" in hostname:
        hostname = f"[{hostname}]"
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


@dataclass
class _Visit:
    """Return plain observations to the coordinator, never Playwright handles."""

    final_url: str
    status: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    failure: str = ""
    safety_error: str = ""
    over_budget: bool = False
    skeleton: str = ""
    profile: dict[str, Any] = field(default_factory=dict)
    content: dict[str, Any] = field(default_factory=dict)
    origin: str = ""
    links: list[str] = field(default_factory=list)
    disclosure_url: str = ""


def _navigation_error(exc: Exception) -> str:
    reason = str(exc)
    if "401" in reason or "403" in reason:
        return "Authentication required (401/403)"
    if "404" in reason:
        return "Page not found (404)"
    if any(code in reason for code in ("500", "502", "503")):
        return "Server error (5xx)"
    return f"Navigation failed: {type(exc).__name__}"


def _disclosure_links(page: Any, page_links: set[str]) -> str:
    """Inspect safe disclosures and return any URL change that stopped inspection."""
    def guard_action(route: Any) -> None:
        request = route.request
        if request.method not in {"GET", "HEAD"} or (
            request.is_navigation_request() and request.frame == page.main_frame
        ):
            route.abort()
        else:
            route.continue_()

    tabs = page.locator('[role="tab"][aria-controls], button[aria-controls]')
    guarded = False
    for i in range(min(tabs.count(), 10)):
        try:
            # A preceding interaction may have replaced the entire list. Waiting
            # on a vanished nth locator costs Playwright's full timeout each time.
            if i and i >= tabs.count():
                break
            disclosure = tabs.nth(i)
            allowed = disclosure.evaluate(r"""el => {
                const ids = (el.getAttribute('aria-controls') || '').trim().split(/\s+/);
                return el.isConnected && !el.disabled &&
                    !(el.tagName === 'BUTTON' && el.form && el.type === 'submit') &&
                    ids.length > 0 && ids.every(id => id && document.getElementById(id));
            }""", timeout=1000)
            if not allowed:
                continue
            original_url = page.url
            if not guarded:
                # Delayed callbacks also need this guard until the page closes.
                page.route("**/*", guard_action)
                guarded = True
            disclosure.click(timeout=1000)
            page.wait_for_timeout(350)
            if page.url != original_url:
                return normalize_url(page.url)
            page_links.update(page.locator("a[href]").evaluate_all(
                "(links) => links.map(link => link.href).filter(href => typeof href === 'string')"
            ))
        except Exception:
            continue
    return ""


def _extract_links(page: Any, visit: _Visit, timings: object | None) -> None:
    started = perf_counter()
    try:
        page_links = set(page.locator("a[href]").evaluate_all(
            "(links) => links.map(link => link.href).filter(href => typeof href === 'string')"
        ))
        with suppress(Exception):
            frames = page.locator("iframe[src]").evaluate_all(
                "(frames) => frames.map((f) => f.src || f.getAttribute('src'))"
            )
            page_links.update(src for src in frames if src)
        with suppress(Exception):
            visit.disclosure_url = _disclosure_links(page, page_links)
        visit.links.extend(urljoin(visit.final_url, href) for href in page_links)
        _record_operation(timings, "crawler", "extract_links", visit.final_url, started)
    except Exception:
        _record_operation(timings, "crawler", "extract_links_error", visit.final_url, started)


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
    sitemap_cache: dict[str, list[str]] = {}
    origin_locks: dict[str, Lock] = {}
    cache_lock = Lock()

    @contextmanager
    def open_browser(cfg: AppConfig) -> Iterator[Any]:
        started = perf_counter()
        with chromium_context(cfg) as context:
            _record_operation(timings, "crawler", "browser_context_startup", "", started)
            yield context

    def over_budget() -> bool:
        return config.total_budget_seconds is not None and (
            perf_counter() - startup_started >= config.total_budget_seconds
        )

    def visit_page(context: Any, target: str) -> _Visit:
        # Check again after browser startup and the shared rate-limit wait.
        if over_budget():
            return _Visit(target, over_budget=True)
        try:
            page = load_page(
                context, target, config, authorized, timings=timings,
                profile_stage="crawler_navigation",
            )
        except Exception as exc:
            return _Visit(target, failure=_navigation_error(exc))
        try:
            result = _Visit(
                normalize_url(page.url), getattr(page, "last_response_status", 200),
                getattr(page, "audit_navigation", {}),
            )
            try:
                validate_url(result.final_url, authorized)
            except SafetyError as exc:
                result.safety_error = f"Safety error: {exc}"
                return result
            if isinstance(result.status, int) and result.status >= 400:
                return result
            result.skeleton = extract_dom_skeleton(page)
            result.profile = extract_interactive_profile(page)
            result.content = page_content_signals(page)

            # Only one worker fetches each origin's sitemap. The coordinator
            # attaches it to the first page in crawl order, regardless of speed.
            parsed = urlparse(result.final_url)
            result.origin = f"{parsed.scheme}://{parsed.netloc}"
            with cache_lock:
                lock = origin_locks.setdefault(result.origin, Lock())
            with lock:
                if result.origin not in sitemap_cache:
                    started = perf_counter()
                    sitemap_cache[result.origin] = _sitemap_urls(page, result.final_url, authorized)
                    _record_operation(
                        timings, "crawler", "sitemap_fetch_parse", result.final_url, started
                    )
            _extract_links(page, result, timings)
            return result
        finally:
            page.close()

    def record_delay(seconds: float, target: str) -> None:
        _record_operation(timings, "crawler", "rate_limit_delay", target, perf_counter() - seconds)

    # Reserve attempts before submitting. Only the coordinator changes the queue,
    # ledger and sample inputs, always in breadth-first order.
    pending: deque[tuple[str, int, Future[_Visit]]] = deque()
    with BrowserWorkerPool(config, context_factory=open_browser) as pool:
        while queue or pending:
            while queue and len(pending) < config.max_concurrent_pages:
                target, level = queue.popleft()
                if target in found:
                    continue
                site = site_for(target)
                if limit is not None and attempts[site] >= limit:
                    record(target, "SKIPPED_LIMIT", "Configured per-site page limit reached")
                    continue
                if over_budget():
                    record(target, "SKIPPED_BUDGET", "Crawl time budget exhausted")
                    continue
                attempts[site] += 1
                future = pool.submit(
                    visit_page, target, on_delay=lambda delay, url=target: record_delay(delay, url)
                )
                pending.append((target, level, future))
            if not pending:
                break
            url, depth, future = pending.popleft()
            visit = future.result()
            if url in found:
                continue
            if visit.over_budget:
                record(url, "SKIPPED_BUDGET", "Crawl time budget exhausted")
                continue
            if visit.failure:
                blocked_map[url] = visit.failure
                record(url, "FAILED", visit.failure)
                continue
            final_url, resp_status = visit.final_url, visit.status
            discovered_all.add(final_url)
            if visit.safety_error:
                blocked_map[final_url] = visit.safety_error
                record(url, "BLOCKED", "Redirect destination failed authorization or safety",
                       final_url=final_url)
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
                       navigation_metadata=visit.metadata)
                if final_url != url:
                    record(url, "REDIRECTED", "Redirected to a failed URL", final_url=final_url,
                           http_status=resp_status)
                continue
            if final_url != url:
                record(url, "REDIRECTED", "Redirected during discovery", final_url=final_url,
                       http_status=resp_status)
            if final_url in found:
                if final_url != url:
                    record(url, "DUPLICATE", "Redirect target was already loaded",
                           final_url=final_url, http_status=resp_status)
                continue
            found.add(final_url)
            if isinstance(resp_status, int):
                page_http_statuses[final_url] = resp_status
            observed_skeleton = visit.skeleton
            if observed_skeleton not in {"", "body()", "main()"}:
                page_skeletons[final_url] = observed_skeleton
            profile = visit.profile
            page_interactive_profiles[final_url] = profile
            for nav_href in profile.get("primary_nav_links") or []:
                try:
                    primary_nav_urls.add(normalize_url(urldefrag(nav_href)[0]))
                except ValueError:
                    continue
            page_content[final_url] = visit.content
            record(final_url, "DISCOVERED", "Loaded for discovery; accessibility checks pending",
                   loaded=True, http_status=resp_status)
            if visit.disclosure_url:
                record(final_url, "DISCOVERED",
                       "Disclosure changed the URL; dynamic extraction stopped",
                       loaded=True, final_url=visit.disclosure_url)

            seed_host = urlparse(final_url).hostname or ""
            candidates = visit.links
            if visit.origin not in sitemap_origins:
                sitemap_origins.add(visit.origin)
                candidates.extend(sitemap_cache[visit.origin])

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
