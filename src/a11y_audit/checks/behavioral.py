"""Browser-emulation checks for layout and presentation behavior."""

from typing import Any

from ._common import persist_result
from .rules import REFLOW, RESIZE_TEXT, TEXT_SPACING
from .visual import VISUAL_HELPERS_JS


def _overflow(page: Any) -> bool:
    return bool(page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1"))


def _find_overflowing_element(page: Any) -> dict[str, Any] | None:
    """Find visible DOM elements causing horizontal overflow at 320px, ignoring hidden honeypots."""
    return page.evaluate(
        "() => {" + VISUAL_HELPERS_JS + """
          const winW = window.innerWidth || 320;
          const all = document.querySelectorAll('*');
          let worst = null;
          let maxDiff = 0;

          const isVisuallyRendered = (el) => {
            if (isVisuallyHidden(el)) return false;
            if (!el || el.nodeType !== 1) return false;
            if (el.closest('[inert]') || el.closest('[aria-hidden="true"]')) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
            if (parseFloat(style.opacity || '1') === 0) return false;

            // Honeypots and off-screen / clipped screen-reader utilities
            const isAutoClip = !style.clip || style.clip === 'auto' || style.clip.includes('auto');
            if (!isAutoClip) {
              return false;
            }
            if (style.clipPath && style.clipPath !== 'none') {
              if (style.clipPath.includes('inset(50%)') || style.clipPath.includes('circle(0')) {
                return false;
              }
            }
            if (el.classList && (
              el.classList.contains('visually-hidden') ||
              el.classList.contains('sr-only') ||
              el.classList.contains('screen-reader-text') ||
              el.classList.contains('hidden-honeypot')
            )) return false;

            const rect = el.getBoundingClientRect();
            if (rect.width <= 0 || rect.height <= 0) return false;
            // Off-screen positioning
            if (rect.right < 0 || rect.bottom < 0 || rect.left < -50 || rect.top < -50) {
              return false;
            }
            return true;
          };

          const is2DException = (el) => {
            const tag = el.tagName.toLowerCase();
            const role = el.getAttribute('role') || '';
            if (tag === 'table' || el.closest('table') || role === 'grid' || role === 'table') {
              return true;
            }
            if (tag === 'pre' || tag === 'code' || el.closest('pre')) return true;
            if (['svg', 'canvas', 'map', 'video', 'iframe'].includes(tag)) {
              return true;
            }
            return false;
          };

          for (const el of all) {
            if (el === document.documentElement || el === document.body) continue;
            if (!isVisuallyRendered(el)) continue;

            const rect = el.getBoundingClientRect();
            // Visible elements must start within or near the viewport
            if (rect.left > winW + 50) continue;

            const diff = Math.max(rect.right - winW, (el.scrollWidth || 0) - winW);
            if (diff > 1 && diff > maxDiff) {
              maxDiff = diff;
              let sel = '';
              if (el.id) {
                sel = '#' + CSS.escape(el.id);
              } else if (el.className && typeof el.className === 'string') {
                const parts = el.className.trim().split(/\\s+/);
                const c = parts.filter(x => !x.includes(':') && !x.includes('/')).join('.');
                if (c) sel = el.tagName.toLowerCase() + '.' + c;
              }
              if (!sel) {
                sel = el.tagName.toLowerCase();
              }
              const style = window.getComputedStyle(el);
              worst = {
                selector: sel,
                tag: el.tagName.toLowerCase(),
                html: el.outerHTML.slice(0, 400),
                width: Math.round(rect.width),
                scrollWidth: el.scrollWidth,
                right: Math.round(rect.right),
                overflowAmount: Math.round(diff),
                is2DException: is2DException(el),
                computed_styles: {
                  overflowX: style.overflowX,
                  display: style.display,
                  maxWidth: style.maxWidth,
                  width: style.width,
                  boxSizing: style.boxSizing
                }
              };
            }
          }
          return worst;
        }"""
    )


def check_reflow(page: Any, conn: Any = None, page_id: int | None = None) -> list[dict[str, Any]]:
    """Check for horizontal overflow at the WCAG reflow width (320px) on visible content."""
    viewport = page.viewport_size
    v_height = viewport["height"] if viewport else 800
    page.set_viewport_size({"width": 320, "height": v_height})

    doc_metrics: dict[str, Any] = {}
    worst_element: dict[str, Any] | None = None
    try:
        doc_metrics = page.evaluate(
            """() => {
              const root = document.documentElement;
              const winW = window.innerWidth || 320;
              const scrollW = root.scrollWidth;
              return {
                viewport_width: winW,
                scroll_width: scrollW,
                overflow_px: Math.max(0, scrollW - winW)
              };
            }"""
        ) or {"viewport_width": 320, "scroll_width": 320, "overflow_px": 0}

        doc_overflow = doc_metrics.get("overflow_px", 0) > 1
        if doc_overflow:
            worst_element = _find_overflowing_element(page)
    finally:
        if viewport:
            page.set_viewport_size(viewport)

    scroll_w = doc_metrics.get("scroll_width", 320)
    overflow_px = doc_metrics.get("overflow_px", 0)

    # 1. No document overflow
    if not doc_overflow or overflow_px <= 1:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=REFLOW,
                criterion="1.4.10",
                result="PASS",
                detail={
                    "title": "Reflow passed",
                    "description": (
                        "Page reflows within 320px viewport without horizontal scrolling."
                    ),
                    "viewport_width": 320,
                    "viewport_height": v_height,
                    "scroll_width": scroll_w,
                    "overflow_amount_px": 0,
                },
            )
        ]

    # 2. Document overflows, but no visible element caused it (e.g. off-screen honeypot)
    if not worst_element:
        return [
            persist_result(
                conn,
                page_id,
                rule_id=REFLOW,
                criterion="1.4.10",
                result="NEEDS_REVIEW",
                detail={
                    "title": "Document horizontal overflow requires manual review",
                    "description": (
                        f"Document scroll width ({scroll_w}px) exceeds 320px viewport "
                        f"by {overflow_px}px, but no visible content element causing the "
                        "overflow could be identified. Potential off-screen layout or "
                        "honeypot requires human confirmation."
                    ),
                    "viewport_width": 320,
                    "viewport_height": v_height,
                    "scroll_width": scroll_w,
                    "overflow_amount_px": overflow_px,
                    "human_check": (
                        "Inspect page at 320px width to verify if horizontal scroll is visible."
                    ),
                },
            )
        ]

    # 3. Permitted two-dimensional content exception
    if worst_element.get("is2DException"):
        sel = worst_element.get("selector") or "table"
        return [
            persist_result(
                conn,
                page_id,
                rule_id=REFLOW,
                criterion="1.4.10",
                result="NEEDS_REVIEW",
                selector=sel,
                dom_snippet=worst_element.get("html", ""),
                detail={
                    "title": f"Reflow 2D content exception requires review: '{sel}'",
                    "description": (
                        f"Element '{sel}' overflows 320px viewport, "
                        "but belongs to a permitted two-dimensional content exception "
                        "(e.g. data table, code block, map, diagram, or video)."
                    ),
                    "element": sel,
                    "is_2d_exception": True,
                    "viewport_width": 320,
                    "viewport_height": v_height,
                    "scroll_width": scroll_w,
                    "overflow_amount_px": worst_element.get("overflowAmount", overflow_px),
                    "computed_styles": worst_element.get("computed_styles", {}),
                    "human_check": (
                        "Confirm whether 2D layout exception is essential for comprehension."
                    ),
                },
            )
        ]

    # 4. Genuine visible horizontal overflow violation
    target_selector = worst_element.get("selector") or ".container"
    target_html = worst_element.get("html") or f"<div class='{target_selector}'>...</div>"
    w_px = worst_element.get("width", 320)
    ov_px = worst_element.get("overflowAmount", overflow_px)
    comp_styles = worst_element.get("computed_styles", {})

    return [
        persist_result(
            conn,
            page_id,
            rule_id=REFLOW,
            criterion="1.4.10",
            result="FAIL",
            selector=target_selector,
            dom_snippet=target_html,
            detail={
                "title": f"Horizontal overflow at 320 CSS pixels on '{target_selector}'",
                "description": (
                    f"Visible element '{target_selector}' extends beyond the 320px viewport "
                    f"(width: {w_px}px, overflow: {ov_px}px), forcing horizontal scroll."
                ),
                "element": target_selector,
                "viewport_width": 320,
                "viewport_height": v_height,
                "scroll_width": scroll_w,
                "overflow_amount_px": ov_px,
                "width_px": w_px,
                "computed_styles": comp_styles,
                "reproduction_steps": (
                    "1. Resize browser viewport to 320 CSS pixels wide (400% zoom).\n"
                    f"2. Inspect visible element '{target_selector}' and note horizontal scrollbar."
                ),
                "expected_condition": (
                    "Content reflows vertically without requiring horizontal scroll (WCAG 1.4.10)."
                ),
                "observed_condition": (
                    f"Horizontal scroll required: '{target_selector}' overflows by {ov_px}px."
                ),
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
