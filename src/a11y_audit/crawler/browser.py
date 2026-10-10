"""Playwright browser lifecycle and safe page loading."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from ..config import AppConfig
from ..safety import validate_url


@contextmanager
def chromium_context(config: AppConfig) -> Iterator[Any]:
    """Yield an isolated Chromium context configured for an audit."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "Playwright is required. Install dependencies and run "
            "`playwright install chromium`."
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
        try:
            yield context
        finally:
            context.close()
            browser.close()


def load_page(context: Any, url: str, config: AppConfig, authorized: set[str]) -> Any:
    """Load a page and re-check its final URL after redirects."""
    validate_url(url, authorized)
    page = context.new_page()
    try:
        page.goto(url, wait_until="networkidle", timeout=config.page_timeout_ms)
        validate_url(page.url, authorized)
        return page
    except Exception:
        page.close()
        raise
