"""WCAG 2.2 color contrast calculations and hue-preserving color solvers."""

from __future__ import annotations

import colorsys
import math
import re
from collections.abc import Mapping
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

    # Accept only complete opaque CSS values. A partial match could turn an
    # invalid/translucent observation into a fabricated opaque measurement.
    if val.startswith("#"):
        hex_digits = val[1:]
        if not re.fullmatch(r"[0-9a-f]+", hex_digits):
            return None
        if len(hex_digits) == 4:
            if hex_digits[3] != "f":
                return None
            hex_digits = hex_digits[:3]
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

    rgb_match = re.fullmatch(
        r"(rgb|rgba)\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)"
        r"(?:\s*,\s*([0-9.]+%?))?\s*\)", val,
    )
    if rgb_match:
        alpha = rgb_match.group(5)
        if rgb_match.group(1) == "rgba" and alpha is None:
            return None
        if alpha is not None:
            try:
                if float(alpha.rstrip("%")) != (100 if alpha.endswith("%") else 1):
                    return None
            except ValueError:
                return None
        rgb = (
            int(rgb_match.group(2)),
            int(rgb_match.group(3)),
            int(rgb_match.group(4)),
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


def format_contrast_ratio(value: float | None) -> str:
    """Display a contrast ratio without rounding a failure up to a passing threshold."""
    if value is None or not 1 <= value <= 21:
        return "Not recorded"
    return f"{math.floor(value * 1000) / 1000:.3f}:1"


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
    if (not math.isfinite(min_ratio) or not math.isfinite(safety_margin)
            or not 1 <= min_ratio <= 21):
        return None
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
    candidates: list[tuple[int, int, int]] = []
    # Test both directions. A medium background can allow a darker foreground
    # even when its luminance is below 0.5; choosing only white would miss it.
    if contrast_ratio((0, 0, 0), bg_rgb) >= min_ratio:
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
        candidates.append(best_rgb)
    if contrast_ratio((255, 255, 255), bg_rgb) >= min_ratio:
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
        candidates.append(best_rgb)
    if not candidates:
        return None
    best_rgb = min(candidates, key=lambda rgb: (
        abs(colorsys.rgb_to_hls(*(c / 255 for c in rgb))[1] - l_orig),
        sum((old - new) ** 2 for old, new in zip(fg_rgb, rgb, strict=True)),
        rgb,
    ))
    # Thresholds are checked against the actual 8-bit output, never a rounded
    # display ratio or the continuous HLS value used during search.
    achieved = contrast_ratio(best_rgb, bg_rgb)
    if achieved < min_ratio:
        return None
    hex_res = f"#{best_rgb[0]:02X}{best_rgb[1]:02X}{best_rgb[2]:02X}"
    return hex_res, achieved


def _recorded_text_scale(detail: Mapping[str, Any]) -> tuple[bool, str]:
    """Resolve large text only from recorded classification or complete font facts."""
    classification = str(detail.get("text_classification") or "").lower()
    if classification in {"normal text", "large text"}:
        return classification == "large text", "recorded_text_classification"
    if isinstance(detail.get("is_large_text"), bool):
        return detail["is_large_text"], "recorded_large_text_flag"
    size = str(detail.get("font_size") or detail.get("fontSize") or "").strip().lower()
    weight = str(detail.get("font_weight") or detail.get("fontWeight") or "").strip().lower()
    measured_size = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(px|pt)", size)
    axe_size = re.fullmatch(
        r"[0-9]+(?:\.[0-9]+)?pt\s*\(([0-9]+(?:\.[0-9]+)?)px\)", size,
    )
    pixels = None
    if measured_size:
        pixels = float(measured_size.group(1))
        if measured_size.group(2) == "pt":
            # Keep the 14pt bold boundary equal to 56/3px without rounding a
            # smaller font up or pre-rounding the 4/3 conversion factor.
            pixels = pixels * 4 / 3
    elif axe_size:
        pixels = float(axe_size.group(1))
    if weight in {"normal", "bold"}:
        numeric_weight = 400 if weight == "normal" else 700
    elif re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", weight):
        numeric_weight = float(weight)
    else:
        numeric_weight = math.nan
    if (pixels is not None and math.isfinite(pixels) and pixels > 0
            and math.isfinite(numeric_weight) and 1 <= numeric_weight <= 1000):
        large = pixels >= 24 or (pixels >= 56 / 3 and numeric_weight >= 700)
        return large, "recorded_font_size_and_weight"
    return False, "conservative_normal_text_unknown_size"


def contrast_threshold_basis(detail: Mapping[str, Any]) -> str:
    """Explain the measured or conservative text-size basis used for a threshold."""
    return _recorded_text_scale(detail)[1]


def contrast_requirement(rule_id: str, detail: Mapping[str, Any]) -> float:
    """Resolve the rule threshold; a legacy AA ratio never proves large AAA text."""
    if rule_id == "non-text-contrast":
        return 3.0
    large, _ = _recorded_text_scale(detail)
    return (4.5 if large else 7.0) if rule_id == "color-contrast-enhanced" else (
        3.0 if large else 4.5)


def hit_test_samples_complete(hit: Any) -> bool:
    """Accept the legacy nine-point grid or the bounded per-client-rectangle grid."""
    if not isinstance(hit, Mapping) or type(hit.get("sampled")) is not int:
        return False
    if not any(key in hit for key in ("geometry", "client_rect_count", "samples_per_rect")):
        return hit["sampled"] == 9
    count = hit.get("client_rect_count")
    return (hit.get("geometry") == "client_rects" and type(count) is int
            and 1 <= count <= 64 and type(hit.get("samples_per_rect")) is int
            and hit["samples_per_rect"] == 9 and hit["sampled"] == 9 * count
            and not hit.get("limitation"))


def contrast_color_proposal(
    rule_id: str, selector: str, detail: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Describe a measured, opaque text-color proposal; never claim source repair.

    The public helper allows reports and UI to display deterministic facts rather
    than parsing prose or accepting model-generated colors/measurements.
    """
    rule = rule_id.strip().lower()
    if rule not in {"color-contrast", "contextual-contrast", "color-contrast-enhanced"}:
        return None
    target = str(detail.get("remediation_selector") or selector or "").strip()
    observed_selector = str(detail.get("selector") or "").strip()
    hit = detail.get("hit_test") or {}
    capture = detail.get("screenshot_capture") or {}
    if (not target or "data-a11y-" in target or detail.get("selector_supported") is False
            or (observed_selector and observed_selector != target
                and not detail.get("remediation_selector"))
            or detail.get("selector_match_count") != 1 or detail.get("visible") is not True
            or detail.get("fix_eligible") is not True or detail.get("background_kind") != "SOLID"
            or not isinstance(hit, Mapping) or not isinstance(capture, Mapping)
            or not hit_test_samples_complete(hit) or hit.get("blocked", 0)
            or hit.get("outside_viewport", 0) or capture.get("blocked_samples", 0)
            or detail.get("measurement_limitation")):
        return None
    fg, bg = parse_color(detail.get("fg_color")), parse_color(detail.get("bg_color"))
    if fg is None or bg is None:
        return None
    required = contrast_requirement(rule, detail)
    observed = contrast_ratio(fg, bg)
    if observed >= required:
        return None
    try:
        margin = float(detail.get("contrast_safety_margin", 0.5))
    except (TypeError, ValueError):
        margin = 0.5
    if not math.isfinite(margin):
        margin = 0.5
    margin = max(0.0, margin)
    fg_hex, bg_hex = (f"#{c[0]:02X}{c[1]:02X}{c[2]:02X}" for c in (fg, bg))
    solved = solve_hue_preserving_contrast(fg_hex, bg_hex, required, margin)
    # A discretionary margin must not hide a color meeting the actual rule.
    if solved is None and margin:
        solved = solve_hue_preserving_contrast(fg_hex, bg_hex, required)
    if solved is None:
        return None
    proposed, achieved = solved
    return {
        "kind": "text_color", "rule_id": rule, "selector": target,
        "property": "color", "current_foreground": fg_hex, "current_background": bg_hex,
        "proposed_foreground": proposed, "observed_ratio": observed,
        "required_ratio": required, "achieved_ratio": achieved,
        "threshold_basis": contrast_threshold_basis(detail),
        "requested_safety_margin": margin, "achieved_safety_margin": achieved - required,
        "safety_margin_met": achieved >= required + margin,
        "calculation": "WCAG sRGB relative luminance; final 8-bit color",
        "verification_status": "UNVERIFIED", "source_applied": False,
    }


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
