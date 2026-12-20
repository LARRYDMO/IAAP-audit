"""Run isolated, offline remediation previews independently of the live scanner."""

from __future__ import annotations

import contextlib
import json
import logging
from collections import deque
from collections.abc import Iterator
from concurrent.futures import Future
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import AppConfig
from ..crawler.worker_pool import BrowserWorkerPool
from .suggest import RemediationSuggestion

LOGGER = logging.getLogger(__name__)


def manual_only(fix: RemediationSuggestion) -> bool:
    """Identify advice for which the validator cannot inject a change."""
    return not fix.after_code or fix.recommended_change.startswith("Manual fix required")


@contextlib.contextmanager
def _offline_page(browser: Any, snapshot: str) -> Iterator[Any]:
    """Disable scripts, service workers and all networking before loading saved HTML."""
    with browser.new_context(
        java_script_enabled=False, service_workers="block", offline=True
    ) as context:
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_content(snapshot, wait_until="domcontentloaded", timeout=20000)
        yield page


class _Snapshots:
    """Each worker may retain one unmodified page for read-only selector lookups."""

    def __init__(self, browser: Any) -> None:
        self.browser = browser
        self.read_only = contextlib.ExitStack()
        self.page_id: int | None = None
        self.page: Any = None

    @contextlib.contextmanager
    def open(self, page_id: int, snapshot: str, fix: RemediationSuggestion) -> Iterator[Any]:
        """Every preview capable of mutating the DOM gets a fresh, disposable context."""
        if not manual_only(fix):
            with _offline_page(self.browser, snapshot) as page:
                yield page
            return
        if self.page_id != page_id or self.page.is_closed() or self.page.url != "about:blank":
            self.read_only.close()
            self.page_id = None
            self.page = self.read_only.enter_context(_offline_page(self.browser, snapshot))
            self.page_id = page_id
        yield self.page


@contextlib.contextmanager
def _preview_worker(config: AppConfig) -> Iterator[_Snapshots | None]:
    """Initialize and tear down each synchronous Playwright driver on its own thread."""
    with contextlib.ExitStack() as stack:
        try:
            from playwright.sync_api import sync_playwright

            driver = stack.enter_context(sync_playwright())
            browser = stack.enter_context(driver.chromium.launch(headless=True))
            snapshots = _Snapshots(browser)
            stack.enter_context(snapshots.read_only)
        except Exception as exc:
            LOGGER.warning("Could not launch Playwright for fix preview: %s", type(exc).__name__)
            snapshots = None
        yield snapshots


def _preview(
    pages: _Snapshots | None, snapshot: str, row: dict[str, Any],
    fix: RemediationSuggestion, detail: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    from .templates import _unverified_preview, validate_rule_fix_in_playwright

    selector = row["selector"] or ""
    rule = row["rule_id"] or ""
    snippet = row["dom_snippet"] or ""
    if pages is None:
        return snippet, _unverified_preview(rule, selector, "The browser preview is unavailable.")
    try:
        with pages.open(row["page_id"], snapshot, fix) as page:
            if selector and page.locator(selector).count() == 1:
                snippet = page.locator(selector).evaluate("element => element.outerHTML")
            result = validate_rule_fix_in_playwright(
                page=page, rule_id=rule, selector=selector, dom_snippet=snippet,
                fix=fix, detail=detail, finding_id=row["id"],
            )
        return snippet, result
    except Exception as exc:
        return snippet, _unverified_preview(
            rule, selector, f"Snapshot preview failed ({type(exc).__name__})."
        )


Preview = Future[tuple[str, dict[str, Any]]]
_Job = tuple[dict[str, Any], RemediationSuggestion | Exception, dict[str, Any], Preview]


def ordered_previews(
    conn: Any, rows: list[Any], config: dict[str, Any], enabled: bool, max_workers: int | None,
) -> Iterator[_Job]:
    """Read snapshots on the DB thread and bound pending jobs, preserving finding order."""
    from .templates import _unverified_preview, generate_rule_fix

    @lru_cache(maxsize=2)
    def load_snapshot(page_id: int) -> str:
        evidence = conn.execute(
            "SELECT file_path, content FROM evidence WHERE page_id = ? "
            "AND evidence_type = 'rendered_html' ORDER BY id DESC LIMIT 1", (page_id,),
        ).fetchone()
        if not evidence:
            return ""
        path = evidence["file_path"]
        if path and Path(path).is_file():
            return Path(path).read_text(encoding="utf-8")
        return evidence["content"] or ""

    # Browser startup dominates very small scans. Limit peak memory on large ones.
    requested = max_workers if max_workers is not None else config.get("max_concurrent_pages", 2)
    limit = max(1, min(int(requested or 1), 4, len(rows) // 4)) if enabled else 1
    local = AppConfig(max_concurrent_pages=limit, page_delay_seconds=0)
    pending: deque[_Job] = deque()
    with BrowserWorkerPool(local, context_factory=_preview_worker) as pool:
        for row in rows:
            item = dict(row)
            rule = item["rule_id"] or ""
            selector = item["selector"] or ""
            snippet = item["dom_snippet"] or ""
            detail: dict[str, Any] = {}
            preview: Preview = Future()
            try:
                raw = item["detail"]
                detail = json.loads(raw) if isinstance(raw, str) else (raw or {})
                detail["contrast_safety_margin"] = config.get("contrast_safety_margin", 0.5)
                fix = generate_rule_fix(
                    rule_id=rule, selector=selector, dom_snippet=snippet,
                    detail=detail, page_url=item["url"] or "",
                )
                reason: str | None = None
                if detail.get("selector_supported") is False:
                    reason = "Frame/shadow target resolution is unsupported."
                elif not enabled:
                    reason = "Browser validation was disabled."
                else:
                    try:
                        snapshot = load_snapshot(item["page_id"])
                        if snapshot.strip():
                            preview = pool.submit(_preview, snapshot, item, fix, detail)
                        else:
                            reason = "Saved rendered HTML evidence is unavailable."
                    except Exception as exc:
                        reason = f"Snapshot preview failed ({type(exc).__name__})."
                if reason:
                    preview.set_result((snippet, _unverified_preview(rule, selector, reason)))
                pending.append((item, fix, detail, preview))
            except Exception as exc:
                pending.append((item, exc, detail, preview))
            if len(pending) >= limit * 2:
                yield pending.popleft()
        yield from pending
