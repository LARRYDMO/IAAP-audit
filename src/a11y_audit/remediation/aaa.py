"""Concrete, evidence-aware guidance for implemented AAA probes.

Guidance never manufactures replacement colors, destination names or passing
source edits. The enhanced thresholds are independent of the AA templates.
"""

import math
from collections.abc import Mapping
from typing import Any

from .colors import contrast_color_proposal, contrast_requirement, format_contrast_ratio


def aaa_remediation(
    rule_id: str, selector: str, detail: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Return actionable AAA repair and verification steps, or no AAA override."""
    rule = (rule_id or "").strip().lower()
    target = selector or "the recorded target"
    facts = detail or {}
    after = ""
    proposal = None
    if rule == "color-contrast-enhanced":
        required = contrast_requirement(rule, facts)
        large = required == 4.5
        text_type = "large text" if large else "normal text"
        try:
            measured_ratio = float(facts.get("contrast_ratio"))
        except (ValueError, TypeError):
            measured_ratio = math.nan
        observed = (
            f"Its recorded contrast is {format_contrast_ratio(measured_ratio)}. "
            if math.isfinite(measured_ratio) else ""
        )
        specific = (
            f"Adjust the foreground or background colors of '{target}' until contrast "
            f"reaches at least {required:g}:1 for the recorded {text_type}. {observed}"
            "Preserve the text and test the actual background in each relevant state."
        )
        instructions = (
            "Locate the component owning the recorded selector in source. Measure its "
            "foreground/background pair, choose colors meeting the enhanced threshold, "
            "and test the change in context. Normal text requires 7:1; large text requires "
            "4.5:1. Review incidental-text and logotype exceptions."
        )
        verification = [
            "Re-run color-contrast-enhanced on the affected target and measure "
            f"at least {required:g}:1.",
            "Check hover, focus and responsive states; confirm large-text classification "
            "from actual font size and weight. Do not substitute the lower AA threshold.",
        ]
        proposal = contrast_color_proposal(rule, selector, facts)
        if proposal:
            proposed = proposal["proposed_foreground"]
            background = proposal["current_background"]
            actual_target = proposal["selector"]
            achieved_display = format_contrast_ratio(proposal["achieved_ratio"])
            specific = (
                f"For '{actual_target}', change CSS color from "
                f"{proposal['current_foreground']} to {proposed}; keep background {background}. "
                f"The calculated contrast ratio is {achieved_display}, "
                f"meeting at least {required:g}:1 for the recorded {text_type}. "
                "This is an unverified source suggestion; preserve the text and brand intent."
            )
            after = (
                f"{actual_target} {{\n  color: {proposed}; "
                f"/* {achieved_display} against {background} */\n}}"
            )
            instructions += (
                f" For this measured solid pair, set color: {proposed} on the owning "
                f"component for '{actual_target}', retaining background {background}. "
                "The calculation uses the final 8-bit replacement; it does not verify "
                "the deployed page or unmeasured interaction states."
            )
            if not proposal["safety_margin_met"]:
                specific += (
                    " The requested extra contrast margin is unavailable against this "
                    "unchanged background; the actual WCAG threshold is met."
                )
    elif rule == "target-size-enhanced":
        measured = facts.get("target_measurements") or {}
        dimensions = ""
        if isinstance(measured, Mapping):
            try:
                width, height = float(measured["width"]), float(measured["height"])
                if (math.isfinite(width) and math.isfinite(height)
                        and width >= 0 and height >= 0):
                    dimensions = f"Recorded clickable area: {width:g} by {height:g} CSS pixels. "
            except (KeyError, TypeError, ValueError):
                pass
        specific = (
            dimensions +
            f"Increase the actual clickable area of '{target}' to at least 44 by 44 CSS "
            "pixels, or verify an equivalent-target, inline, unmodified user-agent or "
            "essential-presentation exception. Spacing alone is not an AAA exception."
        )
        instructions = (
            "Adjust the owning component's padding or minimum dimensions so the full "
            "activation area, rather than only its icon, reaches 44px in both dimensions. "
            "If using an equivalent target, verify the same action is available on this "
            "page through a target that meets 44 by 44 CSS pixels."
        )
        verification = [
            "Measure the rendered clickable width and height at each affected viewport; "
            "both must be at least 44 CSS pixels unless a documented exception applies.",
            "Verify equivalent behavior or other claimed exception manually; repeat the "
            "original target-size-enhanced probe. A 24px target or extra spacing "
            "is insufficient alone.",
        ]
    elif rule in {"link-purpose-only", "identical-links-same-purpose"}:
        specific = (
            f"Give the link at '{target}' a destination-specific accessible name. Use the "
            "actual destination page or document title in the visible text or a clearly "
            "available link-description mechanism. Distinguish links with different purposes."
        )
        instructions = (
            "Inspect each recorded destination and choose wording that describes its "
            "actual purpose; do not invent a title from the URL. Replace generic names "
            "such as 'Read more'. Keep visible wording in the accessible name and use "
            "consistent names only when links serve the same purpose."
        )
        verification = [
            "Read the page's links without surrounding paragraph text using a screen "
            "reader link list. Confirm each destination or action is understandable.",
            "Test any descriptive-link mechanism and review the generally-ambiguous "
            "exception. Repeat identical-links-same-purpose and inspect all recorded links.",
        ]
    elif rule == "meta-refresh-no-exceptions":
        specific = (
            f"Remove the automatic refresh or redirect metadata at '{target}'. Provide "
            "a clearly named user-controlled refresh or navigation action instead."
        )
        instructions = (
            "Remove the responsible http-equiv='refresh' meta element from the source "
            "template. Preserve the content and provide a manual refresh or destination "
            "link if needed. Ensure other non-emergency interruptions can be postponed "
            "or suppressed and context changes happen on request or can be turned off."
        )
        verification = [
            "Re-run meta-refresh-no-exceptions and confirm no automatic-refresh metadata remains.",
            "Wait through previously triggering intervals and verify script-driven "
            "interruptions or context changes are user-controlled; the meta probe alone "
            "does not verify every behavior in 2.2.4 or 3.2.5.",
        ]
    else:
        return None
    return {
        "specific": specific, "instructions": instructions, "verification": verification,
        "done_when": " ".join(verification), "after": after, "contrast_proposal": proposal,
    }
