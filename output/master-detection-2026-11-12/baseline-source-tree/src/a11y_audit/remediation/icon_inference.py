"""Inference of accessible names for icon-only buttons from SVG signatures and context."""

from __future__ import annotations

import re


def infer_icon_button_name(
    dom_snippet: str,
    selector: str = "",
    page_url: str = "",
) -> tuple[str | None, float, str]:
    """Infer candidate accessible name for an icon-only button.

    Returns:
        (candidate_name, confidence, reason)
    """
    snippet = dom_snippet or ""
    sel_lower = selector.lower()
    snip_lower = snippet.lower()

    # (a) Check SVG <title> element
    title_match = re.search(r"<title[^>]*>(.*?)</title>", snippet, re.IGNORECASE | re.DOTALL)
    if title_match:
        cand = title_match.group(1).strip()
        if cand and len(cand) < 60:
            return cand, 0.95, "Inferred from inner SVG <title> element"

    # (b) Known icon path signatures and classes
    # 1. Left arrow / Previous
    is_left_arrow = (
        "15.41 7.41" in snippet
        or "15.41 7.41l14 6" in snip_lower
        or "m15.41" in snip_lower
        or "m14 6l-6 6" in snip_lower
        or "m12 19-7-7 7-7" in snip_lower
        or "m12 19" in snip_lower
        or "m15 19-7-7 7-7" in snip_lower
        or "m15 18l-6-6 6-6" in snip_lower
        or "l-6-6" in snip_lower
        or "l-7-7" in snip_lower
        or any(
            k in snip_lower
            for k in (
                "chevron_left",
                "arrow_back",
                "navigate_before",
                "left-arrow",
                "-left-",
                "btn-prev",
                "arrow-left",
            )
        )
        or any(
            k in sel_lower
            for k in ("prev", "previous", "left-arrow", "chevron-left", "-left-", "left")
        )
    )
    if is_left_arrow:
        return "Previous", 0.90, "Matched left arrow / previous icon signature"

    # 2. Right arrow / Next
    is_right_arrow = (
        "10 6l8.59" in snip_lower
        or "8.59 7.41" in snippet
        or "m10 6l" in snip_lower
        or "m12 5 7 7-7 7" in snip_lower
        or "m12 5" in snip_lower
        or "m9 5 7 7-7 7" in snip_lower
        or "m9 18l6-6-6-6" in snip_lower
        or "l6-6" in snip_lower
        or "l7-7" in snip_lower
        or any(
            k in snip_lower
            for k in (
                "chevron_right",
                "arrow_forward",
                "navigate_next",
                "right-arrow",
                "-right-",
                "btn-next",
                "arrow-right",
            )
        )
        or any(
            k in sel_lower
            for k in ("next", "forward", "right-arrow", "chevron-right", "-right-", "right")
        )
    )
    if is_right_arrow:
        return "Next", 0.90, "Matched right arrow / next icon signature"

    # 3. Close / X
    is_close = (
        "19 6.41" in snippet
        or "m19 6.41" in snip_lower
        or "m6 18l18 6" in snip_lower
        or "m18 6l6 18" in snip_lower
        or "m6 18" in snip_lower
        or "m18 6" in snip_lower
        or any(k in snip_lower for k in ("icon-close", "btn-close", "close-icon", "close-btn"))
        or any(k in sel_lower for k in ("close", "dismiss", "cancel"))
    )
    if is_close:
        return "Close", 0.90, "Matched close / dismiss icon signature"

    # 4. Menu / Hamburger
    is_menu = (
        "m3 18h18" in snip_lower
        or "m3 6h18" in snip_lower
        or "m4 6h16" in snip_lower
        or any(k in snip_lower for k in ("hamburger", "nav-toggle", "navbar-toggler", "menu-icon"))
        or any(k in sel_lower for k in ("menu", "hamburger", "nav-toggle"))
    )
    if is_menu:
        return "Menu", 0.90, "Matched menu / hamburger icon signature"

    # 5. Search / Magnifying glass
    is_search = (
        "15.5 14h-.79" in snip_lower
        or "m15.5 14" in snip_lower
        or any(k in snip_lower for k in ("search-icon", "icon-search", "magnif"))
        or any(k in sel_lower for k in ("search", "magnif"))
    )
    if is_search:
        return "Search", 0.90, "Matched search icon signature"

    # (c) Nearest carousel context
    is_carousel = any(
        k in sel_lower or k in snip_lower
        for k in ("carousel", "slider", "swiper", "splide", "slick")
    )
    if is_carousel:
        if (
            "prev" in sel_lower
            or "left" in sel_lower
            or "prev" in snip_lower
            or ":nth-of-type(1)" in sel_lower
            or ":first-child" in sel_lower
        ):
            return "Previous", 0.85, "Inferred from carousel navigation container (left/previous)"
        if (
            "next" in sel_lower
            or "right" in sel_lower
            or "next" in snip_lower
            or ":nth-of-type(2)" in sel_lower
            or ":last-child" in sel_lower
        ):
            return "Next", 0.85, "Inferred from carousel navigation container (right/next)"

    return None, 0.0, "Unable to infer icon button action"
