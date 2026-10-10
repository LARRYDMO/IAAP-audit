"""Contextual contrast checks not reliably decidable by axe-core."""

from typing import Any

from ._common import persist_result
from .rules import CONTEXTUAL_CONTRAST

CONTEXT_SCRIPT = """() => [...document.querySelectorAll('body *')].filter((element) => {
  const style = getComputedStyle(element);
  return (element.textContent || '').trim() && (
    style.backgroundImage !== 'none' ||
    /gradient\\(/i.test(style.backgroundImage)
  );
}).map((element) => ({
  selector: element.id ? `#${CSS.escape(element.id)}` : element.tagName.toLowerCase(),
  backgroundImage: getComputedStyle(element).backgroundImage,
  text: (element.textContent || '').trim().slice(0, 160)
}))"""


def check_contextual_contrast(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Mark text over images or gradients inconclusive for human/AI review."""
    candidates = page.evaluate(CONTEXT_SCRIPT)
    if not candidates:
        return [persist_result(
            conn, page_id, rule_id=CONTEXTUAL_CONTRAST, result="PASS",
            criterion="1.4.3", detail={"title": "No contextual contrast candidates"},
        )]
    return [
        persist_result(
            conn, page_id, rule_id=CONTEXTUAL_CONTRAST, result="INCONCLUSIVE",
            selector=candidate["selector"], criterion="1.4.3",
            detail={
                "title": "Contrast requires contextual review",
                "description": "Text is rendered over an image or gradient.",
                "candidate": candidate,
            },
        )
        for candidate in candidates
    ]
