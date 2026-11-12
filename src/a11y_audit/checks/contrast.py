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
    if (!match || /rgba[(]/i.test(color) && parseFloat(color.split(',').pop()) < 1) return null;
    return [parseInt(match[1]), parseInt(match[2]), parseInt(match[3])];
  };

  const luminance = (r, g, b) => {
    const a = [r, g, b].map(v => {
      v /= 255;
      return v <= 0.04045 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    });
    return a[0] * 0.2126 + a[1] * 0.7152 + a[2] * 0.0722;
  };

  const contrastRatio = (rgb1, rgb2) => {
    const l1 = luminance(...rgb1);
    const l2 = luminance(...rgb2);
    return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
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
    if (el.matches(':disabled') || el.closest('button:disabled, fieldset:disabled')) continue;
    const text = [...el.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
      .map(node => node.textContent || '').join(' ').trim();
    if (!text) continue;
    const style = getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') {
      continue;
    }
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) continue;

    const fontSizePx = parseFontSizePx(style.fontSize);
    const isBold = isBoldWeight(style.fontWeight);
    const isLargeText = (fontSizePx >= 24) || (fontSizePx >= 56 / 3 && isBold);
    const requiredRatio = isLargeText ? 3.0 : 4.5;
    const textClassification = isLargeText ? 'large text' : 'normal text';

    let measuredRatio = null;
    const fgRgb = parseRgb(style.color);
    let parent = el;
    let hasBgImage = false;
    let bgImageSrc = '';
    let background = null;
    let unknownReason = fgRgb ? '' : 'Foreground transparency or unsupported color.';
    for (let ancestor = el; ancestor; ancestor = ancestor.parentElement) {
      const ancestorStyle = getComputedStyle(ancestor);
      if (parseFloat(ancestorStyle.opacity) < 1 || ancestorStyle.filter !== 'none' ||
          ancestorStyle.mixBlendMode !== 'normal') {
        unknownReason = 'Opacity, filtering or blending requires rendered pixel measurement.';
      }
    }
    while (parent) {
      const pStyle = getComputedStyle(parent);
      if (parseFloat(pStyle.opacity) < 1 || pStyle.filter !== 'none' ||
          pStyle.mixBlendMode !== 'normal') {
        unknownReason = 'Opacity, filtering or blending requires rendered pixel measurement.';
      }
      if (pStyle.backgroundImage !== 'none' || /gradient\\(/i.test(pStyle.backgroundImage)) {
        hasBgImage = true;
        bgImageSrc = pStyle.backgroundImage;
        break;
      }
      if (!isTransparent(pStyle.backgroundColor)) {
        background = pStyle.backgroundColor;
        if (!parseRgb(background)) unknownReason = 'Translucent or unsupported background.';
        break;
      }
      parent = parent.parentElement;
    }
    if (!background && !hasBgImage) unknownReason = 'No opaque background could be established.';
    if (background && !hasBgImage && !unknownReason && fgRgb) {
      measuredRatio = contrastRatio(fgRgb, parseRgb(background));
      if (measuredRatio >= requiredRatio) continue;
    }
    {
      const index = candidates.length;
      el.setAttribute('data-a11y-contrast-index', String(index));
      candidates.push({
        selector: el.id && document.querySelectorAll(`#${CSS.escape(el.id)}`).length === 1
          ? `#${CSS.escape(el.id)}` : `[data-a11y-contrast-index="${index}"]`,
        html: el.outerHTML,
        text: text.slice(0, 120),
        backgroundImage: bgImageSrc.slice(0, 100),
        fg_color: style.color,
        bg_color: hasBgImage ? 'image/gradient' : background,
        measurement_limitation: unknownReason || (hasBgImage ? 'Image/gradient background.' : ''),
        contrast_ratio: measuredRatio,
        required_ratio: requiredRatio,
        font_size: style.fontSize,
        font_weight: style.fontWeight,
        text_classification: textClassification,
        state: 'default'
      });
    }
  }
  return candidates;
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
                        "No contextual contrast concern was found in the inspected DOM state. "
                        "Other dynamic states and text outside this check require separate testing."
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
                candidate.get("measurement_limitation")
                or "Measured text contrast is below threshold."
            ),
            "candidate": candidate,
            "dom_snippet": candidate.get("html"),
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
                result="FAIL" if candidate.get("contrast_ratio") is not None else "NEEDS_REVIEW",
                selector=candidate["selector"],
                criterion="1.4.3",
                detail=detail,
            )
        )
    return results
