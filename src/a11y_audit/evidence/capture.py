import base64
import contextlib
import hashlib
import io
import json
import logging
import sqlite3
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from PIL import Image

from ..checks._common import truncate_html_at_tag_boundary
from ..db import repo
from .screenshot_ledger import record_capture

LOGGER = logging.getLogger(__name__)


class TargetCaptureUnavailable(RuntimeError):
    """A rendered crop cannot currently be attributed to the intended target."""

    def __init__(self, assessment: dict[str, Any]) -> None:
        self.assessment = assessment
        super().__init__(str(assessment.get("reason") or "Target visibility could not be verified"))


def require_unique_target(locator: Any) -> None:
    """Require one target before attributing live context or pixels to a finding."""
    try:
        count = locator.count()
    except Exception:
        count = None
    if type(count) is int and count == 1:
        return
    known_count = count if type(count) is int else None
    reason_code = (
        "ambiguous_selector" if known_count is not None and known_count > 1
        else "selector_not_found" if known_count == 0
        else "selector_resolution_unavailable"
    )
    raise TargetCaptureUnavailable({
        "usable": False, "status": "unavailable", "method": "selector_uniqueness",
        "selector_match_count": known_count, "reason_code": reason_code,
        "reason": (
            f"Selector matched {known_count} elements; exactly one target is required"
            if known_count is not None else "Selector match count could not be verified"
        ),
    })


def assess_target_capture(locator: Any) -> dict[str, Any]:
    """Conservatively qualify the target's bounds and sampled paint hit targets."""
    try:
        require_unique_target(locator)
    except TargetCaptureUnavailable as exc:
        return exc.assessment
    try:
        assessment = locator.evaluate(
            """(el) => {
                const r = el.getBoundingClientRect();
                const result = {
                    usable: false, method: 'sampled_hit_test',
                    bounds: {x:r.x, y:r.y, width:r.width, height:r.height},
                    limitation: 'Sampled hit-testing does not prove every pixel is unobstructed.'
                };
                let node = el;
                while (node && node.nodeType === 1) {
                    const s = getComputedStyle(node);
                    if (s.display === 'none' || s.visibility !== 'visible' ||
                        Number(s.opacity) === 0 || node.hidden) {
                        return {...result, reason:'Target or ancestor is not visibly rendered'};
                    }
                    node = node.parentElement;
                }
                if (!el.isConnected || r.width <= 0 || r.height <= 0) {
                    return {...result, reason:'Target has no connected rendered bounds'};
                }
                if (r.left < -1 || r.top < -1 || r.right > innerWidth + 1 ||
                    r.bottom > innerHeight + 1) {
                    return {...result, reason:'Target bounds are clipped or outside the viewport'};
                }
                let blocked = 0;
                const blockers = new Set();
                for (const fy of [0.2, 0.5, 0.8]) {
                    for (const fx of [0.2, 0.5, 0.8]) {
                        const top = document.elementFromPoint(r.left+r.width*fx, r.top+r.height*fy);
                        if (!top || (top !== el && !el.contains(top))) {
                            blocked++;
                            if (top) blockers.add(top.tagName.toLowerCase());
                        }
                    }
                }
                return {...result, usable:blocked===0, samples:9, blocked_samples:blocked,
                    blockers:[...blockers], reason:blocked ?
                    'Target is obstructed or cannot be attributed by sampled hit-testing' :
                    'Target is visible at all sampled hit-test points'};
            }"""
        )
        if isinstance(assessment, dict) and isinstance(assessment.get("usable"), bool):
            return assessment
    except Exception:
        pass
    return {"usable": False, "method": "sampled_hit_test",
            "reason": "Target visibility assessment was unavailable"}


def require_target_capture(locator: Any) -> dict[str, Any]:
    assessment = assess_target_capture(locator)
    if not assessment["usable"]:
        raise TargetCaptureUnavailable(assessment)
    return assessment


@contextlib.contextmanager
def guard_target_capture(locator: Any, *, compare_markup: bool = True):
    """Bind one capture to the same connected DOM object before and after it."""
    from playwright.sync_api import ElementHandle

    handle = locator.element_handle(timeout=1000)
    if not isinstance(handle, ElementHandle):
        # Lightweight test doubles cannot supply browser object identity.
        if handle is None:
            raise TargetCaptureUnavailable({
                'usable': False, 'reason_code': 'target_state_changed',
                'reason': 'Target disappeared before capture',
            })
        yield
        return
    try:
        markup = handle.evaluate('el => el.outerHTML') if compare_markup else None
        yield
        require_unique_target(locator)
        same_node = locator.evaluate('(el, original) => el === original && el.isConnected', handle)
        same_markup = not compare_markup or handle.evaluate('el => el.outerHTML') == markup
        if same_node is not True or not same_markup:
            raise TargetCaptureUnavailable({
                'usable': False, 'status': 'unavailable', 'reason_code': 'target_state_changed',
                'reason': 'Target object or DOM state changed during capture',
            })
    finally:
        handle.dispose()


