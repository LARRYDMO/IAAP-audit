"""Keyboard navigation and WCAG 2.4.11 focus checks."""

from typing import Any

from ._common import persist_result
from .rules import FOCUS_NOT_OBSCURED, FOCUS_VISIBLE, KEYBOARD_REACHABLE, KEYBOARD_TRAP

FOCUSABLE_SCRIPT = """() => [...document.querySelectorAll(
  'a[href],button,input,select,textarea,[contenteditable="true"],[tabindex]:not([tabindex="-1"])'
)].filter((element) => {
  const style = getComputedStyle(element);
  return style.display !== 'none' && style.visibility !== 'hidden' &&
    !element.disabled && element.getClientRects().length > 0;
}).map((element, index) => ({
  index,
  selector: element.id ? `#${CSS.escape(element.id)}` :
    `${element.tagName.toLowerCase()}:nth-of-type(${index + 1})`,
  text: (element.innerText || element.getAttribute('aria-label') || '').trim().slice(0, 120)
}))"""


def _focus_state(page: Any) -> dict[str, Any]:
    """Read focus visibility and sticky-overlap geometry from the active element."""
    return page.evaluate(
        """() => {
          const element = document.activeElement;
          if (!element || element === document.body) {
            return {selector: '', visible: false, obscured: false};
          }
          const rect = element.getBoundingClientRect();
          const style = getComputedStyle(element);
          const outline = style.outlineStyle !== 'none' && style.outlineWidth !== '0px';
          const boxShadow = style.boxShadow !== 'none';
          const border = style.borderStyle !== 'none' && style.borderWidth !== '0px';
          const visible = outline || boxShadow || border;
          const obscured = [...document.querySelectorAll('*')].some((other) => {
            const otherStyle = getComputedStyle(other);
            if (!['fixed', 'sticky'].includes(otherStyle.position) ||
                other === element) return false;
            const otherRect = other.getBoundingClientRect();
            return otherRect.left < rect.right && otherRect.right > rect.left &&
              otherRect.top < rect.bottom && otherRect.bottom > rect.top &&
              otherStyle.display !== 'none' && otherStyle.visibility !== 'hidden';
          });
          return {selector: element.id ? `#${CSS.escape(element.id)}` :
            element.tagName.toLowerCase(),
            visible, obscured};
        }"""
    )


def check_keyboard(page: Any, conn: Any = None, page_id: int | None = None) -> list[dict[str, Any]]:
    """Tab through a page and detect traps, unreachable controls, focus, and obscuring."""
    expected = page.evaluate(FOCUSABLE_SCRIPT)
    seen: list[str] = []
    focus_states: list[dict[str, Any]] = []
    for _ in range(len(expected) + 2):
        page.keyboard.press("Tab")
        state = _focus_state(page)
        if not state["selector"]:
            continue
        seen.append(state["selector"])
        focus_states.append(state)

    results: list[dict[str, Any]] = []
    missing = [item["selector"] for item in expected if item["selector"] not in seen]
    if missing:
        results.append(persist_result(
            conn, page_id, rule_id=KEYBOARD_REACHABLE, result="FAIL",
            criterion="2.1.1",
            detail={"title": "Keyboard unreachable controls", "elements": missing},
        ))
    else:
        results.append(persist_result(
            conn, page_id, rule_id=KEYBOARD_REACHABLE, result="PASS",
            criterion="2.1.1", detail={"title": "Keyboard reachability passed"},
        ))

    trap = len(seen) >= 2 and seen[-1] == seen[-2]
    results.append(persist_result(
        conn, page_id, rule_id=KEYBOARD_TRAP, result="FAIL" if trap else "PASS",
        criterion="2.1.2",
        detail={
            "title": "Keyboard trap detected" if trap else "No keyboard trap detected",
            "focus_order": seen,
        },
    ))

    invisible = [state["selector"] for state in focus_states if not state["visible"]]
    results.append(persist_result(
        conn, page_id, rule_id=FOCUS_VISIBLE, result="FAIL" if invisible else "PASS",
        criterion="2.4.7",
        detail={"title": "Missing visible focus indicator", "elements": invisible},
    ))

    obscured = [state["selector"] for state in focus_states if state["obscured"]]
    results.append(persist_result(
        conn, page_id, rule_id=FOCUS_NOT_OBSCURED, result="FAIL" if obscured else "PASS",
        criterion="2.4.11",
        detail={
            "title": "Focus is obscured" if obscured else "Focus is not obscured",
            "elements": obscured,
        },
    ))
    return results
