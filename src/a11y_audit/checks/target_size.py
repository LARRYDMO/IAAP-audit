"""WCAG 2.5.8 target-size check."""

from typing import Any

from ._common import persist_result
from .rules import TARGET_SIZE

TARGET_SCRIPT = """() => {
  const selector = 'a[href],button,input,select,textarea,[role="button"],' +
    '[role="link"],[tabindex]:not([tabindex="-1"])';

  function getStableSelector(el, idx) {
    if (el.id) return `#${CSS.escape(el.id)}`;
    const tag = el.tagName.toLowerCase();
    if (tag === 'a' && el.getAttribute('href')) {
      const href = el.getAttribute('href');
      if (href && href.length < 80) return `a[href="${CSS.escape(href)}"]`;
    }
    if (el.getAttribute('aria-label')) {
      return `${tag}[aria-label="${CSS.escape(el.getAttribute('aria-label'))}"]`;
    }
    if (el.getAttribute('name')) {
      return `${tag}[name="${CSS.escape(el.getAttribute('name'))}"]`;
    }
    const classes = [...el.classList].filter(c => !c.match(/^[a-z0-9_-]{10,}$/i));
    if (classes.length > 0) {
      return `${tag}.${classes.slice(0, 2).map(c => CSS.escape(c)).join('.')}`;
    }
    return `${tag}:nth-of-type(${idx + 1})`;
  }

  const targets = [...document.querySelectorAll(selector)]
    .filter((element) => {
      const style = getComputedStyle(element);
      return style.display !== 'none' && style.visibility !== 'hidden' &&
        element.getClientRects().length > 0;
    })
    .map((element, index) => {
      const rect = element.getBoundingClientRect();
      const style = getComputedStyle(element);
      const isInlineDisplay = style.display === 'inline';
      const textContainer = element.closest('p, article, blockquote, li');
      const isInlineTextTarget = (isInlineDisplay || textContainer !== null) &&
        element.tagName.toLowerCase() === 'a' &&
        element.querySelectorAll('img, svg').length === 0;

      return {
        index,
        selector: getStableSelector(element, index),
        tag: element.tagName.toLowerCase(),
        text: (element.innerText || '').trim().slice(0, 120),
        rect: {
          left: rect.left,
          top: rect.top,
          right: rect.right,
          bottom: rect.bottom,
          width: rect.width,
          height: rect.height
        },
        inlineException: isInlineTextTarget
      };
    });

  const circleIntersectsRect = (cx, cy, r, rect) => {
    const closestX = Math.max(rect.left, Math.min(cx, rect.right));
    const closestY = Math.max(rect.top, Math.min(cy, rect.bottom));
    const dx = cx - closestX;
    const dy = cy - closestY;
    return (dx * dx + dy * dy) < (r * r);
  };

  const circleIntersectsCircle = (c1x, c1y, r1, c2x, c2y, r2) => {
    const dx = c1x - c2x;
    const dy = c1y - c2y;
    return (dx * dx + dy * dy) < ((r1 + r2) * (r1 + r2));
  };

  return targets.map((target) => {
    const isUndersized = target.rect.width < 24 || target.rect.height < 24;
    let spacingException = false;

    if (isUndersized) {
      const cx = target.rect.left + target.rect.width / 2;
      const cy = target.rect.top + target.rect.height / 2;
      const r = 12; // 24px diameter circle

      spacingException = targets.filter((other) => other.index !== target.index).every((other) => {
        const otherUndersized = other.rect.width < 24 || other.rect.height < 24;
        if (otherUndersized) {
          const ocx = other.rect.left + other.rect.width / 2;
          const ocy = other.rect.top + other.rect.height / 2;
          if (circleIntersectsCircle(cx, cy, r, ocx, ocy, 12)) return false;
        }
        return !circleIntersectsRect(cx, cy, r, other.rect);
      });
    }

    return {...target, spacingException};
  });
}"""


def check_target_size(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check pointer targets against 24x24 CSS pixels, spacing exception, and inline exception."""
    targets = page.evaluate(TARGET_SCRIPT)
    if not targets:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=TARGET_SIZE,
                result="NOT_APPLICABLE",
                detail={"title": "Target Size", "description": "No pointer targets found."},
                criterion="2.5.8",
            )
        ]
    results = []
    for target in targets:
        width = round(float(target["rect"]["width"]), 1)
        height = round(float(target["rect"]["height"]), 1)
        spacing = bool(target.get("spacingException", False))
        inline = bool(target.get("inlineException", False))
        too_small = width < 24.0 or height < 24.0

        state = "PASS" if (not too_small or spacing or inline) else "FAIL"
        reason_desc = (
            f"Pointer target size is {width}×{height} CSS px (minimum required: 24×24 CSS px). "
            f"Spacing exception: {spacing}; Inline exception: {inline}."
        )
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=TARGET_SIZE,
                result=state,
                selector=target["selector"],
                criterion="2.5.8",
                detail={
                    "title": "Target Size",
                    "description": reason_desc,
                    "recommendation": (
                        "Increase target size to >=24x24px or provide sufficient spacing."
                    ),
                    "target_measurements": {
                        "width": width,
                        "height": height,
                        "spacing_exception": spacing,
                        "inline_exception": inline,
                    },
                    "target": target,
                },
            )
        )
    return results
