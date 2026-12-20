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
from ..checks.visual import VISUAL_HELPERS_JS
from ..db import repo
from .screenshot_ledger import record_capture

LOGGER = logging.getLogger(__name__)
_REDACTION_SCOPES: dict[int, tuple[Any, Any]] = {}
_REDACTION_CSS = """
    input:not([type="button"]):not([type="submit"]):not([type="reset"]):not([type="checkbox"]):not([type="radio"]),
    textarea, [contenteditable="true"] {
        color: transparent !important;
        text-shadow: 0 0 8px rgba(0,0,0,0.95) !important;
        filter: blur(5px) !important;
        background-color: #222222 !important;
    }
"""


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
            "(el) => {" + VISUAL_HELPERS_JS + """
                const r = el.getBoundingClientRect();
                const result = {
                    usable: false, method: 'sampled_hit_test',
                    bounds: {x:r.x, y:r.y, width:r.width, height:r.height},
                    limitation: 'Sampled hit-testing does not prove every pixel is unobstructed.'
                };
                if (isVisuallyHidden(el)) return {...result,
                  reason:'Target or ancestor is visually hidden'};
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
                const hit = sampleTargetClientRects(el);
                return {...result, usable:!hit.limitation && hit.sampled > 0 &&
                    hit.blocked===0 && hit.outside_viewport===0,
                    geometry:hit.geometry, client_rect_count:hit.client_rect_count,
                    samples_per_rect:hit.samples_per_rect,
                    geometry_limitation:hit.limitation, samples:hit.sampled,
                    blocked_samples:hit.blocked, outside_viewport:hit.outside_viewport,
                    blockers:hit.blockers, reason:hit.limitation ||
                    (hit.blocked || hit.outside_viewport ?
                    'Target is obstructed or cannot be attributed by sampled hit-testing' :
                    'Target is visible at all sampled hit-test points')};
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

    handle = locator.element_handle(timeout=5000)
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
    """Verify PNG integrity; uniform colour alone does not make target pixels invalid."""
    if not path.is_file():
        return False
    try:
        data = path.read_bytes()
        if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
            return False
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
        return True
    except Exception:
        return False


def _attempt_path(target: Path) -> Path:
    """Keep each immutable attempt distinct without repeating the target UUID."""
    # The ledger binds the attempt to its page, selector, purpose and finding.
    # Appending another UUID to the target stem can exceed Windows path limits.
    return target.with_name(f"attempt-{uuid4().hex}.png")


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


@contextlib.contextmanager
def temporary_evidence_redaction(page: Any, redact: bool = True):
    """Redact captured pixels without changing styles used by later checks.

    Nested helpers share the outer owner's stylesheet. The browser handle keeps
    the original flag descriptor (including object/getter references) intact;
    cleanup removes only the stylesheet created by this scope.
    """
    if not redact:
        yield
        return
    key = id(page)
    existing = _REDACTION_SCOPES.get(key)
    if existing is not None and existing[0] is page:
        yield
        return
    state = page.evaluate_handle(
        """({css, id}) => {
            const flag = '__a11y_evidence_redacted';
            const original = Object.getOwnPropertyDescriptor(window, flag);
            const style = document.createElement('style');
            style.id = id;
            style.textContent = css;
            (document.head || document.documentElement).appendChild(style);
            try {
                Object.defineProperty(window, flag, {
                    value:true, writable:true,
                    configurable:original ? original.configurable : true,
                    enumerable:original ? original.enumerable : true
                });
            } catch (_) { /* A nonconfigurable page flag does not prevent CSS redaction. */ }
            return {style, original, flag};
        }""",
        {"css": _REDACTION_CSS, "id": f"a11y-evidence-redaction-{uuid4().hex}"},
    )
    _REDACTION_SCOPES[key] = (page, state)
    try:
        yield
    finally:
        _REDACTION_SCOPES.pop(key, None)
        try:
            state.evaluate("""state => {
                state.style.remove();
                if (state.original) {
                    Object.defineProperty(window, state.flag, state.original);
                } else {
                    delete window[state.flag];
                }
            }""")
        finally:
            with contextlib.suppress(Exception):
                state.dispose()


def _capture_targets(
    conn: sqlite3.Connection, page_id: int, supplied: list[dict[str, Any]], *, page: Any = None,
) -> list[dict[str, Any]]:
    """Expand measured same-page targets, never copying an aggregate's first HTML."""
    from ..decision.occurrences import scope_occurrence_facts

    targets: list[dict[str, Any]] = []
    # A snippet is persisted once the target capture begins, including hidden,
    # unsupported and failed targets. Bound the whole page across axe and custom
    # checks rather than silently spending another budget on each caller.
    seen: set[tuple[Any, str]] = {
        (row["finding_id"], str(row["content"] or ""))
        for row in conn.execute(
            "SELECT finding_id,content FROM evidence WHERE page_id=? "
            "AND evidence_type='element_snippet'", (page_id,),
        )
    }
    previous_count = len(seen)
    omitted = 0

    def add(item: dict[str, Any]) -> None:
        nonlocal omitted
        key = (item.get("finding_id"), str(item.get("selector") or item.get("target") or ""))
        if key in seen:
            return
        seen.add(key)
        if previous_count + len(targets) >= 256:
            omitted += 1
        else:
            targets.append(item)

    for item in supplied:
        add(item)
        if item.get("finding_id") is None:
            continue
        try:
            occurrences = conn.execute(
                "SELECT * FROM finding_occurrences WHERE finding_id=? AND page_id=? ORDER BY id",
                (item["finding_id"], page_id),
            ).fetchall()
        except sqlite3.OperationalError:
            continue  # Minimal historical schemas still retain the supplied target.
        for row in occurrences:
            scoped = scope_occurrence_facts(dict(row))
            detail = scoped.get("detail") or {}
            detail = detail if isinstance(detail, dict) else {}
            selector = str(scoped.get("selector") or "")
            if (not selector or scoped.get("node_facts_available") is False
                    or detail.get("selector_supported") is False):
                continue
            add({
                "finding_id": item["finding_id"], "selector": selector,
                "html": scoped.get("html") or detail.get("html") or "",
                "selector_supported": detail.get("selector_supported", True),
            })
    if omitted:
        record_capture(
            conn, page_id, page=page, purpose="target_inventory", status="SKIPPED", attempted=False,
            reason=f"Per-page screenshot limit 256 reached; {omitted} further targets not captured",
        )
    return targets


