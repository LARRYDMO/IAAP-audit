"""WCAG 2.2 color contrast calculations and hue-preserving color solvers."""

from __future__ import annotations

import colorsys
import re
from typing import Any

NAMED_COLORS: dict[str, tuple[int, int, int]] = {
    "white": (255, 255, 255),
    "black": (0, 0, 0),
    "red": (255, 0, 0),
    "blue": (0, 0, 255),
    "green": (0, 128, 0),
    "yellow": (255, 255, 0),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "darkgray": (169, 169, 169),
    "darkgrey": (169, 169, 169),
    "lightgray": (211, 211, 211),
    "lightgrey": (211, 211, 211),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "purple": (128, 0, 128),
    "silver": (192, 192, 192),
}


def parse_color(color_str: Any) -> tuple[int, int, int] | None:
    """Parse a CSS hex, rgb/rgba, or named color into RGB integer values."""
    if not color_str:
        return None
    val = str(color_str).strip().lower()

    if val in NAMED_COLORS:
        return NAMED_COLORS[val]

    # Hex match #rgb or #rrggbb or #rrggbbaa
    if val.startswith("#"):
        hex_digits = val.lstrip("#")
        if not re.fullmatch(r"[0-9a-f]+", hex_digits):
            return None
        if len(hex_digits) == 3:
            return (
                int(hex_digits[0] * 2, 16),
                int(hex_digits[1] * 2, 16),
                int(hex_digits[2] * 2, 16),
            )
        if len(hex_digits) == 8 and hex_digits[6:] != "ff":
            return None
        if len(hex_digits) in (6, 8):
            return (
                int(hex_digits[0:2], 16),
                int(hex_digits[2:4], 16),
                int(hex_digits[4:6], 16),
            )

    # rgb / rgba match
    rgb_match = re.search(r"rgba?\s*\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)", val)
    if rgb_match:
        alpha = re.search(r"rgba\([^)]*,\s*([0-9.]+)\s*\)", val)
        if alpha and float(alpha.group(1)) < 1:
            return None
        rgb = (
            int(rgb_match.group(1)),
            int(rgb_match.group(2)),
            int(rgb_match.group(3)),
        )
        return rgb if all(0 <= channel <= 255 for channel in rgb) else None

    return None


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    """Calculate relative luminance using standard WCAG 2.2 formula."""
    normalized = []
    for c in rgb:
        v = c / 255.0
        normalized.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    r, g, b = normalized
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(
    fg: str | tuple[int, int, int],
    bg: str | tuple[int, int, int],
) -> float:
    """Compute the WCAG contrast ratio between foreground and background colors."""
    fg_rgb = fg if isinstance(fg, tuple) else parse_color(fg)
    bg_rgb = bg if isinstance(bg, tuple) else parse_color(bg)

    if fg_rgb is None or bg_rgb is None:
        return 1.0

    l1 = relative_luminance(fg_rgb)
    l2 = relative_luminance(bg_rgb)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def is_gradient_or_image(bg_str: str | None) -> bool:
    """Check if background style indicates an image or gradient."""
    if not bg_str:
        return False
    lower = str(bg_str).lower()
    return any(term in lower for term in ("gradient", "url(", "image", "radial", "linear"))


def solve_hue_preserving_contrast(
    fg_str: str,
    bg_str: str,
    min_ratio: float = 4.5,
    safety_margin: float = 0.0,
) -> tuple[str, float] | None:
    """Compute closest color to foreground preserving hue and saturation that reaches min_ratio.

    Returns (new_hex, achieved_ratio) or None if background is an image/gradient
    or colors cannot be parsed.
    """
    min_ratio += max(0.0, safety_margin)
    if min_ratio > 21 or is_gradient_or_image(bg_str):
        return None

    fg_rgb = parse_color(fg_str)
    bg_rgb = parse_color(bg_str)
    if fg_rgb is None or bg_rgb is None:
        return None

    curr_ratio = contrast_ratio(fg_rgb, bg_rgb)
    if curr_ratio >= min_ratio:
        return f"#{fg_rgb[0]:02X}{fg_rgb[1]:02X}{fg_rgb[2]:02X}", curr_ratio

    # Convert to HLS in [0, 1]
    h, l_orig, s = colorsys.rgb_to_hls(*(c / 255.0 for c in fg_rgb))
    bg_lum = relative_luminance(bg_rgb)

    if bg_lum > 0.5:
        # Light background -> darken foreground
        low, high = 0.0, l_orig
        best_rgb = (0, 0, 0)
        for _ in range(40):
            mid = (low + high) / 2.0
            rgb = tuple(round(c * 255.0) for c in colorsys.hls_to_rgb(h, mid, s))
            ratio = contrast_ratio(rgb, bg_rgb)
            if ratio >= min_ratio:
                best_rgb = rgb
                low = mid  # Try to stay as close to original lightness as possible
            else:
                high = mid
    else:
        # Dark background -> lighten foreground
        low, high = l_orig, 1.0
        best_rgb = (255, 255, 255)
        for _ in range(40):
            mid = (low + high) / 2.0
            rgb = tuple(round(c * 255.0) for c in colorsys.hls_to_rgb(h, mid, s))
            ratio = contrast_ratio(rgb, bg_rgb)
            if ratio >= min_ratio:
                best_rgb = rgb
                high = mid  # Try to stay as close to original lightness as possible
            else:
                low = mid

    achieved = contrast_ratio(best_rgb, bg_rgb)
    if achieved < min_ratio:
        return None
    hex_res = f"#{best_rgb[0]:02X}{best_rgb[1]:02X}{best_rgb[2]:02X}"
    return hex_res, achieved


def find_focus_outline_color(
    el_bg_str: str | None,
    page_bg_str: str | None,
    min_ratio: float = 3.0,
) -> str | None:
    """Find a focus outline color giving >= min_ratio against element and page backgrounds."""
    el_bg = parse_color(el_bg_str)
    page_bg = parse_color(page_bg_str)
    if el_bg is None or page_bg is None:
        return None

    candidates = [
        "#005a9c",
        "#0284c7",
        "#1d4ed8",
        "#0f172a",
        "#ffffff",
        "#f8fafc",
        "#facc15",
        "#e11d48",
    ]

    for cand in candidates:
        cand_rgb = parse_color(cand)
        if cand_rgb is None:
            continue
        r1 = contrast_ratio(cand_rgb, el_bg)
        r2 = contrast_ratio(cand_rgb, page_bg)
        if r1 >= min_ratio and r2 >= min_ratio:
            return cand

    return None