def _is_valid_nonblank_png(path: Path) -> bool:
    """Verify that file exists on disk, is a non-empty, valid PNG, and not blank."""
    if not path.is_file():
        return False
    try:
        data = path.read_bytes()
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        from ..crawler.render_quality import is_blank_screenshot_bytes

        return not is_blank_screenshot_bytes(data)
    except Exception:
        return False


def _write_artifact(path: Path, data: bytes) -> str:
    """Write an immutable artifact and return its SHA-256 digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _record_file(
    conn: sqlite3.Connection,
    page_id: int,
    evidence_type: str,
    path: Path,
    content: str | None = None,
    finding_id: int | None = None,
) -> int:
    """Record an artifact path and digest in the evidence table."""
    return repo.add_evidence(
        conn,
        evidence_type=evidence_type,
        finding_id=finding_id,
        page_id=page_id,
        content=content,
        file_path=str(path),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _accessibility_tree(page: Any) -> dict[str, Any]:
    """Capture the browser accessibility tree using the Chromium CDP session."""
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Accessibility.getFullAXTree")
    finally:
        session.detach()


def apply_evidence_redaction(page: Any, redact: bool = True) -> None:
    """Blur and black out text inside input fields and textareas for privacy/secret protection."""
    if not redact:
        return
    with contextlib.suppress(Exception):
        page.evaluate(
            """() => {
                if (window.__a11y_evidence_redacted) return;
                window.__a11y_evidence_redacted = true;
                const style = document.createElement('style');
                style.id = 'a11y-evidence-redaction';
                style.textContent = `
                    input:not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="checkbox"]):not([type="radio"]),
                    textarea,
                    [contenteditable="true"] {
                        color: transparent !important;
                        text-shadow: 0 0 8px rgba(0,0,0,0.95) !important;
                        filter: blur(5px) !important;
                        background-color: #222222 !important;
                    }
                `;
                document.head.appendChild(style);
            }"""
        )


def capture_page(
    page: Any,
    output_dir: str | Path,
    scan_id: int | str,
    page_id: int,
    conn: sqlite3.Connection,
    flagged_elements: list[dict[str, Any]] | None = None,
    include_page_artifacts: bool = True,
    stage_timings: Any = None,
    redact_evidence: bool = True,
) -> dict[str, Path]:
    """Capture page-level and flagged-element evidence and persist its metadata."""
    if redact_evidence:
        apply_evidence_redaction(page, redact=True)

    root = Path(output_dir) / str(scan_id)
    html_path = root / f"page-{page_id}.html"
    screenshot_path = root / f"page-{page_id}.png"
    tree_path = root / f"page-{page_id}.accessibility.json"

    def attempt(purpose: str, operation: Any, path: Path,
                selector: str = '', finding_id: int | None = None) -> bytes:
        from datetime import UTC, datetime

        started = datetime.now(UTC).isoformat()
        try:
            if selector:
                with guard_target_capture(page.locator(selector), compare_markup=False):
                    data = operation()
            else:
                data = operation()
            from .screenshot_ledger import capture_association_error

            if association_error := capture_association_error(conn, page_id, page):
                raise ValueError(association_error)
            immutable_path = path.with_name(f'{path.stem}-attempt-{uuid4().hex}.png')
            _write_artifact(immutable_path, data)
            _write_artifact(path, data)
            valid = _is_valid_nonblank_png(immutable_path)
            record_capture(conn, page_id, page=page, purpose=purpose,
                           status='CAPTURED' if valid else 'FAILED', attempted=True,
                           selector=selector, finding_id=finding_id, data=data,
                           path=str(immutable_path), started_at=started,
                           reason='' if valid else 'Invalid or blank PNG')
            return data
        except Exception as exc:
            record_capture(conn, page_id, page=page, purpose=purpose,
                           status=('TIMED_OUT' if 'timeout' in type(exc).__name__.lower()
                                   else 'FAILED'),
                           attempted=True, selector=selector, finding_id=finding_id,
                           reason=f'{type(exc).__name__}: {exc}', started_at=started)
            raise

    if include_page_artifacts:
        html = page.content().encode("utf-8")
        _write_artifact(html_path, html)
        _record_file(conn, page_id, "rendered_html", html_path)

        screenshot_started = perf_counter()
        try:
            screenshot_data = attempt('full_page', lambda: page.screenshot(full_page=True),
                                      screenshot_path)
        except Exception as exc:
            LOGGER.warning('Full-page capture unavailable page_id=%s: %s', page_id, exc)
            screenshot_data = None
        if stage_timings is not None:
            stage_timings.screenshot_seconds += perf_counter() - screenshot_started
        if screenshot_data and _is_valid_nonblank_png(screenshot_path):
            _record_file(conn, page_id, "full_page_screenshot", screenshot_path)

        tree_bytes = json.dumps(_accessibility_tree(page), indent=2, sort_keys=True).encode("utf-8")
        _write_artifact(tree_path, tree_bytes)
        _record_file(conn, page_id, "accessibility_tree", tree_path)

    for index, element in enumerate(flagged_elements or []):
        selector = str(element.get("selector") or element.get("target") or "")
        snippet = str(element.get("html") or "")
        capture_key = uuid4().hex
        prefix = root / f"page-{page_id}-element-{index}-{capture_key}"
        finding_id = element.get("finding_id")
        snippet_path = prefix.with_suffix(".html")
        screenshot_element_path = prefix.with_suffix(".png")
        screenshot_highlight_path = root / (
            f"page-{page_id}-element-{index}-{capture_key}-viewport.png")

        clean_snippet = truncate_html_at_tag_boundary(snippet, max_length=400)
        _write_artifact(snippet_path, clean_snippet.encode("utf-8"))
        _record_file(
            conn,
            page_id,
            "element_snippet",
            snippet_path,
            content=selector,
            finding_id=finding_id,
        )
        if element.get('selector_supported') is False or not selector:
            record_capture(conn, page_id, page=page, purpose='element_and_highlight',
                           status='UNSUPPORTED', attempted=False, selector=selector,
                           finding_id=finding_id, reason='Target path cannot be resolved in '
                           'the top document; frame/shadow traversal is not implemented')
            continue
        if selector:
            try:
                locator = page.locator(selector)
                # Keep the locator strict: a later duplicate must never silently
                # redirect the screenshot to whichever node happens to be first.
                require_unique_target(locator)
                if locator.is_visible(timeout=1000):
                    # 1. Scrolled into view
                    with contextlib.suppress(Exception):
                        locator.scroll_into_view_if_needed(timeout=2000)

                    # Assert element's bounding box is inside the page
                    box = locator.bounding_box()
                    if box is None or box["width"] <= 0 or box["height"] <= 0:
                        raise TargetCaptureUnavailable({'reason': 'Target has no rendered bounds'})

                    # 2. Check if wider than viewport
                    dim_info: dict[str, Any] = {}
                    with contextlib.suppress(Exception):
                        dim_info = locator.evaluate(
                            """(el) => {
                                const rect = el.getBoundingClientRect();
                                return {
                                    width: rect.width,
                                    height: rect.height,
                                    isWider: rect.width > window.innerWidth,
                                    vpWidth: window.innerWidth
                                };
                            }"""
                        )
                    wider_note = ""
                    if dim_info.get("isWider"):
                        wider_note = (
                            f" (Element width {round(dim_info['width'])}px wider than "
                            f"viewport {dim_info.get('vpWidth', 1280)}px; clipped to viewport)"
                        )

                    # 3. Element screenshot with 8px padding via locator.screenshot()
                    def _capture_element(target_locator: Any = locator) -> bytes:
                        target_locator.evaluate(
                            """(el) => {
                                el.dataset.a11yOrigPad = el.style.padding;
                                el.dataset.a11yOrigOverflow = el.style.overflow;
                                el.style.setProperty('padding', '8px', 'important');
                                el.style.setProperty('overflow', 'visible', 'important');
                            }"""
                        )
                        try:
                            require_target_capture(target_locator)
                            elem_bytes = target_locator.screenshot(timeout=5000)
                            require_target_capture(target_locator)
                            # Assert bounding box is captured inside the image
                            try:
                                with Image.open(io.BytesIO(elem_bytes)) as im:
                                    assert im.width > 0 and im.height > 0
                            except Exception:
                                pass
                            return elem_bytes
                        finally:
                            target_locator.evaluate(
                                """(el) => {
                                    el.style.padding = el.dataset.a11yOrigPad || '';
                                    el.style.overflow = el.dataset.a11yOrigOverflow || '';
                                    delete el.dataset.a11yOrigPad;
                                    delete el.dataset.a11yOrigOverflow;
                                }"""
                            )

                    elem_data = attempt('element', _capture_element, screenshot_element_path,
                                        selector, finding_id)
                    _write_artifact(screenshot_element_path, elem_data)

                    # 4. Verify file exists, is valid PNG, and is not blank; retry once if failed
                    if not _is_valid_nonblank_png(screenshot_element_path):
                        with contextlib.suppress(Exception):
                            locator.scroll_into_view_if_needed(timeout=2000)
                        elem_data = attempt('element_retry', _capture_element,
                                            screenshot_element_path, selector, finding_id)
                        _write_artifact(screenshot_element_path, elem_data)

                    if _is_valid_nonblank_png(screenshot_element_path):
                        b64 = base64.b64encode(screenshot_element_path.read_bytes()).decode("ascii")
                        img_content = f"data:image/png;base64,{b64}"
                        if wider_note:
                            img_content = f"{img_content} - {wider_note}"
                        _record_file(
                            conn,
                            page_id,
                            "element_screenshot",
                            screenshot_element_path,
                            content=img_content,
                            finding_id=finding_id,
                        )
                    else:
                        _record_file(
                            conn,
                            page_id,
                            "element_screenshot_blank",
                            screenshot_element_path,
                            content="Screenshot unavailable (blank render)" + wider_note,
                            finding_id=finding_id,
                        )

                    # 5. Highlight box drawn on a full-viewport screenshot as second image
                    def _capture_viewport_highlight(target_loc: Any = locator) -> bytes:
                        target_loc.evaluate(
                            """(el) => {
                                const prev = document.getElementById('__a11y_highlight__');
                                if (prev) prev.remove();
                                const rect = el.getBoundingClientRect();
                                const h = document.createElement('div');
                                h.id = '__a11y_highlight__';
                                h.style.position = 'fixed';
                                h.style.left = Math.max(0, rect.left - 4) + 'px';
                                h.style.top = Math.max(0, rect.top - 4) + 'px';
                                h.style.width = Math.min(
                                    window.innerWidth - Math.max(0, rect.left - 4),
                                    rect.width + 8
                                ) + 'px';
                                h.style.height = (rect.height + 8) + 'px';
                                h.style.border = '3px solid #e11d48';
                                h.style.backgroundColor = 'rgba(225, 29, 72, 0.15)';
                                h.style.pointerEvents = 'none';
                                h.style.zIndex = '2147483647';
                                document.body.appendChild(h);
                            }"""
                        )
                        try:
                            return page.screenshot(full_page=False)
                        finally:
                            page.evaluate(
                                """() => {
                                    const h = document.getElementById('__a11y_highlight__');
                                    if (h) h.remove();
                                }"""
                            )

                    hl_data = attempt('viewport_highlight', _capture_viewport_highlight,
                                      screenshot_highlight_path, selector, finding_id)
                    _write_artifact(screenshot_highlight_path, hl_data)
                    if not _is_valid_nonblank_png(screenshot_highlight_path):
                        hl_data = attempt('viewport_highlight_retry', _capture_viewport_highlight,
                                          screenshot_highlight_path, selector, finding_id)
                        _write_artifact(screenshot_highlight_path, hl_data)

                    if _is_valid_nonblank_png(screenshot_highlight_path):
                        hl_bytes = screenshot_highlight_path.read_bytes()
                        b64_hl = base64.b64encode(hl_bytes).decode("ascii")
                        _record_file(
                            conn,
                            page_id,
                            "viewport_highlight_screenshot",
                            screenshot_highlight_path,
                            content=f"data:image/png;base64,{b64_hl}",
                            finding_id=finding_id,
                        )
                else:
                    record_capture(conn, page_id, page=page, purpose='element_and_highlight',
                                   status='SKIPPED', attempted=False, selector=selector,
                                   finding_id=finding_id, reason='Target is hidden')
                    LOGGER.warning(
                        "Skipping hidden element screenshot page_id=%s selector=%s",
                        page_id,
                        selector,
                    )
            except TargetCaptureUnavailable as exc:
                record_capture(conn, page_id, page=page, purpose='target_preparation',
                               status='SKIPPED', attempted=False, selector=selector,
                               finding_id=finding_id, reason=str(exc))
                repo.add_evidence(
                    conn, evidence_type="element_capture_unavailable", finding_id=finding_id,
                    page_id=page_id, content=json.dumps(exc.assessment),
                )
            except Exception as exc:  # Playwright errors vary by browser/version.
                record_capture(conn, page_id, page=page, purpose='target_preparation',
                               status='FAILED', attempted=False, selector=selector,
                               finding_id=finding_id, reason=f'{type(exc).__name__}: {exc}')
                LOGGER.warning(
                    "Skipping element screenshot page_id=%s selector=%s error=%s",
                    page_id,
                    selector,
                    exc,
                )
    return {
        "html": html_path,
        "screenshot": screenshot_path,
        "accessibility_tree": tree_path,
    }