def capture_missing_finding_targets(
    page: Any,
    output_dir: str | Path,
    scan_id: int | str,
    page_id: int,
    conn: sqlite3.Connection,
    *,
    stage_timings: Any = None,
    redact_evidence: bool = True,
) -> None:
    """Locate visible custom-check targets not already attempted by axe capture.

    Each candidate comes from its own recorded occurrence. Page-level facts do
    not assert an element box, and unsupported or unscoped targets stay explicit
    evidence gaps. ``capture_page`` applies the shared identity/geometry guards
    and the single per-page target budget.
    """
    from ..decision.occurrences import scope_occurrence_facts

    targets = []
    for row in conn.execute(
        "SELECT fo.* FROM finding_occurrences fo JOIN findings f ON f.id=fo.finding_id "
        "WHERE fo.page_id=? ORDER BY fo.finding_id,fo.id", (page_id,),
    ):
        scoped = scope_occurrence_facts(dict(row))
        detail = scoped.get("detail") or {}
        if not isinstance(detail, dict):
            try:
                detail = json.loads(detail)
            except (TypeError, ValueError):
                detail = {}
        detail = detail if isinstance(detail, dict) else {}
        selector = str(scoped.get("selector") or "").strip()
        if (not selector or selector in {"html", "body", ":root"}
                or scoped.get("node_facts_available") is False
                or detail.get("selector_supported") is False):
            continue
        targets.append({
            "finding_id": scoped["finding_id"], "selector": selector,
            "html": scoped.get("html") or detail.get("html") or "",
            "selector_supported": detail.get("selector_supported", True),
        })
    started = perf_counter()
    capture_page(
        page, output_dir, scan_id, page_id, conn, flagged_elements=targets,
        include_page_artifacts=False, redact_evidence=redact_evidence,
    )
    if stage_timings is not None:
        stage_timings.screenshot_seconds += perf_counter() - started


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
    with temporary_evidence_redaction(page, redact=redact_evidence):
        return _capture_page(
            page, output_dir, scan_id, page_id, conn, flagged_elements,
            include_page_artifacts, stage_timings,
        )


