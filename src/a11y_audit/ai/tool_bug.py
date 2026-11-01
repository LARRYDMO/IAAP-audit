"""Tool-bug detector and keyboard re-testing heuristics.

Distinguishes headless browser artifacts and sequential false alarms from true
WCAG 2.1.1 (keyboard reachable) and WCAG 2.1.2 (keyboard trap) failures.
"""

from __future__ import annotations

import contextlib
import json
import logging
from typing import TYPE_CHECKING, Any

from .call_wrapper import AICallWrapper
from .schemas import KeyboardToolBugAssessment

if TYPE_CHECKING:
    from playwright.sync_api import Page

LOGGER = logging.getLogger(__name__)

KEYBOARD_TOOL_BUG_PROMPT_TEMPLATE = """Original claim: {claim}
Tab trace (element focused after each Tab press): {trace}

Question: is the claim supported? Consider that (a) skip links are often
visually hidden until focused, (b) headless Chromium may leave the page after
the last focusable element, which is not a keyboard trap, (c) a real trap
means focus returns to the same element after Tab AND Shift+Tab.

Return ONLY JSON matching the schema."""


def looks_like_tool_bug(findings: list[Any], total_pages: int) -> bool:
    """Evaluate whether identical findings across pages indicate a tool/harness artifact.

    If an identical selector fails on every single page of a multi-page site,
    or across 100% of tested pages, it often indicates headless harness focus loss.
    """
    if not findings or total_pages <= 0:
        return False

    if len(findings) == 1 and total_pages > 1:
        return False

    pages: set[Any] = set()
    selectors: set[str] = set()

    for item in findings:
        if isinstance(item, dict):
            page_val = item.get("page") or item.get("page_id") or item.get("url")
            sel_val = item.get("selector") or item.get("target") or ""
        else:
            page_val = (
                getattr(item, "page", None)
                or getattr(item, "page_id", None)
                or getattr(item, "url", None)
            )
            sel_val = getattr(item, "selector", "") or ""

        if page_val is not None:
            pages.add(page_val)
        if sel_val:
            selectors.add(str(sel_val).strip())

    same_pages = len(pages)
    identical_selector = len(selectors) == 1 and bool(selectors)

    return (same_pages == total_pages and total_pages > 1) or identical_selector


def retest_keyboard(page: Page, selector: str = "", max_tabs: int = 60) -> list[str]:
    """Press Tab up to N times and log document.activeElement after each press."""
    trace: list[str] = []
    with contextlib.suppress(Exception):
        page.focus("body")

    for _ in range(max_tabs):
        try:
            page.keyboard.press("Tab")
            entry = page.evaluate(
                "() => { const e = document.activeElement; "
                "return e ? e.tagName + (e.id ? '#' + e.id : '') + '|' + (e.className||'') : null }"
            )
            trace.append(str(entry) if entry else "null")
        except Exception as exc:
            trace.append(f"error:{exc}")
            break
    return trace


def interpret_keyboard_trace(
    caller: AICallWrapper,
    claim: str,
    trace: list[str],
) -> KeyboardToolBugAssessment:
    """Use AI to interpret the activeElement trace against the claimed keyboard barrier."""
    formatted_trace = json.dumps(trace[:60])
    prompt = KEYBOARD_TOOL_BUG_PROMPT_TEMPLATE.format(claim=claim, trace=formatted_trace)

    system_instruction = (
        "You are evaluating keyboard accessibility navigation logs for potential tool bugs. "
        "Distinguish between standard browser behavior (like leaving the document after the last "
        "focusable control) versus authentic keyboard traps or reachability defects."
    )

    call_res = caller.ask(
        system=system_instruction,
        user_text=prompt,
        schema_cls=KeyboardToolBugAssessment,
        prompt_version="tool-bug-v1",
        task_name="keyboard_tool_bug",
    )
    return call_res.data


def retest_keyboard_trap_with_trace(
    page: Page,
    selector: str = "button.dropdown-toggle",
    steps: int = 5,
) -> dict[str, Any]:
    """Test target control with forward Tab and reverse Shift+Tab to verify focus escape.

    Returns a structured dictionary with activeElement transitions in both directions
    and whether focus escaped successfully without trap.
    """

    def _get_active() -> dict[str, str]:
        return page.evaluate(
            """() => {
                const el = document.activeElement;
                return el ? {
                    tag: el.tagName,
                    id: el.id || '',
                    class: (el.className && typeof el.className === 'string') ? el.className : '',
                    text: (el.innerText || el.textContent || '').trim().slice(0, 30),
                    aria_label: el.getAttribute('aria-label') || ''
                } : {tag: 'null', id: '', class: '', text: '', aria_label: ''};
            }"""
        )

    # Focus target
    with contextlib.suppress(Exception):
        target_loc = page.locator(selector).first
        if target_loc.count() > 0:
            target_loc.focus()

    initial = _get_active()

    # Forward Tab trace
    forward_trace: list[dict[str, str]] = []
    for _ in range(steps):
        try:
            page.keyboard.press("Tab")
            forward_trace.append(_get_active())
        except Exception as exc:
            forward_trace.append(
                {"tag": "error", "id": "", "class": "", "text": str(exc), "aria_label": ""}
            )
            break

    # Re-focus target for reverse trace
    with contextlib.suppress(Exception):
        target_loc = page.locator(selector).first
        if target_loc.count() > 0:
            target_loc.focus()

    # Reverse Shift+Tab trace
    reverse_trace: list[dict[str, str]] = []
    for _ in range(steps):
        try:
            page.keyboard.press("Shift+Tab")
            reverse_trace.append(_get_active())
        except Exception as exc:
            reverse_trace.append(
                {"tag": "error", "id": "", "class": "", "text": str(exc), "aria_label": ""}
            )
            break

    escapes_forward = any(
        t["tag"] != initial["tag"] or t["class"] != initial["class"] or t["text"] != initial["text"]
        for t in forward_trace
    )
    escapes_reverse = any(
        t["tag"] != initial["tag"] or t["class"] != initial["class"] or t["text"] != initial["text"]
        for t in reverse_trace
    )
    is_trapped = not (escapes_forward and escapes_reverse)

    return {
        "target": selector,
        "initial": initial,
        "forward_trace": forward_trace,
        "reverse_trace": reverse_trace,
        "escapes_forward": escapes_forward,
        "escapes_reverse": escapes_reverse,
        "is_trapped": is_trapped,
    }
