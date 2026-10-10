"""WCAG 2.5.8 target-size check."""

from typing import Any

from ._common import persist_result
from .rules import TARGET_SIZE

TARGET_SCRIPT = """() => {
  const selector = 'a[href],button,input,select,textarea,[role="button"],' +
    '[role="link"],[tabindex]:not([tabindex="-1"])';
  const targets = [...document.querySelectorAll(selector)]
    .filter((element) => {
      const style = getComputedStyle(element);
      return style.display !== 'none' && style.visibility !== 'hidden' &&
        element.getClientRects().length > 0;
    })
    .map((element, index) => {
      const rect = element.getBoundingClientRect();
      const fallback = `${element.tagName.toLowerCase()}:nth-of-type(${index + 1})`;
      return {
        index,
        selector: element.id ? `#${CSS.escape(element.id)}` : fallback,
        tag: element.tagName.toLowerCase(),
        text: (element.innerText || '').trim().slice(0, 120),
        rect: {left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom,
          width: rect.width, height: rect.height}
      };
    });
  const overlaps = (a, b) => a.left < b.right && a.right > b.left &&
    a.top < b.bottom && a.bottom > b.top;
  return targets.map((target) => {
    const horizontal = Math.max(0, (24 - target.rect.width) / 2);
    const vertical = Math.max(0, (24 - target.rect.height) / 2);
    const expanded = {left: target.rect.left - horizontal,
      right: target.rect.right + horizontal,
      top: target.rect.top - vertical,
      bottom: target.rect.bottom + vertical};
    const spacingException = target.rect.width < 24 || target.rect.height < 24
      ? targets.filter((other) => other.index !== target.index)
        .every((other) => !overlaps(expanded, other.rect))
      : false;
    return {...target, spacingException};
  });
}"""


def check_target_size(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check pointer targets against 24x24 CSS pixels and spacing exception."""
    targets = page.evaluate(TARGET_SCRIPT)
    if not targets:
        return [persist_result(
            conn, page_id, rule_id=TARGET_SIZE, result="NOT_APPLICABLE",
            detail={"title": "Target Size", "description": "No pointer targets found."},
            criterion="2.5.8",
        )]
    results = []
    for target in targets:
        too_small = target["rect"]["width"] < 24 or target["rect"]["height"] < 24
        state = "PASS" if not too_small or target["spacingException"] else "FAIL"
        results.append(
            persist_result(
                conn, page_id, rule_id=TARGET_SIZE, result=state, selector=target["selector"],
                criterion="2.5.8",
                detail={
                    "title": "Target Size",
                    "description": "Pointer target is smaller than 24 by 24 CSS pixels.",
                    "recommendation": "Increase the target or provide sufficient spacing.",
                    "target": target,
                },
            )
        )
    return results
