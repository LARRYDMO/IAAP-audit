"""Playwright browser lifecycle and safe page loading."""

from collections.abc import Iterator
from contextlib import contextmanager, suppress
from time import perf_counter
from typing import Any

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
        started = perf_counter()
        resp = None
        initial_snapshot = {}
        try:
            resp = page.goto(url, wait_until="load", timeout=config.page_timeout_ms)
            initial_snapshot = rendered_snapshot(page)
            with suppress(Exception):
                page.wait_for_load_state("networkidle", timeout=2500)
            _record_timing(
                timings, profile_stage, "goto_load_settled", url, perf_counter() - started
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
            fallback_started = perf_counter()
            resp = page.goto(url, wait_until="domcontentloaded", timeout=config.page_timeout_ms)
            _record_timing(
                timings,
                profile_stage,
                "goto_domcontentloaded_fallback",
                url,
                perf_counter() - fallback_started,
            )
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
        page.audit_navigation = classify_page_state(  # type: ignore[attr-defined]
            metadata, config.minimum_rendered_text_characters
        )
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
