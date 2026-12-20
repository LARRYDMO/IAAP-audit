"""Playwright browser lifecycle and safe page loading."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import lru_cache
from time import perf_counter
from typing import Any

from .. import safety
from ..config import AppConfig
from ..safety import validate_url
from .page_state import classify_page_state, rendered_snapshot


@contextmanager
def chromium_context(config: AppConfig) -> Iterator[Any]:
    """Yield an isolated Chromium context configured for an audit."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required. Install dependencies and run `playwright install chromium`."
        ) from exc

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=config.user_agent,
            service_workers="block",
            # The audit harness injects axe into the inspected document. This
            # must not alter the site's behavior, but strict CSP would otherwise
            # prevent the deterministic check from running at all.
            bypass_csp=True,
        )
        from ..checks.media import MEDIA_PLAYBACK_INIT_SCRIPT

        context.add_init_script(MEDIA_PLAYBACK_INIT_SCRIPT)
        try:
            yield context
        finally:
            context.close()
            browser.close()


def _guard_scan_network(page: Any, authorized: set[str]) -> None:
    """Check one-off scan requests in Chromium, including each HTTP redirect hop."""
    # Playwright's page.route only intercepts the first URL of a redirect chain.
    session = page.context.new_cdp_session(page)
    # Reuse DNS checks across assets on this page only. Navigation always revalidates.
    public_host = lru_cache(maxsize=256)(safety.resolve_and_check_host)

    def allowed(url: str, *, document: bool) -> bool:
        try:
            if document:
                validate_url(url, authorized)
                return True
            return public_host(safety.scan_target_host(url))
        except (safety.SafetyError, ValueError, OSError):
            return False

    def check_request(event: dict[str, Any]) -> None:
        request_id = event["requestId"]
        if allowed(event["request"]["url"], document=event["resourceType"] == "Document"):
            session.send("Fetch.continueRequest", {"requestId": request_id})
        else:
            session.send("Fetch.failRequest", {
                "requestId": request_id, "errorReason": "BlockedByClient",
            })

    def check_socket(socket: Any) -> None:
        if allowed(socket.url.replace("ws", "http", 1), document=False):
            socket.connect_to_server()
        else:
            socket.close()

    session.on("Fetch.requestPaused", check_request)
    session.send("Fetch.enable", {"patterns": [
        {"urlPattern": "http://*"}, {"urlPattern": "https://*"},
    ]})
    if hasattr(page, "route_web_socket"):
        page.route_web_socket("**/*", check_socket)


def _navigate(
    page: Any,
    url: str,
    config: AppConfig,
    authorized: set[str],
    timings: Any,
    stage: str,
) -> tuple[Any, bool]:
    """Allow one extra wait for a slow page without replaying a committed document."""
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

    response = None
    committed = False
    for attempt in range(2):
        started = perf_counter()
        try:
            if not committed:
                response = page.goto(url, wait_until="commit", timeout=config.page_timeout_ms)
                committed = True
                if page.url != url:
                    validate_url(page.url, authorized)
            # A zero Playwright timeout disables the deadline. Keep each attempt finite.
            elapsed_ms = int((perf_counter() - started) * 1000)
            remaining_ms = max(1, config.page_timeout_ms - elapsed_ms)
            page.wait_for_load_state("load", timeout=remaining_ms)
            return response, True
        except PlaywrightTimeoutError:
            _record_timing(
                timings, stage, "load_timeout" if committed else "commit_timeout",
                url, perf_counter() - started, detail=f"attempt {attempt + 1}",
            )
            if committed:
                validate_url(page.url, authorized)
                if attempt:
                    # Preserve inspectable content, but never report full coverage.
                    if page.evaluate("() => document.readyState") in ("interactive", "complete"):
                        return response, False
                    raise
            else:
                # Never repeat a navigation if the tab left the initial blank document.
                if attempt or page.url != "about:blank":
                    raise
                # Let the browser deliver late commit events during the rate-limit delay.
                page.wait_for_timeout(config.page_delay_seconds * 1000)
                if page.url != "about:blank":
                    raise
                validate_url(url, authorized)
    raise AssertionError("Unreachable navigation state")


def load_page(
    context: Any,
    url: str,
    config: AppConfig,
    authorized: set[str],
    *,
    timings: Any = None,
    profile_stage: str = "navigation",
) -> Any:
    """Load a page and re-check its final URL after redirects."""
    validate_url(url, authorized)
    page = context.new_page()
    try:
        if safety.has_scan_authorization(authorized):
            _guard_scan_network(page, authorized)
        started = perf_counter()
        try:
            resp, loaded = _navigate(page, url, config, authorized, timings, profile_stage)
            validate_url(page.url, authorized)
            initial_snapshot = rendered_snapshot(page)
            if loaded:
                with suppress(Exception):
                    page.wait_for_load_state(
                        "networkidle", timeout=min(2500, config.page_timeout_ms)
                    )
            _record_timing(
                timings, profile_stage, "goto_load_settled" if loaded else "goto_load_partial",
                url, perf_counter() - started,
            )
        except Exception as first_error:
            _record_timing(
                timings,
                profile_stage,
                "goto_load_error",
                url,
                perf_counter() - started,
                detail=type(first_error).__name__,
            )
            raise
        validate_url(page.url, authorized)
        status = resp.status if resp else None
        status = status if type(status) is int else None
        page.last_response_status = status  # type: ignore[attr-defined]
        chain = []
        request = getattr(resp, 'request', None) if resp else None
        while request is not None and len(chain) < 12:
            if not isinstance(getattr(request, 'url', None), str):
                break
            response = request.response()
            chain.append({"url": request.url, "status": response.status if response else None})
            request = request.redirected_from
        metadata = rendered_snapshot(page)
        metadata['initial_title'] = initial_snapshot.get('title')
        metadata['initial_main_text_length'] = initial_snapshot.get('main_text_length')
        metadata['shell_changed'] = any(initial_snapshot.get(key) != metadata.get(key)
                                        for key in ('title', 'main_text_length', 'text_start'))
        metadata.update(http_status=status, redirect_chain=list(reversed(chain)))
        navigation = classify_page_state(metadata, config.minimum_rendered_text_characters)
        if not loaded:
            navigation["load_timed_out"] = True
            if navigation["page_state"] == "OK":
                navigation.update(
                    page_state="PARTIAL",
                    state_reason="Page load did not finish. Rendered evidence may be incomplete.",
                )
        page.audit_navigation = navigation  # type: ignore[attr-defined]
        return page
    except Exception:
        page.close()
        raise


def _record_timing(
    timings: Any,
    stage: str,
    operation: str,
    page_url: str,
    seconds: float,
    *,
    detail: str | None = None,
) -> None:
    """Append a small navigation timing event to a scan timing collector."""
    if timings is None:
        return
    event = {
        "stage": stage,
        "operation": operation,
        "page_url": page_url,
        "seconds": round(seconds, 4),
    }
    if detail:
        event["detail"] = detail
    timings.operation_durations.append(event)
