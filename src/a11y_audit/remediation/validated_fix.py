"""Validated remediation loop: compute candidates in code, generate patch, and re-test.

Enforces that fixes are never trusted without re-testing in the live DOM.
Assigns status: 'verified_by_rescan' or 'unverified'.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any

from ..ai.call_wrapper import AICallWrapper
from ..ai.schemas import ValidatedFixSuggestion
from .colors import contrast_ratio, parse_color, relative_luminance

if TYPE_CHECKING:
    from playwright.sync_api import Page

LOGGER = logging.getLogger(__name__)


def _focus_target_is_obscured(page: Any, selector: str) -> bool:
    """Focus a target and use hit testing to see whether an overlay fully covers it."""
    target = page.locator(selector).first
    if not target.count() or not target.is_visible():
        return True
    target.focus()
    obscured = page.evaluate(
        """selector => {
              const el = document.querySelector(selector);
              if (!el || document.activeElement !== el) return true;
              const r = el.getBoundingClientRect();
              if (r.width <= 0 || r.height <= 0) return true;
              let visibleSamples = 0;
              for (const xRatio of [0.2, 0.5, 0.8]) {
                for (const yRatio of [0.2, 0.5, 0.8]) {
                  const x = r.left + r.width * xRatio;
                  const y = r.top + r.height * yRatio;
                  if (x < 0 || y < 0 || x >= innerWidth || y >= innerHeight) continue;
                  const hit = document.elementFromPoint(x, y);
                  if (hit && (hit === el || el.contains(hit))) visibleSamples++;
                }
              }
              return visibleSamples === 0;
            }""",
        selector,
    )
    # Only an explicit boolean result can establish that the target is visible.
    return obscured is not False


def _axe_rule_target_passed(results: Any, rule: str, selector: str) -> bool:
    """Require a positive same-rule, same-target axe result with no unresolved match."""
    if not isinstance(results, dict) or results.get("error") is not None:
        return False

    passed = False
    for category in ("violations", "incomplete", "passes", "inapplicable"):
        entries = results.get(category)
        if not isinstance(entries, list):
            return False
        for entry in entries:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("id"), str)
                or not entry["id"].strip()
            ):
                return False
            nodes = entry.get("nodes")
            if not isinstance(nodes, list):
                return False
            matching_rule = entry["id"] == rule
            if matching_rule and (category == "inapplicable" or not nodes):
                return False
            for node in nodes:
                if not isinstance(node, dict):
                    return False
                target = node.get("target")
                if not isinstance(target, list) or not target:
                    return False
                if not all(
                    (isinstance(part, str) and bool(part))
                    or (
                        isinstance(part, list)
                        and bool(part)
                        and all(isinstance(item, str) and bool(item) for item in part)
                    )
                    for part in target
                ):
                    return False
                # Axe uses a selector path; a simple selector identifies only a
                # one-part path, not a matching leaf inside another frame/shadow root.
                if not matching_rule or target != [selector]:
                    continue
                if category != "passes":
                    return False
                passed = True
    return passed


# Standard accessible palette candidates spanning dark to light tones
DEFAULT_PALETTE = [
    "#000000",
    "#111827",
    "#1f2937",
    "#374151",
    "#4b5563",
    "#0369a1",
    "#1d4ed8",
    "#1e40af",
    "#15803d",
    "#166534",
    "#b91c1c",
    "#991b1b",
    "#6b21a8",
    "#581c87",
    "#f8fafc",
    "#f1f5f9",
    "#e2e8f0",
    "#ffffff",
]

# Keep public compatibility exports, using the single unrounded implementation.


def passing_colors(
    bg: str | tuple[int, int, int],
    min_ratio: float = 4.5,
    candidate_palette: list[str] | None = None,
) -> list[str]:
    """Return candidates from the palette that meet or exceed the contrast ratio."""
    palette = candidate_palette or DEFAULT_PALETTE
    bg_rgb = bg if isinstance(bg, tuple) else parse_color(bg)
    if bg_rgb is None:
        return palette[:3]

    passing = [color for color in palette if contrast_ratio(color, bg_rgb) >= min_ratio]
    return passing or ["#000000" if relative_luminance(bg_rgb) > 0.5 else "#ffffff"]


FIX_PROMPT_TEMPLATE = """Framework: {framework_guess}   (infer from class names, e.g. svelte-xxxx)
Failing element HTML: {html}
Rule: {rule}  Context: {ancestor_chain}

Write the smallest change that fixes the issue for THIS element.
For contrast, choose ONLY from these precomputed passing colors: {candidates}.
Do not use placeholders or generic advice.

Return ONLY JSON matching the schema."""


def propose_fix(
    caller: AICallWrapper,
    html: str,
    rule: str,
    ancestor_chain: list[str] | None = None,
    framework_guess: str = "HTML/CSS",
    bg_color: str | None = None,
    min_ratio: float = 4.5,
) -> ValidatedFixSuggestion:
    """Generate a fix proposal tailored to the framework and element context."""
    chain = ancestor_chain or []
    candidates = (
        passing_colors(bg_color, min_ratio=min_ratio)
        if bg_color and "contrast" in rule.lower()
        else ["(N/A - non-contrast rule)"]
    )

    user_text = FIX_PROMPT_TEMPLATE.format(
        framework_guess=framework_guess,
        html=html,
        rule=rule,
        ancestor_chain=json.dumps(chain),
        candidates=json.dumps(candidates),
    )

    system_instruction = (
        "You are an accessibility remediation engineer. Propose the exact, smallest code "
        "patch that resolves this WCAG defect. Provide an executable JavaScript patch that "
        "can be applied via page.evaluate(js_patch) in Playwright to re-test the live DOM."
    )

    call_res = caller.ask(
        system=system_instruction,
        user_text=user_text,
        schema_cls=ValidatedFixSuggestion,
        prompt_version="fix-loop-v1",
        task_name="propose_fix",
    )
    return call_res.data


def validate_fix(
    page: Page,
    url: str,
    selector: str,
    rule: str,
    ai_fix: ValidatedFixSuggestion,
    *,
    axe_runner: Any = None,
) -> ValidatedFixSuggestion:
    """Apply the JS patch to the live DOM and re-scan to verify that the violation cleared.

    Returns the fix object updated with verification_status:
    'verified_by_rescan' if verified, 'unverified' otherwise.
    """
    if not ai_fix.js_patch or not selector:
        return ai_fix.model_copy(update={"verification_status": "unverified"})

    try:
        if page.url != url:
            page.goto(url, wait_until="domcontentloaded", timeout=15000)

        # Apply patch to the live DOM
        page.evaluate(ai_fix.js_patch)

        # Re-run rule validation
        if rule == "focus-not-obscured":
            still_failing = _focus_target_is_obscured(page, selector)
        elif axe_runner is not None:
            results = axe_runner(page, rules=[rule])
            still_failing = not _axe_rule_target_passed(results, rule, selector)
        else:
            # Without a deterministic retest, never claim the proposed change passed.
            still_failing = True

        status = "verified_by_rescan" if not still_failing else "unverified"
        return ai_fix.model_copy(update={"verification_status": status})
    except Exception as exc:
        LOGGER.warning("Fix validation encountered error: %s", exc)
        return ai_fix.model_copy(update={"verification_status": "unverified"})
