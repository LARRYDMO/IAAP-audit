"""Browser-emulation checks for layout and presentation behavior."""

from typing import Any

from ._common import persist_result
from .rules import REFLOW, RESIZE_TEXT, TEXT_SPACING


def _overflow(page: Any) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1"))


def check_reflow(page: Any, conn: Any = None, page_id: int | None = None) -> list[dict[str, Any]]:
    """Check for horizontal overflow at the WCAG reflow width."""
    viewport = page.viewport_size
    page.set_viewport_size({"width": 320, "height": viewport["height"] if viewport else 800})
    try:
        failed = _overflow(page)
    finally:
        if viewport:
            page.set_viewport_size(viewport)
    return [
        persist_result(
            conn,
            page_id,
            rule_id=REFLOW,
            criterion="1.4.10",
            result="FAIL" if failed else "PASS",
            detail={
                "title": "Horizontal overflow at 320 CSS pixels" if failed else "Reflow passed"
            },
        )
    ]


def check_resize_text(
    page: Any, conn: Any = None, page_id: int | None = None
) -> list[dict[str, Any]]:
    """Check whether 200% text scaling creates horizontal overflow."""
    page.evaluate("() => { document.documentElement.style.zoom = '2'; }")
    try:
        failed = _overflow(page)
    finally:
        page.evaluate("() => { document.documentElement.style.zoom = ''; }")
    return [
        persist_result(
            conn,
            page_id,
            rule_id=RESIZE_TEXT,
            criterion="1.4.4",
            result="FAIL" if failed else "PASS",
            detail={
                "title": "Content overflows at 200% text scale" if failed else "Resize text passed"
            },
        )
    ]


def check_text_spacing(
    page: Any, conn: Any = None, page_id: int | None = None
) -> list[dict[str, Any]]:
    """Apply WCAG text-spacing overrides and detect overflow."""
    page.add_style_tag(
        content="""
      *, *::before, *::after {
        line-height: 1.5 !important; letter-spacing: .12em !important;
        word-spacing: .16em !important;
      }
    """
    )
    failed = _overflow(page)
    return [
        persist_result(
            conn,
            page_id,
            rule_id=TEXT_SPACING,
            criterion="1.4.12",
            result="FAIL" if failed else "PASS",
            detail={
                "title": "Text is clipped or overflows with WCAG spacing"
                if failed
                else "Text spacing passed"
            },
        )
    ]


def check_presentation(
    page: Any, conn: Any = None, page_id: int | None = None
) -> list[dict[str, Any]]:
    """Run measurable presentation checks; leave platform-specific checks manual."""
    results = check_reflow(page, conn, page_id)
    results.extend(check_resize_text(page, conn, page_id))
    results.extend(check_text_spacing(page, conn, page_id))
    return results