def _capture_page(
    page: Any,
    output_dir: str | Path,
    scan_id: int | str,
    page_id: int,
    conn: sqlite3.Connection,
    flagged_elements: list[dict[str, Any]] | None,
    include_page_artifacts: bool,
    stage_timings: Any,
) -> dict[str, Path]:
    """Capture within the caller's temporary privacy scope."""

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
            immutable_path = _attempt_path(path)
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
            screenshot_data = attempt('full_page', lambda: page.screenshot(
                full_page=True, caret='initial'),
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

    targets = _capture_targets(conn, page_id, flagged_elements or [], page=page)
    for element in targets:
        selector = str(element.get("selector") or element.get("target") or "")
        snippet = str(element.get("html") or "")
        capture_key = uuid4().hex
        # Reuse the UUID for all files of this target. Page, finding and selector
        # identities live in the evidence ledger, independent of the filename.
        prefix = root / capture_key
        finding_id = element.get("finding_id")
        snippet_path = prefix.with_suffix(".html")
        screenshot_element_path = prefix.with_suffix(".png")
        screenshot_highlight_path = root / f"{capture_key}-viewport.png"
        screenshot_context_path = root / f"{capture_key}-context.png"
        captured_artifacts: list[dict[str, Any]] = []

        from .packet import strip_tool_attributes

        clean_snippet = truncate_html_at_tag_boundary(
            strip_tool_attributes(snippet), max_length=400)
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
                    with guard_target_capture(locator):
                        # 1. Scrolled into view
                        with contextlib.suppress(Exception):
                            locator.scroll_into_view_if_needed(timeout=2000)

                        # Assert element's bounding box is inside the page
                        box = locator.bounding_box()
                        if box is None or box["width"] <= 0 or box["height"] <= 0:
                            raise TargetCaptureUnavailable({
                                'reason': 'Target has no rendered bounds',
                            })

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

                        # Use the same identity-qualified crop/retry/context policy as packets.
                        from .packet import capture_padded_screenshot_b64

                        capture_metadata: dict[str, Any] = {}

                        def observe_element(method: str, status: str, attempted: bool,
                                            reason: str, data: bytes | None,
                                            screenshot_element_path: Path = screenshot_element_path,
                                            selector: str = selector,
                                            finding_id: int | None = finding_id) -> None:
                            artifact_path = None
                            if data:
                                artifact = _attempt_path(screenshot_element_path)
                                _write_artifact(artifact, data)
                                artifact_path = str(artifact)
                            record_capture(conn, page_id, page=page, purpose=f"element:{method}",
                                           status=status, attempted=attempted, reason=reason,
                                           selector=selector, finding_id=finding_id, data=data,
                                           path=artifact_path)

                        crop = capture_padded_screenshot_b64(
                            page, selector, padding=8, capture_metadata=capture_metadata,
                            capture_observer=observe_element)
                        if not crop:
                            raise TargetCaptureUnavailable(capture_metadata)
                        repo.add_evidence(conn, evidence_type="element_capture_metadata",
                                          finding_id=finding_id, page_id=page_id,
                                          content=json.dumps(capture_metadata))
                        _write_artifact(screenshot_element_path, base64.b64decode(crop))

                        if _is_valid_nonblank_png(screenshot_element_path):
                            b64 = base64.b64encode(
                                screenshot_element_path.read_bytes()
                            ).decode("ascii")
                            img_content = f"data:image/png;base64,{b64}"
                            captured_artifacts.append({
                                "kind": "element_screenshot", "path": screenshot_element_path,
                                "content": img_content,
                            })
                        else:
                            _record_file(
                                conn,
                                page_id,
                                "element_screenshot_blank",
                                screenshot_element_path,
                                content="Screenshot unavailable (blank render)" + wider_note,
                                finding_id=finding_id,
                            )

                        # Keep an unannotated viewport alongside the locator image.
                        # The border locates a target; it is never a colour measurement.
                        viewport_snapshot_script = """(el) => {
                                const r = el.getBoundingClientRect();
                                return {
                                    target_bounds: {x:r.x,y:r.y,width:r.width,height:r.height},
                                    viewport: {width:window.innerWidth,height:window.innerHeight},
                                    scroll: {x:window.scrollX,y:window.scrollY},
                                    device_pixel_ratio: window.devicePixelRatio,
                                    coordinate_space: 'viewport CSS pixels'
                                };
                            }"""
                        viewport_metadata = locator.evaluate(viewport_snapshot_script)

                        def require_stable_viewport(
                            target_loc: Any = locator,
                            script: str = viewport_snapshot_script,
                            measured: dict[str, Any] = viewport_metadata,
                        ) -> None:
                            if target_loc.evaluate(script) != measured:
                                raise TargetCaptureUnavailable({
                                    "usable": False, "status": "unavailable",
                                    "reason_code": "target_geometry_changed",
                                    "reason": (
                                        "Target bounds, viewport or scroll changed "
                                        "during context capture"
                                    ),
                                })
                        raw_context = attempt(
                            'viewport_context', lambda: page.screenshot(
                                full_page=False, caret='initial'),
                            screenshot_context_path, selector, finding_id,
                        )
                        _write_artifact(screenshot_context_path, raw_context)
                        require_stable_viewport()
                        if _is_valid_nonblank_png(screenshot_context_path):
                            captured_artifacts.append({
                                "kind": "viewport_screenshot", "path": screenshot_context_path,
                            })

                        # Separate annotated full-viewport screenshot. No tinted fill:
                        # the original target's foreground/background pixels remain visible.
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
                                    h.style.backgroundColor = 'transparent';
                                    h.style.pointerEvents = 'none';
                                    h.style.zIndex = '2147483647';
                                    document.body.appendChild(h);
                                }"""
                            )
                            try:
                                # Hiding carets reserializes input inline styles in
                                # Chromium, which correctly fails the DOM guard.
                                return page.screenshot(full_page=False, caret='initial')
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
                            hl_data = attempt(
                                'viewport_highlight_retry', _capture_viewport_highlight,
                                screenshot_highlight_path, selector, finding_id,
                            )
                            _write_artifact(screenshot_highlight_path, hl_data)

                        require_stable_viewport()
                        if _is_valid_nonblank_png(screenshot_highlight_path):
                            hl_bytes = screenshot_highlight_path.read_bytes()
                            b64_hl = base64.b64encode(hl_bytes).decode("ascii")
                            captured_artifacts.append({
                                "kind": "viewport_highlight_screenshot",
                                "path": screenshot_highlight_path,
                                "content": f"data:image/png;base64,{b64_hl}",
                            })
                    captured_images = []
                    for artifact in captured_artifacts:
                        image_id = _record_file(
                            conn, page_id, artifact["kind"], artifact["path"],
                            content=artifact.get("content"), finding_id=finding_id,
                        )
                        captured_images.append({"evidence_id": image_id, "kind": artifact["kind"]})
                    from ..crawler.execution import url_identity

                    metadata_id = repo.add_evidence(
                        conn, evidence_type="screenshot_target_metadata", finding_id=finding_id,
                        page_id=page_id, content=json.dumps({
                            **(viewport_metadata if isinstance(viewport_metadata, dict) else {}),
                            "selector": selector, "page_url": str(page.url),
                            "page_url_key": url_identity(str(page.url)),
                            "images": captured_images, "capture": capture_metadata,
                            "annotation": (
                                "Locator border only; not a measurement or repair preview"
                            ),
                            "limitation": wider_note.strip(),
                        }),
                    )
                    if finding_id is not None:
                        matched = conn.execute(
                            "SELECT * FROM finding_occurrences "
                            "WHERE finding_id=? AND page_id=? AND selector=?",
                            (finding_id, page_id, selector),
                        ).fetchall()
                        from ..decision.occurrences import occurrence_identity

                        identities = {occurrence_identity(dict(row)) for row in matched}
                        # Duplicate rule executions can prove the same node.
                        # An ambiguous locator's separate observations cannot.
                        same_proven_node = (
                            len(identities) == 1 and next(iter(identities))[2] == "node"
                        )
                        if len(matched) == 1 or same_proven_node:
                            ids = {metadata_id} | {
                                entry["evidence_id"] for entry in captured_images
                            }
                            for occurrence in matched:
                                known = json.loads(occurrence["evidence_ids"] or "[]")
                                conn.execute(
                                    "UPDATE finding_occurrences SET evidence_ids=? WHERE id=?",
                                    (json.dumps(sorted(set(known) | ids)), occurrence["id"]),
                                )
                            conn.commit()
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
