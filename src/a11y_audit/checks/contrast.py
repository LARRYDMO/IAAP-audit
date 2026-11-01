"""Contextual contrast checks with detailed color, ratio, and typography measurements."""

from typing import Any

from ._common import persist_result
from .rules import CONTEXTUAL_CONTRAST

CONTEXT_SCRIPT = """() => {
  const isTransparent = (color) => {
    if (!color || color === 'transparent') return true;
    const match = color.match(
      /rgba?\\(\\s*\\d+\\s*,\\s*\\d+\\s*,\\s*\\d+\\s*,?\\s*([0-9.]*)\\s*\\)/i
    );
    return match && match[1] !== '' && parseFloat(match[1]) === 0;
  };

  const parseRgb = (color) => {
    const match = color.match(/rgba?\\(\\s*(\\d+)\\s*,\\s*(\\d+)\\s*,\\s*(\\d+)/i);
    if (!match) return null;
    return [parseInt(match[1]), parseInt(match[2]), parseInt(match[3])];
  };

  const luminance = (r, g, b) => {
    const a = [r, g, b].map(v => {
      v /= 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return a[0] * 0.2126 + a[1] * 0.7152 + a[2] * 0.0722;
  };

  const contrastRatio = (rgb1, rgb2) => {
    const l1 = luminance(...rgb1);
    const l2 = luminance(...rgb2);
    return parseFloat(((Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)).toFixed(2));
  };

  const parseFontSizePx = (fontSizeStr) => {
    const val = parseFloat(fontSizeStr);
    if (fontSizeStr.endsWith('pt')) return val * 1.3333;
    return val || 16;
  };

  const isBoldWeight = (weightStr) => {
    if (!weightStr) return false;
    if (weightStr === 'bold' || weightStr === 'bolder') return true;
    const num = parseInt(weightStr, 10);
    return !isNaN(num) && num >= 700;
  };

  const candidates = [];
  const textSelector = 'h1, h2, h3, h4, h5, h6, p, a, button, li, span, div';
  const elements = [...document.querySelectorAll(textSelector)];
  for (const el of elements) {
    if (el.children.length > 0 && el.querySelector(textSelector)) continue;
    const text = (el.textContent || '').trim();
    if (!text || text.length < 2) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      continue;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;

    const fontSizePx = parseFontSizePx(style.fontSize);
    const isBold = isBoldWeight(style.fontWeight);
    const isLargeText = (fontSizePx >= 24) || (fontSizePx >= 18.66 && isBold);
    const requiredRatio = isLargeText ? 3.0 : 4.5;
    const textClassification = isLargeText ? 'large text' : 'normal text';

    let measuredRatio = null;
    const fgRgb = parseRgb(style.color);
    if (!isTransparent(style.backgroundColor)) {
      const bgRgb = parseRgb(style.backgroundColor);
      if (fgRgb && bgRgb) {
        measuredRatio = contrastRatio(fgRgb, bgRgb);
        if (measuredRatio >= requiredRatio) continue;
      }
    }

    let parent = el;
    let hasBgImage = false;
    let bgImageSrc = '';
    while (parent && parent !== document.body) {
      const pStyle = getComputedStyle(parent);
      if (pStyle.backgroundImage !== 'none' || /gradient\\(/i.test(pStyle.backgroundImage)) {
        hasBgImage = true;
        bgImageSrc = pStyle.backgroundImage;
        break;
      }
      if (!isTransparent(pStyle.backgroundColor)) break;
      parent = parent.parentElement;
    }

    if (hasBgImage) {
      candidates.push({
        selector: el.id ? `#${CSS.escape(el.id)}` : el.tagName.toLowerCase(),
        text: text.slice(0, 120),
        backgroundImage: bgImageSrc.slice(0, 100),
        fg_color: style.color,
        bg_color: style.backgroundColor || 'image/gradient',
        contrast_ratio: measuredRatio,
        required_ratio: requiredRatio,
        font_size: style.fontSize,
        font_weight: style.fontWeight,
        text_classification: textClassification,
        state: 'default'
      });
    }
  }
  return candidates.slice(0, 5);
}"""


def check_contextual_contrast(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Evaluate text over images or gradients and record detailed contrast typography metrics."""
    candidates = page.evaluate(CONTEXT_SCRIPT)
    if not candidates:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=CONTEXTUAL_CONTRAST,
                result="PASS",
                criterion="1.4.3",
                detail={
                    "title": "No contextual contrast candidates",
                    "description": (
                        "All evaluated text elements have solid background color "
                        "with sufficient contrast."
                    ),
                    "required_ratio": 4.5,
                },
            )
        ]

    results = []
    for candidate in candidates:
        detail = {
            "title": "Contrast requires contextual review",
            "description": (
                "Text is rendered over a background image or gradient; "
                "visual verification required."
            ),
            "candidate": candidate,
            "fg_color": candidate.get("fg_color"),
            "bg_color": candidate.get("bg_color"),
            "contrast_ratio": candidate.get("contrast_ratio"),
            "required_ratio": candidate.get("required_ratio", 4.5),
            "font_size": candidate.get("font_size"),
            "font_weight": candidate.get("font_weight"),
            "text_classification": candidate.get("text_classification", "normal text"),
            "state": candidate.get("state", "default"),
            "expected_condition": (
                f"Contrast ratio >= {candidate.get('required_ratio', 4.5)}:1 "
                f"({candidate.get('text_classification', 'normal text')})"
            ),
            "observed_condition": (
                f"Foreground {candidate.get('fg_color')} rendered over "
                f"{candidate.get('bg_color')}; size {candidate.get('font_size')}, "
                f"weight {candidate.get('font_weight')}"
            ),
        }
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=CONTEXTUAL_CONTRAST,
                result="NEEDS_REVIEW",
                selector=candidate["selector"],
                criterion="1.4.3",
                detail=detail,
            )
        )
    return results
