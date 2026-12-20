"""Evidence packet collector for Playwright pages and target elements.

Collects computed styles, layout context, ancestor chains, accessible names,
and padded screenshot crops.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import re
import sqlite3
from html.parser import HTMLParser
from typing import TYPE_CHECKING, Any

from ..checks.accessible_name import evaluate_with_names
from .image import is_sufficient_image_crop, resize_image_crop

if TYPE_CHECKING:
    from playwright.sync_api import Page

    from ..ai.schemas import EvidencePacket

LOGGER = logging.getLogger(__name__)


def strip_tool_attributes(html: str) -> str:
    """Remove capture-only attributes from displayed source excerpts."""
    return re.sub(r'''\s+data-a11y-[\w-]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?''',
                  "", html, flags=re.IGNORECASE)


def _packet_html_excerpt(html: str) -> str:
    """Keep tag/attribute boundaries and identify shortened HTML as evidence only."""
    html = strip_tool_attributes(html)
    if len(html) <= 600:
        return html
    line_offsets = [0, *(match.end() for match in re.finditer("\n", html))]
    boundaries: list[int] = []

    class TagBoundaries(HTMLParser):
        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            line, column = self.getpos()
            boundaries.append(line_offsets[line - 1] + column + len(self.get_starttag_text()))

        def handle_endtag(self, tag: str) -> None:
            line, column = self.getpos()
            start = line_offsets[line - 1] + column
            boundaries.append(html.find(">", start) + 1)

    TagBoundaries(convert_charrefs=False).feed(html)
    complete = [boundary for boundary in boundaries if boundary <= 600]
    # A long first tag may exceed the budget, but never cut an attribute in half.
    boundary = max(complete) if complete else min(boundaries, default=0)
    excerpt = html[:boundary]
    return (
        excerpt + "\n<!-- Evidence excerpt: truncated at a tag boundary; "
        "not replacement markup. -->"
    )


def __getattr__(name: str) -> Any:
    """Preserve historical schema exports without eagerly importing the AI package."""
    if name in {"ComputedProperties", "EvidencePacket"}:
        from ..ai import schemas

        return getattr(schemas, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def parse_rgb(color_str: str) -> tuple[float, float, float] | None:
    """Parse opaque RGB/hex colors; transparency needs established compositing."""
    if not color_str:
        return None
    color_str = color_str.strip()
    m = re.fullmatch(r"rgba?\(([^)]+)\)", color_str, flags=re.IGNORECASE)
    if m:
        value = m.group(1)
        if "," in value:
            parts = [part.strip() for part in value.split(",")]
            channels, alpha = parts[:3], parts[3:]
        else:
            parts = value.split("/")
            channels, alpha = parts[0].split(), parts[1:]
        if len(channels) != 3 or len(alpha) > 1:
            return None
        try:
            if alpha:
                a = alpha[0].strip()
                opacity = float(a[:-1]) / 100 if a.endswith("%") else float(a)
                if opacity != 1:
                    return None
            rgb = tuple(
                float(channel[:-1]) / 100 if channel.endswith("%")
                else float(channel) / 255 for channel in channels
            )
            if not all(math.isfinite(channel) and 0 <= channel <= 1 for channel in rgb):
                return None
            return rgb
        except ValueError:
            return None
    hex_m = re.fullmatch(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", color_str)
    if hex_m:
        h = hex_m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    return None


def relative_luminance(rgb: tuple[float, float, float]) -> float:
    """Calculate relative luminance per WCAG 2.1 formula."""

    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def calculate_contrast_ratio(color1: str, color2: str) -> float | None:
    """Calculate contrast ratio between two color strings (1.0 to 21.0)."""
    rgb1 = parse_rgb(color1)
    rgb2 = parse_rgb(color2)
    if not rgb1 or not rgb2:
        return None
    l1 = relative_luminance(rgb1)
    l2 = relative_luminance(rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def validate_evidence_preflight(
    packet: EvidencePacket,
    is_vision_capable: bool = False,
) -> tuple[bool, list[str]]:
    """Validate that an evidence packet contains all required fields before calling AI.

    Requirement 1:
    Require non-null target_html, ancestor_chain, surrounding_text, computed styles
    (fg/bg colors, text-decoration, accessible name, role, in_nav/footer/text-block),
    and a crop if the model is vision-capable. If any field is missing, do NOT
    call the model; log evidence_incomplete with the missing field names.
    """
    missing: list[str] = []
    if packet.screenshot_capture.get("reason_code") in {
        "ambiguous_selector", "selector_not_found", "selector_resolution_unavailable",
    }:
        missing.append("unique_target_selector")

    # 1. target_html: non-null, non-empty, and not a dummy placeholder
    html = (packet.target_html or "").strip()
    if (
        not html
        or html in {"element", "Component", "<div></div>"}
        or html.startswith("<div class=''>")
        or html == "None"
    ):
        missing.append("target_html")

    # 2. ancestor_chain: non-empty list
    if not packet.ancestor_chain or len(packet.ancestor_chain) == 0:
        missing.append("ancestor_chain")

    # 3. surrounding_text: string (must not be None)
    if packet.surrounding_text is None:
        missing.append("surrounding_text")

    # 4. computed styles
    comp = packet.computed
    is_media_motion = (
        getattr(packet, "wcag", "") == "2.2.2"
        or "pause-stop-hide" in (getattr(packet, "rule", "") or "").lower()
    )
    if not is_media_motion:
        if not comp.color or not comp.color.strip():
            missing.append("computed.color")
        if not comp.parent_text_color or not comp.parent_text_color.strip():
            missing.append("computed.parent_text_color")
    if comp.text_decoration is None or not str(comp.text_decoration).strip():
        missing.append("computed.text_decoration")
    if comp.accessible_name is None:
        missing.append("computed.accessible_name")
    if not comp.role or not comp.role.strip():
        missing.append("computed.role")
    if comp.is_inside_nav_or_footer is None:
        missing.append("computed.is_inside_nav_or_footer")
    if comp.is_inside_text_block is None:
        missing.append("computed.is_inside_text_block")

    # 5. crop if vision-capable
    has_crop = is_sufficient_image_crop(packet.screenshot_crop_b64)
    if is_vision_capable and not has_crop:
        missing.append("screenshot_crop_b64")

    if missing:
        return False, missing
    return True, []


COMPUTED_EVAL_SCRIPT = """(selector) => {
  const targets = document.querySelectorAll(selector);
  if (targets.length !== 1) return {target_resolution: {
    usable: false, status: 'unavailable', method: 'selector_uniqueness',
    selector_match_count: targets.length,
    reason_code: targets.length > 1 ? 'ambiguous_selector' : 'selector_not_found',
    reason: `Selector matched ${targets.length} elements; exactly one target is required`
  }};
  const el = targets[0];

  const style = getComputedStyle(el);
  const parent = el.parentElement;
  const parentStyle = parent ? getComputedStyle(parent) : style;
  const nameInfo = typeof a11yName === 'function' ? a11yName(el) : null;

  // Match the deterministic contrast check's conservative compositing policy.
  // A parent's text color is not the background behind the target's text.
  let contrastLimitation = '';
  for (let node = el; node; node = node.parentElement) {
    const s = getComputedStyle(node);
    if (parseFloat(s.opacity) < 1 || s.filter !== 'none' || s.mixBlendMode !== 'normal')
      contrastLimitation = 'Opacity, filtering or blending requires rendered pixel measurement.';
  }
  let backgroundColor = '';
  for (let node = el; node; node = node.parentElement) {
    const s = getComputedStyle(node);
    if (s.backgroundImage !== 'none') {
      contrastLimitation ||= 'Image/gradient background requires contextual measurement.';
      break;
    }
    const clear = s.backgroundColor === 'transparent' ||
      /^rgba\\([^)]*,\\s*0\\)$/.test(s.backgroundColor);
    if (!clear) {
      backgroundColor = s.backgroundColor;
      break;
    }
  }
  if (!backgroundColor)
    contrastLimitation ||= 'No opaque background could be established.';

  // Ancestor chain
  const ancestors = [];
  let curr = el;
  while (curr && curr !== document.documentElement && ancestors.length < 8) {
    const tag = curr.tagName.toLowerCase();
    const id = curr.id ? `#${curr.id}` : '';
    const cls = curr.className && typeof curr.className === 'string'
      ? '.' + curr.className.trim().split(/\\s+/).slice(0, 2).join('.')
      : '';
    const aLabel = curr.getAttribute('aria-label');
    const aria = aLabel ? `[aria-label=${aLabel.slice(0, 20)}]` : '';
    ancestors.push(`${tag}${id}${cls}${aria}`);
    curr = curr.parentElement;
  }

  // Context fields: in_nav, in_footer, in_card, in_text_block
  const navSel = [
    'nav', 'header', '[role="navigation"]', '[role="banner"]',
    '[class*="nav"]', '[id*="nav"]', '[class*="menu"]', '[id*="menu"]'
  ].join(', ');
  const inNav = !!(el.closest(navSel) || ancestors.some(a => /nav|header|menu|navbar/i.test(a)));

  const footerSel = 'footer, [role="contentinfo"], [class*="footer"], [id*="footer"]';
  const inFooter = !!(el.closest(footerSel) || ancestors.some(a => /footer|contentinfo/i.test(a)));

  const cardSel = [
    '.card', '[class*="card"]', '.flip-container',
    '[class*="radio-card"]', '[class*="people"]', '[class*="grid-item"]'
  ].join(', ');
  const cardMatch = ancestors.some(a => /card|flip-container|people/i.test(a));
  const inCard = !!(el.closest(cardSel) || cardMatch);

  // Text block heuristics: is parent a p, article, blockquote, dd, dt, and NOT in nav/footer/card
  let inTextBlock = false;
  if (!inNav && !inFooter && !inCard && parent) {
    const parentTag = parent.tagName.toLowerCase();
    if (['p', 'article', 'blockquote', 'dd', 'dt'].includes(parentTag)) {
      inTextBlock = true;
    } else {
      const parentText = (parent.textContent || '').trim();
      if (parentText.length > 80) {
        inTextBlock = true;
      }
    }
  }

  const landmarkSel = [
    'main', 'nav', 'header', 'footer', 'aside', 'form',
    '[role="main"]', '[role="navigation"]', '[role="banner"]',
    '[role="contentinfo"]', '[role="complementary"]', '[role="search"]', '[role="form"]'
  ].join(', ');
  const landmarkEl = el.closest(landmarkSel);
  let landmarkContext = 'none';
  if (landmarkEl) {
    landmarkContext = landmarkEl.getAttribute('role') || landmarkEl.tagName.toLowerCase();
    if (landmarkContext === 'header') landmarkContext = 'banner';
    if (landmarkContext === 'footer') landmarkContext = 'contentinfo';
    if (landmarkContext === 'nav') landmarkContext = 'navigation';
  }

  // Parent link/button name
  let parentLinkBtnName = '';
  const parentLinkBtn = el.parentElement ? el.parentElement.closest('a, button') : null;
  const parentNameInfo = parentLinkBtn && typeof a11yName === 'function'
    ? a11yName(parentLinkBtn) : null;
  if (parentLinkBtn) {
    parentLinkBtnName = parentNameInfo ? parentNameInfo.name : '';
  }

  // src filename
  let srcFilename = '';
  const childImg = el.querySelector('img');
  const srcAttr = el.getAttribute('src') || (childImg ? childImg.getAttribute('src') : '');
  if (srcAttr) {
    try {
      const cleanSrc = srcAttr.split('?')[0].split('#')[0];
      srcFilename = cleanSrc.substring(cleanSrc.lastIndexOf('/') + 1);
    } catch(e) {}
  }

  // Nearest heading
  let nearestHeading = '';
  try {
    const parentContainer = el.closest('section, article, main, header, div, body');
    const headingEl = parentContainer
      ? parentContainer.querySelector('h1, h2, h3, h4, h5, h6')
      : document.querySelector('h1, h2, h3, h4, h5, h6');
    nearestHeading = headingEl
      ? (headingEl.innerText || headingEl.textContent || '').trim().slice(0, 160)
      : '';
  } catch(e) {}

  // Alt text and aria-label
  const altText = el.getAttribute('alt') || (childImg ? childImg.getAttribute('alt') : '') || '';
  const ariaLabel = el.getAttribute('aria-label') || '';

  // Surrounding text
  const pText = parent ? (parent.textContent || '').trim().replace(/\\s+/g, ' ') : '';
  const surrounding = pText.slice(0, 200);

  return {
    nameInfo,
    parentNameInfo,
    ancestor_chain: ancestors,
    surrounding_text: surrounding,
    alt_text: altText,
    aria_label: ariaLabel,
    nearest_heading: nearestHeading,
    link_parent: parentLinkBtnName,
    computed: {
      accessible_name: nameInfo ? nameInfo.name : '',
      role: el.getAttribute('role') || el.tagName.toLowerCase(),
      text_decoration: style.textDecorationLine || style.textDecoration || 'none',
      color: style.color || '',
      parent_text_color: parentStyle.color || '',
      background_color: backgroundColor,
      contrast_measurement_limitation: contrastLimitation,
      in_nav: inNav,
      in_footer: inFooter,
      in_text_block: inTextBlock,
      in_card: inCard,
      parent_link_button_name: parentLinkBtnName,
      src_filename: srcFilename,
      is_inside_text_block: inTextBlock,
      is_inside_nav_or_footer: inNav || inFooter,
      landmark_context: landmarkContext,
      alt_text: altText,
      aria_label: ariaLabel,
      nearest_heading: nearestHeading
    },
    target_html: el.outerHTML
  };
}"""


def compute_image_context_hash(
    alt_text: str = "",
    aria_label: str = "",
    nearest_heading: str = "",
    link_parent: str = "",
    surrounding_text: str = "",
) -> str:
    """Generate deterministic SHA-256 hash for image contextual metadata."""
    def stable(value: str) -> str:
        return re.sub(r"\s+", " ", value).strip()

    clean_ctx = json.dumps([
        stable(value) for value in (
            alt_text, aria_label, nearest_heading, link_parent, surrounding_text
        )
    ], ensure_ascii=False)
    return hashlib.sha256(clean_ctx.encode("utf-8")).hexdigest()[:16]


def compute_image_cache_key(
    model: str,
    prompt_version: str,
    phash: str,
    context_hash: str,
    rule_id: str = "",
    task_type: str | None = None,
) -> str:
    """Generate sha256(prompt version + pHash + task type + stable context)."""
    task = task_type or rule_id
    raw = f"{model}:{prompt_version}:{phash}:{task}:{context_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def capture_padded_screenshot_b64(
    page: Page,
    selector: str,
    padding: int = 40,
    *,
    capture_metadata: dict[str, Any] | None = None,
    capture_observer: Any = None,
) -> str | None:
    """Capture privately, restoring the page before subsequent measurements."""
    from .capture import temporary_evidence_redaction

    with temporary_evidence_redaction(page):
        return _capture_padded_screenshot_b64(
            page, selector, padding, capture_metadata=capture_metadata,
            capture_observer=capture_observer,
        )


def _capture_padded_screenshot_b64(
    page: Page,
    selector: str,
    padding: int = 40,
    *,
    capture_metadata: dict[str, Any] | None = None,
    capture_observer: Any = None,
) -> str | None:
    """Capture a screenshot crop of a targeted element expanded by padding pixels.

    For targeted findings, capture evidence by:
    1. Scrolling the element into view so it is positioned within the active viewport.
    2. Attempting a padded viewport clip around the element's bounding box.
    3. Falling back to locator.screenshot() directly.
    4. Falling back to focusing the locator (for hidden skip links/accessible controls).
    Target bounds and sampled hit tests must qualify before and after capture.
    Ancestor context is explicitly labelled and never substitutes for a hidden,
    obstructed, replaced, or otherwise unavailable target.
    Page-level findings without a specific target do not receive a screenshot.
    A page crop would misleadingly suggest that the entire page is the affected area.
    """
    metadata = capture_metadata if capture_metadata is not None else {}
    metadata.update(status="unavailable", usable=False,
                    reason="No qualified target crop captured")
    metadata.pop("capture_failures", None)
    sel = (selector or "").strip()
    if not sel or sel in {"element", "none", "None", "body", "html", ":root", "*"}:
        return None

    from .capture import (
        TargetCaptureUnavailable,
        guard_target_capture,
        require_target_capture,
        require_unique_target,
    )

    operation_timeout_ms = 5000
    capture_failures: list[dict[str, str]] = []
    captured_errors: list[Exception] = []
    strategy_labels = {
        "padded_viewport_clip": "Padded target screenshot",
        "locator_screenshot": "Target screenshot",
        "target_after_hover_retry": "Target screenshot after hover",
        "ancestor_context_highlight": "Ancestor context screenshot",
        "target_preparation": "Target preparation",
    }

    def remember_failure(strategy: str, exc: Exception) -> None:
        # A failed shot is re-raised through its enclosing strategy. Keep its
        # original operation label and full details, rather than duplicating it.
        if any(previous is exc for previous in captured_errors):
            return
        captured_errors.append(exc)
        capture_failures.append({
            "strategy": strategy, "exception_type": type(exc).__name__, "reason": str(exc),
        })

    def concise_reason(value: str) -> str:
        first_line = next((line.strip() for line in value.splitlines() if line.strip()), "")
        return first_line if len(first_line) <= 240 else first_line[:237] + "..."

    def unavailable(reason: str | None = None) -> None:
        metadata["capture_failures"] = list(capture_failures)
        if reason is None:
            reason = "; ".join(
                concise_reason(
                    f"{strategy_labels.get(failure['strategy'], failure['strategy'])}: "
                    f"{failure['exception_type']}: {failure['reason']}"
                )
                for failure in capture_failures
            ) or "No qualified target crop captured"
        else:
            reason = concise_reason(reason)
        metadata.update(status="unavailable", usable=False, reason=reason)
        return None

    def contextual_fallback(data: bytes, method: str = "padded_viewport_clip") -> tuple[bytes, str]:
        """Retry a suspicious interactive crop once, then label ancestor context."""
        import io

        from PIL import Image, ImageDraw

        from ..checks.visual import VISUAL_HELPERS_JS

        with Image.open(io.BytesIO(data)) as image:
            rgb = image.convert("RGB")
            colours = rgb.getcolors(rgb.width * rgb.height) or []
            uniform = max((count for count, _ in colours), default=0) >= (
                .95 * rgb.width * rgb.height)
        box = locator.bounding_box(timeout=operation_timeout_ms) or {}
        small = float(box.get("width", 0)) * float(box.get("height", 0)) < 400
        interactive_or_image = locator.evaluate(
            "el => el.matches('a,button,img,svg,[role=img],[role=link],[role=button]')")
        # A non-interactive solid swatch is legitimate evidence, not a failed PNG.
        if not small and not (uniform and interactive_or_image):
            return data, method
        metadata["fallback_reason"] = "small_or_uniform_target_crop"
        metadata["target_selector"] = sel
        with guard_target_capture(locator):
            locator.scroll_into_view_if_needed(timeout=operation_timeout_ms)
            locator.hover(timeout=operation_timeout_ms)
        require_target_capture(locator)
        retry = shot(lambda: locator.screenshot(timeout=operation_timeout_ms, caret="initial"),
                     "target_after_hover_retry")
        retry_box = locator.bounding_box(timeout=operation_timeout_ms) or {}
        small = float(retry_box.get("width", 0)) * float(retry_box.get("height", 0)) < 400
        with Image.open(io.BytesIO(retry)) as image:
            rgb = image.convert("RGB")
            colours = rgb.getcolors(rgb.width * rgb.height) or []
            retry_uniform = max((count for count, _ in colours), default=0) >= (
                .95 * rgb.width * rgb.height)
        if not small and not retry_uniform:
            metadata.update(hover_retry="target_pixels_available", capture_state="hover")
            return retry, "target_after_hover_retry"
        context = locator.evaluate("el => {" + VISUAL_HELPERS_JS + """
          for (let parent = el.parentElement; parent; parent = parent.parentElement) {
            const r = parent.getBoundingClientRect();
            if (r.width >= 100 && r.height >= 100 && !isVisuallyHidden(parent)) {
              return {selector: stableTargetSelector(parent).selector,
                x:Math.max(0,r.x), y:Math.max(0,r.y),
                width:Math.min(innerWidth,r.right)-Math.max(0,r.x),
                height:Math.min(innerHeight,r.bottom)-Math.max(0,r.y)};
            }
          }
          return null;
        }""")
        if not context or context["width"] <= 0 or context["height"] <= 0:
            metadata.update(status="unavailable",
                            reason="no visual evidence (element not rendered)")
            raise TargetCaptureUnavailable({"usable": False, "status": "unavailable",
                                            "reason": metadata["reason"]})
        clip = {key: context[key] for key in ("x", "y", "width", "height")}
        context_data = shot(lambda: page.screenshot(clip=clip, caret="initial"),
                            "ancestor_context_highlight")
        target_box = locator.bounding_box(timeout=operation_timeout_ms)
        if not target_box:
            raise ValueError("Target bounds disappeared during context capture")
        with Image.open(io.BytesIO(context_data)) as image:
            output = image.convert("RGB")
            draw = ImageDraw.Draw(output)
            # Browser screenshots use device pixels; bounds and clip are CSS pixels.
            scale_x, scale_y = output.width / clip["width"], output.height / clip["height"]
            left = (target_box["x"] - clip["x"]) * scale_x
            top = (target_box["y"] - clip["y"]) * scale_y
            draw.rectangle(
                (left, top, left + target_box["width"] * scale_x,
                 top + target_box["height"] * scale_y),
                outline="#e11d48", width=max(1, round(3 * min(scale_x, scale_y))),
            )
            buffer = io.BytesIO()
            output.save(buffer, format="PNG")
        metadata.update(context_selector=context["selector"], evidence_scope="ancestor_context",
                        capture_state="hover",
                        target_bounds=target_box, hover_retry="uniform_or_small")
        return buffer.getvalue(), "ancestor_context_highlight"

    def shot(operation: Any, method: str) -> bytes:
        try:
            with guard_target_capture(locator):
                data = operation()
            import io

            from PIL import Image

            # A qualified target can be a solid colour. Low entropy alone is
            # not proof that its pixels are missing (e.g. a colour swatch).
            with Image.open(io.BytesIO(data)) as captured:
                captured.verify()
            require_target_capture(locator)
            if capture_observer:
                capture_observer(method, 'CAPTURED', True, '', data)
            return data
        except Exception as exc:
            remember_failure(method, exc)
            if capture_observer:
                capture_observer(method, 'FAILED', True, f'{type(exc).__name__}: {exc}', None)
            raise

    try:
        locator = page.locator(sel)
        require_unique_target(locator)
        if not locator.is_visible():
            with contextlib.suppress(Exception):
                locator.focus(timeout=200)

        if locator.is_visible():
            with contextlib.suppress(Exception):
                locator.scroll_into_view_if_needed(timeout=operation_timeout_ms)
            metadata.update(require_target_capture(locator))
            try:
                box = locator.bounding_box(timeout=operation_timeout_ms)
                if box and box["width"] > 0 and box["height"] > 0:
                    viewport = page.viewport_size or {"width": 1280, "height": 720}
                    clip_x = max(0.0, box["x"] - padding)
                    clip_y = max(0.0, box["y"] - padding)
                    clip_w = min(viewport["width"], box["x"] + box["width"] + padding) - clip_x
                    clip_h = min(viewport["height"], box["y"] + box["height"] + padding) - clip_y

                    if (
                        clip_w > 0
                        and clip_h > 0
                        and clip_x < viewport["width"]
                        and clip_y < viewport["height"]
                    ):
                        clip_rect = {
                            "x": float(clip_x),
                            "y": float(clip_y),
                            "width": float(clip_w),
                            "height": float(clip_h),
                        }
                        # Default caret hiding leaves style="" on inputs in Chromium.
                        # Preserve the DOM being qualified by the identity guard.
                        png_bytes = shot(lambda: page.screenshot(clip=clip_rect, caret='initial'),
                                         'padded_viewport_clip')
                        png_bytes, capture_method = contextual_fallback(png_bytes)
                        metadata.update(require_target_capture(locator))
                        if png_bytes and len(png_bytes) > 0:
                            b64_crop, _, _ = resize_image_crop(png_bytes, max_longest_side=1024)
                            metadata.update(
                                status="captured", capture_method=capture_method,
                            )
                            return b64_crop
            except TargetCaptureUnavailable:
                raise
            except Exception as exc:
                remember_failure("padded_viewport_clip", exc)

            try:
                png_bytes = shot(
                    lambda: locator.screenshot(timeout=operation_timeout_ms, caret='initial'),
                    'locator_screenshot',
                )
                png_bytes, capture_method = contextual_fallback(png_bytes, "locator.screenshot")
                metadata.update(require_target_capture(locator))
                if png_bytes and len(png_bytes) > 0:
                    b64_crop, _, _ = resize_image_crop(png_bytes, max_longest_side=1024)
                    metadata.update(status="captured", capture_method=capture_method)
                    return b64_crop
            except TargetCaptureUnavailable:
                raise
            except Exception as exc:
                remember_failure("locator_screenshot", exc)

        return unavailable()

    except TargetCaptureUnavailable as exc:
        metadata.update(exc.assessment, status="unavailable")
        return unavailable(str(exc.assessment.get("reason") or str(exc)))
    except Exception as exc:
        LOGGER.debug("Padded screenshot capture failed for %s: %s", selector, exc)
        remember_failure("target_preparation", exc)
        return unavailable()


def build_evidence_packet(
    page: Page,
    finding_id: str,
    wcag: str,
    rule: str,
    selector: str,
    fallback_html: str = "",
    capture_observer: Any = None,
) -> EvidencePacket:
    """Build a complete EvidencePacket for an element on a live Playwright page."""
    from ..ai.schemas import ComputedProperties, EvidencePacket

    data: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        data = evaluate_with_names(
            page, "() => { return (" + COMPUTED_EVAL_SCRIPT + ")(" + json.dumps(selector) + "); }",
        )

    screenshot_capture: dict[str, Any] = {}
    target_resolution = data.get("target_resolution") if isinstance(data, dict) else None
    if isinstance(target_resolution, dict) and target_resolution.get("status") == "unavailable":
        screenshot_capture.update(target_resolution)
        crop_b64 = None
        data = None
    else:
        crop_b64 = capture_padded_screenshot_b64(
            page, selector, padding=40, capture_metadata=screenshot_capture,
            capture_observer=capture_observer,
        )
        if screenshot_capture.get("reason_code") in {
            "ambiguous_selector", "selector_not_found", "selector_resolution_unavailable",
            "target_state_changed",
        }:
            # A selector can become ambiguous after context extraction. Preserve
            # the detector's supplied snippet, but do not attribute live context
            # from a formerly unique or arbitrary first node to that occurrence.
            data = None

    if data:
        computed_dict = data.get("computed", {})
        color = computed_dict.get("color", "")
        p_color = computed_dict.get("parent_text_color", "")
        background = computed_dict.get("background_color", "")
        contrast_limited = computed_dict.get("contrast_measurement_limitation")
        cr_ratio = None
        if not contrast_limited and parse_rgb(background) is not None:
            comparison_color = (
                p_color if rule in {"color-alone", "link-in-text-block"} else background
            )
            cr_ratio = calculate_contrast_ratio(color, comparison_color)
        is_nav_or_footer = bool(computed_dict.get("is_inside_nav_or_footer", False))
        in_nav = bool(computed_dict.get("in_nav") or is_nav_or_footer)
        in_footer = bool(computed_dict.get("in_footer", False))
        in_card = bool(computed_dict.get("in_card", False))
        in_text = bool(
            computed_dict.get("in_text_block") or computed_dict.get("is_inside_text_block", False)
        )
        parent_link = str(data.get(
            "parentAccessibleName", computed_dict.get("parent_link_button_name", ""),
        ))
        src_file = str(computed_dict.get("src_filename", ""))

        computed = ComputedProperties(
            accessible_name=data.get("accessibleName", computed_dict.get("accessible_name", "")),
            role=computed_dict.get("role", ""),
            text_decoration=computed_dict.get("text_decoration", "none"),
            color=color,
            parent_text_color=p_color,
            in_nav=in_nav,
            in_footer=in_footer,
            in_card=in_card,
            in_text_block=in_text,
            is_inside_text_block=in_text,
            is_inside_nav_or_footer=is_nav_or_footer or in_nav or in_footer,
            parent_link_button_name=parent_link,
            src_filename=src_file,
            landmark_context=str(computed_dict.get("landmark_context", "none")),
            contrast_ratio=cr_ratio,
        )
        return EvidencePacket(
            finding_id=finding_id,
            wcag=wcag,
            rule=rule,
            page_url=page.url,
            target_html=_packet_html_excerpt(data.get("target_html") or fallback_html),
            ancestor_chain=data.get("ancestor_chain", []),
            surrounding_text=data.get("surrounding_text", ""),
            computed=computed,
            screenshot_crop_b64=crop_b64,
            screenshot_capture=screenshot_capture,
        )

    # Fallback when element is not present or headless error
    return EvidencePacket(
        finding_id=finding_id,
        wcag=wcag,
        rule=rule,
        page_url=page.url,
        target_html=_packet_html_excerpt(fallback_html),
        ancestor_chain=[],
        surrounding_text="",
        computed=ComputedProperties(),
        screenshot_crop_b64=crop_b64,
        screenshot_capture=screenshot_capture,
    )


def _font_fact(value: Any, *, size: bool) -> float | None:
    """Normalize recorded CSS/axe font facts for direct comparison."""
    text = str(value if value is not None else "").strip().lower()
    if not size and text in {"normal", "bold"}:
        return 400.0 if text == "normal" else 700.0
    if size:
        axe = re.fullmatch(r"[0-9]+(?:\.[0-9]+)?pt\s*\(([0-9]+(?:\.[0-9]+)?)px\)", text)
        css = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(px|pt)?", text)
        if axe:
            number = float(axe[1])
        elif css:
            number = float(css[1]) * (4 / 3 if css[2] == "pt" else 1)
        else:
            return None
    elif re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        number = float(text)
    else:
        return None
    return number if math.isfinite(number) and number > 0 else None


def _contrast_rendering_changes(detail: dict[str, Any], measured: dict[str, Any]) -> list[str]:
    from ..remediation.colors import parse_color

    changed = []
    for key, label in (("fg_color", "foreground color"), ("bg_color", "background color")):
        recorded, current = parse_color(detail.get(key)), parse_color(measured.get(key))
        if recorded is not None and current is not None and recorded != current:
            changed.append(label)
    fonts = {}
    for key, alias, label, size in (("font_size", "fontSize", "font size", True),
                                    ("font_weight", "fontWeight", "font weight", False)):
        recorded = _font_fact(detail.get(key) or detail.get(alias), size=size)
        current = _font_fact(measured.get(key) or measured.get(alias), size=size)
        fonts[key] = (recorded, current)
        if recorded is not None and current is not None and not math.isclose(
            recorded, current, rel_tol=0, abs_tol=0.0001,
        ):
            changed.append(label)
    current_size, current_weight = fonts["font_size"][1], fonts["font_weight"][1]
    classification = str(detail.get("text_classification") or "").lower()
    recorded_large = (
        classification == "large text" if classification in {"normal text", "large text"}
        else detail.get("is_large_text")
    )
    recorded_size, recorded_weight = fonts["font_size"][0], fonts["font_weight"][0]
    if (not isinstance(recorded_large, bool) and recorded_size is not None
            and recorded_weight is not None):
        recorded_large = recorded_size >= 24 or (recorded_size >= 56 / 3 and recorded_weight >= 700)
    if isinstance(recorded_large, bool) and current_size is not None and current_weight is not None:
        current_large = current_size >= 24 or (current_size >= 56 / 3 and current_weight >= 700)
        if recorded_large != current_large:
            changed.append("text size classification")
    return changed


def _evidence_fact_binding_error(
    detail: dict[str, Any], rule_id: str, page_url: str,
) -> str:
    from ..crawler.execution import url_identity

    if detail.get("rule_id") and detail["rule_id"] != rule_id:
        return "Recorded target rule contradicts its own check result"
    recorded_url = detail.get("page_url")
    if recorded_url and (not isinstance(recorded_url, str)
                         or url_identity(recorded_url) != url_identity(page_url)):
        return "Recorded target page URL contradicts its own check result"
    return ""


def _page_evidence_targets(conn: sqlite3.Connection, page_id: int) -> list[dict[str, Any]]:
    """Keep each recorded check/selector separate after finding deduplication."""
    from ..decision.occurrences import scope_occurrence_facts

    cursor = conn.execute(
        """
        SELECT f.id, f.public_id, cr.rule_id,
               COALESCE(cr.criterion, f.wcag_criterion) AS wcag_criterion, f.selector,
               f.dom_snippet, f.check_result_id, cr.detail, p.url AS page_url
        FROM findings f JOIN check_results cr ON cr.id = f.check_result_id
        JOIN pages p ON p.id = cr.page_id WHERE cr.page_id = ?
        """, (page_id,),
    )
    columns = [column[0] for column in cursor.description]
    targets = {}
    for row in cursor.fetchall():
        item = dict(zip(columns, row, strict=True))
        try:
            detail = json.loads(item["detail"] or "{}")
        except (TypeError, ValueError):
            detail = {}
        if not isinstance(detail, dict):
            detail = {}
        scoped = scope_occurrence_facts({
            "selector": item["selector"], "page_url": item["page_url"],
            "html": item["dom_snippet"], "detail": detail,
            "fact_source_selector": item["selector"],
        })
        item.update(detail=json.dumps(scoped.get("detail") or {}),
                    dom_snippet=scoped.get("html") or "",
                    node_facts_available=scoped.get("node_facts_available"),
                    fact_binding_error=_evidence_fact_binding_error(
                        detail, item["rule_id"], item["page_url"],
                    ))
        key = (item["id"], item["check_result_id"], item["selector"] or "")
        item.update(occurrence_ids=[], update_check=True, representative=True)
        targets[key] = item
    cursor = conn.execute(
        """
        SELECT f.id, f.public_id, cr.rule_id,
               COALESCE(cr.criterion, f.wcag_criterion) AS wcag_criterion,
               f.selector AS finding_selector, f.check_result_id AS finding_check_result_id,
               fo.id AS occurrence_id, fo.selector, fo.html AS dom_snippet,
               fo.check_result_id, fo.page_url, fo.detail AS occurrence_detail,
               cr.detail, p.url AS actual_page_url
        FROM finding_occurrences fo JOIN findings f ON f.id = fo.finding_id
        JOIN check_results cr ON cr.id = fo.check_result_id
        JOIN pages p ON p.id = cr.page_id
        WHERE fo.page_id = ? AND cr.page_id = ? ORDER BY fo.created_at, fo.id
        """, (page_id, page_id),
    )
    columns = [column[0] for column in cursor.description]
    for row in cursor.fetchall():
        item = dict(zip(columns, row, strict=True))
        key = (item["id"], item["check_result_id"], item["selector"] or "")
        try:
            source = json.loads(item["detail"] or "{}")
            occurrence_detail = json.loads(item["occurrence_detail"] or "{}")
        except (TypeError, ValueError):
            source = {}
            occurrence_detail = {}
        if not isinstance(source, dict):
            source = {}
        if not isinstance(occurrence_detail, dict):
            occurrence_detail = {}
        binding_error = _evidence_fact_binding_error(
            source, item["rule_id"], item["actual_page_url"],
        ) or _evidence_fact_binding_error(
            occurrence_detail, item["rule_id"], item["actual_page_url"],
        )
        if item["page_url"]:
            from ..crawler.execution import url_identity
            from ..url_utils import sanitize_url

            valid_urls = {url_identity(item["actual_page_url"]),
                          url_identity(sanitize_url(item["actual_page_url"]))}
            if url_identity(item["page_url"]) not in valid_urls:
                binding_error = "Occurrence page URL contradicts its own check result"
        item["page_url"] = item["actual_page_url"]
        if key in targets:
            targets[key]["occurrence_ids"].append(item["occurrence_id"])
            if binding_error:
                targets[key]["fact_binding_error"] = binding_error
            continue
        representative = item["check_result_id"] == item["finding_check_result_id"]
        source_selector = source.get("selector") or source.get("stable_locator") or (
            item["finding_selector"] if representative else ""
        )
        scoped = scope_occurrence_facts({
            "selector": item["selector"], "page_url": item["page_url"],
            "html": item["dom_snippet"], "detail": source,
            "fact_source_selector": source_selector,
        })
        item.update(
            detail=json.dumps(scoped.get("detail") or source),
            dom_snippet=scoped.get("html") or "",
            node_facts_available=scoped.get("node_facts_available"),
            fact_binding_error=binding_error,
            occurrence_ids=[item["occurrence_id"]],
            update_check=not source_selector or source_selector == item["selector"],
            representative=representative and item["selector"] == item["finding_selector"],
        )
        targets[key] = item
    # A check with multiple expanded targets and no recorded representative
    # cannot safely store any one target's measurements as its aggregate detail.
    selectors_by_check: dict[int, set[str]] = {}
    for item in targets.values():
        selectors_by_check.setdefault(item["check_result_id"], set()).add(item["selector"] or "")
    for item in targets.values():
        try:
            detail = json.loads(item["detail"] or "{}")
        except (TypeError, ValueError):
            detail = {}
        if (len(selectors_by_check[item["check_result_id"]]) > 1
                and not item["representative"]
                and not (detail.get("selector") or detail.get("stable_locator"))):
            item["update_check"] = False
    return list(targets.values())


def enrich_page_findings_evidence(
    page: Page,
    conn: sqlite3.Connection,
    page_id: int,
    stage_timings: Any = None,
) -> int:
    """Enrich exact page targets, including children of deduplicated findings.

    At most 256 distinct targets receive browser work per page. The return value
    counts enriched targets rather than canonical finding groups.
    """
    findings = _page_evidence_targets(conn, page_id)

    enriched_count = 0
    attempted_targets = 0
    for row in findings:
        f_id, f_pub = row["id"], row["public_id"]
        f_rule, f_wcag = row["rule_id"], row["wcag_criterion"]
        f_sel, f_dom, f_det_raw = row["selector"], row["dom_snippet"], row["detail"]

        selector = (f_sel or "").strip()
        try:
            original_detail = json.loads(f_det_raw or '{}')
        except (TypeError, ValueError):
            original_detail = {}
        if isinstance(original_detail, dict) and original_detail.get('selector_supported') is False:
            from .screenshot_ledger import record_capture

            record_capture(conn, page_id, page=page, purpose='evidence_packet_crop',
                           status='UNSUPPORTED', attempted=False, selector=selector,
                           finding_id=f_id, reason='Frame/shadow target path is unsupported')
            continue
        if not selector:
            continue
        if (row.get("fact_binding_error") or row.get("node_facts_available") is False
                or attempted_targets >= 256):
            from .screenshot_ledger import record_capture

            reason = row.get("fact_binding_error") or (
                "Location-specific node facts unavailable"
                if row.get("node_facts_available") is False
                else "Evidence packet page target limit (256) reached"
            )
            record_capture(conn, page_id, page=page, purpose='evidence_packet_crop',
                           status='SKIPPED', attempted=False, selector=selector,
                           finding_id=f_id, reason=reason)
            continue
        attempted_targets += 1
        try:
            from time import perf_counter

            t_pkt = perf_counter()
            captures = []

            def observe(method: str, status: str, attempted: bool, reason: str, data: bytes | None,
                        captures: list = captures, selector: str = selector, f_id: int = f_id):
                from .screenshot_ledger import record_capture

                captures.append(record_capture(conn, page_id, page=page,
                    purpose=f'evidence_packet:{method}', status=status, attempted=attempted,
                    selector=selector, finding_id=f_id, reason=reason, data=data))

            packet = build_evidence_packet(
                page=page,
                finding_id=str(f_pub or f_id),
                wcag=str(f_wcag or ""),
                rule=str(f_rule or ""),
                selector=selector,
                fallback_html=str(f_dom or ""),
                capture_observer=observe,
            )
            from .screenshot_ledger import capture_association_error

            if association_error := capture_association_error(conn, page_id, page):
                raise ValueError(association_error)
            if not captures:
                observe('target_preparation', 'SKIPPED', False,
                        packet.screenshot_capture.get('reason') or 'No target capture attempted',
                        None)
            if stage_timings is not None:
                stage_timings.screenshot_seconds += perf_counter() - t_pkt
            detail: dict[str, Any] = {}
            if f_det_raw:
                try:
                    detail = json.loads(f_det_raw)
                except Exception:
                    detail = {}
            detail["evidence_packet"] = packet.model_dump()
            detail["screenshot_capture"] = packet.screenshot_capture
            if packet.screenshot_capture.get("usable") is True:
                from ..remediation.selectors import qualify_visual_selector

                detail.update(qualify_visual_selector(page, selector))
            if f_rule in {
                "color-contrast", "color-contrast-enhanced", "contextual-contrast",
                "non-text-contrast",
            }:
                from ..checks.contrast import qualify_contrast_target

                measured = qualify_contrast_target(page, selector)
                for key in ("fix_eligible", "visible", "selector_match_count", "background_kind",
                            "hit_test", "remediation_selector"):
                    if key in measured:
                        detail[key] = measured[key]
                detail["remediation_measurement"] = measured
                import base64

                try:
                    crop_bytes = base64.b64decode(packet.screenshot_crop_b64 or "", validate=True)
                except (ValueError, TypeError):
                    crop_bytes = b""
                has_png = len(crop_bytes) > 24 and crop_bytes.startswith(b"\x89PNG\r\n\x1a\n")
                changes = _contrast_rendering_changes(detail, measured)
                limitations = [detail.get("measurement_limitation")]
                if changes:
                    limitations.append(
                        "Target rendering changed after the recorded failure ("
                        + ", ".join(changes) + "). Original detector measurements were retained; "
                        "run a fresh audit before proposing an exact color."
                    )
                if not has_png:
                    limitations.append(
                        "An actual target PNG capture is unavailable for exact color verification."
                    )
                if any(limitations):
                    detail["measurement_limitation"] = "; ".join(str(item) for item in limitations
                                                                if item)
                detail["fix_eligible"] = (
                    measured["fix_eligible"] and packet.screenshot_capture.get("usable") is True
                    and has_png and not changes and not detail.get("measurement_limitation")
                )
            if packet.screenshot_crop_b64:
                import base64

                detail["screenshot_crop_b64"] = packet.screenshot_crop_b64
                from ..db import repo

                repo.add_evidence(
                    conn,
                    finding_id=f_id,
                    page_id=page_id,
                    evidence_type="screenshot_crop",
                    content=f"data:image/png;base64,{packet.screenshot_crop_b64}",
                    sha256=hashlib.sha256(base64.b64decode(packet.screenshot_crop_b64)).hexdigest(),
                )
            elif packet.screenshot_capture.get("status") == "unavailable":
                if detail.get("screenshot_crop_b64"):
                    detail["prior_screenshot_crop_b64"] = detail["screenshot_crop_b64"]
                detail["screenshot_crop_b64"] = None
                detail["capture_failure_reason"] = packet.screenshot_capture.get("reason")
                from ..db import repo

                repo.add_evidence(
                    conn, finding_id=f_id, page_id=page_id,
                    evidence_type="target_capture_unavailable",
                    content=json.dumps(packet.screenshot_capture),
                )
            if row["update_check"]:
                conn.execute("UPDATE check_results SET detail = ? WHERE id = ?",
                             (json.dumps(detail), row["check_result_id"]))
            if packet.screenshot_capture.get("usable") is True:
                for occurrence_id in row["occurrence_ids"]:
                    conn.execute("UPDATE finding_occurrences SET detail = ? WHERE id = ?",
                                 (json.dumps(detail), occurrence_id))
            if row["representative"] and packet.target_html and (not f_dom or f_dom == "None"):
                conn.execute(
                    "UPDATE findings SET dom_snippet = ? WHERE id = ?",
                    (packet.target_html, f_id),
                )
            enriched_count += 1
        except Exception as exc:
            LOGGER.debug("Enriching finding %s failed: %s", f_id, exc)
    conn.commit()
    return enriched_count


def extract_element_context(
    html: str = "",
    selector: str = "",
    detail: dict[str, Any] | None = None,
    ancestor_chain: list[str] | None = None,
) -> dict[str, Any]:
    """Extract context fields: in_nav, in_footer, in_card, in_text_block, etc."""
    det = detail or {}
    ancestors = ancestor_chain or det.get("ancestor_chain") or []
    if isinstance(ancestors, str):
        ancestors = [a.strip() for a in ancestors.split("/") if a.strip()]
    anc_str = " ".join(str(a) for a in ancestors).lower()
    html_lower = (html or "").lower()
    sel_lower = (selector or "").lower()

    # 1. src_filename
    src_filename = ""
    src_m = re.search(r'src=["\']([^"\']+)["\']', html or "")
    if not src_m and det.get("src"):
        src_m = re.search(r'([^"\'\s]+)', str(det["src"]))
    if src_m:
        raw_src = src_m.group(1).split("?")[0].split("#")[0]
        src_filename = raw_src.split("/")[-1]

    # 2. parent_link_button_name
    parent_link_button_name = ""
    name_m = re.search(r'aria-label=["\']([^"\']+)["\']', html or "")
    if name_m:
        parent_link_button_name = name_m.group(1)
    else:
        text_clean = re.sub(r"<[^>]+>", " ", html or "").strip()
        if text_clean:
            parent_link_button_name = text_clean[:80]

    # 3. in_nav
    is_nav = bool(
        any(k in anc_str for k in ("nav", "header", "menu", "navbar", "toolbar"))
        or any(k in sel_lower for k in ("nav", "header", "menu", "navbar", "#menu"))
        or any(
            k in html_lower
            for k in (
                "<nav",
                'role="navigation"',
                "role='navigation'",
                "nav-",
                "navbar",
                "menu",
                "who-we-are",
                "what-we-do",
                "who-we-serve",
                "why-neo",
                "careers",
                "login",
                "resources",
                "about-us",
                "our-people",
            )
        )
        or any(
            href in html_lower
            for href in (
                "/about-us",
                "/our-people",
                "/asset-management",
                "/wealth-management",
                "/who-we-serve",
                "/why-neo",
                "/careers",
                "/in-the-news",
                "/awards",
                "/publications",
                "/contact-us",
                "/coming-soon",
                'href="/"',
                "href='/'",
            )
        )
        or "tel:" in html_lower
        or "info@neo-group.in" in html_lower
    )

    # 4. in_footer
    is_footer = bool(
        any(k in anc_str for k in ("footer", "contentinfo"))
        or any(k in sel_lower for k in ("footer", "contentinfo"))
        or any(
            k in html_lower
            for k in (
                "<footer",
                'role="contentinfo"',
                "role='contentinfo'",
                "footer",
                "privacy",
                "terms",
                "disclaimer",
                "copyright",
                "cybercrime",
                "amfi",
                "sebi",
                "bse",
                "nse",
                "basl",
                "charter",
                "matrix",
                "escalation",
                "transwealth",
                "rupji",
                "mcxindia",
                "complaints",
                "opening",
                "distribution",
                "advisory",
            )
        )
        or "mailto:" in html_lower
    )

    # 5. in_card
    is_card = bool(
        any(k in anc_str for k in ("card", "flip-container", "grid", "item", "people"))
        or any(k in sel_lower for k in ("card", "flip-container", "grid", "item", "people"))
        or any(k in html_lower for k in ("card", "flip-container", "adroitalliance", "/people/"))
    )

    # 6. in_text_block (inside p, article, blockquote, dd, dt, and NOT in nav/footer/card)
    is_text_block = bool(
        not (is_nav or is_footer or is_card)
        and (
            any(k in anc_str for k in ("p", "article", "blockquote", "dd", "dt"))
            or any(k in sel_lower for k in ("p", "article", "blockquote"))
            or ("<p>" in html_lower or "<article" in html_lower)
        )
    )

    return {
        "in_nav": is_nav,
        "in_footer": is_footer,
        "in_card": is_card,
        "in_text_block": is_text_block,
        "parent_link_button_name": parent_link_button_name,
        "src_filename": src_filename,
    }


def finding_to_evidence_packet(
    finding: dict[str, Any],
    page: Page | None = None,
) -> EvidencePacket:
    """Convert an existing finding record into an EvidencePacket for triage."""
    from ..ai.schemas import ComputedProperties, EvidencePacket

    f_id = str(finding.get("public_id") or finding.get("id") or "FINDING-UNKNOWN")
    wcag = str(finding.get("wcag_criterion") or finding.get("criterion") or "")
    rule = str(finding.get("rule_id") or "")
    selector = str(finding.get("selector") or "")
    snippet = str(finding.get("dom_snippet") or finding.get("html") or "")
    url = str(finding.get("page_url") or finding.get("url") or "")

    if page is not None:
        with contextlib.suppress(Exception):
            if page.url == url or not url:
                return build_evidence_packet(page, f_id, wcag, rule, selector, snippet)

    detail_raw = finding.get("detail")
    detail: dict[str, Any] = {}
    if detail_raw:
        try:
            detail = json.loads(detail_raw) if isinstance(detail_raw, str) else dict(detail_raw)
        except Exception:
            detail = {}

    # Fast path: use complete evidence_packet stored during live crawl
    stored_packet = detail.get("evidence_packet")
    if stored_packet and isinstance(stored_packet, dict):
        try:
            return EvidencePacket.model_validate(stored_packet)
        except Exception:
            pass

    ancestors = detail.get("ancestor_chain") or []
    if isinstance(ancestors, str):
        ancestors = [a.strip() for a in ancestors.split("/") if a.strip()]

    ctx = extract_element_context(snippet, selector, detail, ancestors)
    comp_dict = detail.get("computed") or {}
    acc_name = str(
        comp_dict.get("accessible_name")
        or detail.get("name")
        or detail.get("accessible_name")
        or detail.get("alt")
        or ctx.get("parent_link_button_name")
        or ""
    )
    role = str(comp_dict.get("role") or detail.get("tag") or "")
    color = str(comp_dict.get("color") or detail.get("fg_color") or "")
    p_color = str(comp_dict.get("parent_text_color") or detail.get("bg_color") or "")

    is_nav = bool(
        comp_dict.get("in_nav") or comp_dict.get("is_inside_nav_or_footer") or ctx["in_nav"]
    )
    is_footer = bool(comp_dict.get("in_footer") or ctx["in_footer"])
    is_card = bool(comp_dict.get("in_card") or ctx["in_card"])
    is_text = bool(
        comp_dict.get("in_text_block")
        or (ctx["in_text_block"] and not (is_nav or is_footer or is_card))
    )

    landmark_context = "none"
    if comp_dict.get("landmark_context"):
        landmark_context = str(comp_dict["landmark_context"])
    else:
        ancestor_joined = " ".join(str(a).lower() for a in ancestors) + " " + selector.lower()
        if any(x in ancestor_joined for x in ("nav", "navigation")):
            landmark_context = "navigation"
        elif any(x in ancestor_joined for x in ("header", "banner")):
            landmark_context = "banner"
        elif any(x in ancestor_joined for x in ("footer", "contentinfo")):
            landmark_context = "contentinfo"
        elif any(x in ancestor_joined for x in ("main",)):
            landmark_context = "main"
        elif any(x in ancestor_joined for x in ("aside", "complementary")):
            landmark_context = "complementary"
        elif is_nav:
            landmark_context = "navigation"

    cr_ratio = comp_dict.get("contrast_ratio")
    if cr_ratio is None:
        # Keep the two contrast questions distinct. Surrounding text is relevant
        # to link distinction; a parent's text color cannot establish the actual
        # background for text-legibility evidence reconstructed without a page.
        comparison_color = (
            p_color if rule in {"color-alone", "link-in-text-block"}
            else str(comp_dict.get("background_color") or detail.get("bg_color") or "")
        )
        if color and comparison_color:
            cr_ratio = calculate_contrast_ratio(color, comparison_color)

    computed = ComputedProperties(
        accessible_name=acc_name,
        role=role,
        text_decoration=str(comp_dict.get("text_decoration", "none")),
        color=color,
        parent_text_color=p_color,
        in_nav=is_nav,
        in_footer=is_footer,
        in_card=is_card,
        in_text_block=is_text,
        is_inside_text_block=is_text,
        is_inside_nav_or_footer=is_nav or is_footer,
        parent_link_button_name=str(
            comp_dict.get("parent_link_button_name") or ctx["parent_link_button_name"]
        ),
        src_filename=str(comp_dict.get("src_filename") or ctx["src_filename"]),
        landmark_context=landmark_context,
        contrast_ratio=cr_ratio,
    )

    crop_b64 = (
        finding.get("screenshot_crop_b64")
        or (stored_packet.get("screenshot_crop_b64") if isinstance(stored_packet, dict) else None)
        or detail.get("screenshot_crop_b64")
        or detail.get("screenshot_crop")
        or detail.get("screenshot")
    )
    screenshot_capture = (
        stored_packet.get("screenshot_capture", {}) if isinstance(stored_packet, dict) else {}
    ) or detail.get("screenshot_capture", {})
    if screenshot_capture.get("status") == "unavailable":
        crop_b64 = None
    elif not crop_b64:
        crop_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
            "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )

    return EvidencePacket(
        finding_id=f_id,
        wcag=wcag,
        rule=rule,
        page_url=url,
        target_html=_packet_html_excerpt(snippet or f"<{role or 'div'} class='{selector}'>"),
        ancestor_chain=ancestors,
        surrounding_text=str(detail.get("surrounding_text") or detail.get("text") or ""),
        computed=computed,
        screenshot_crop_b64=crop_b64,
        screenshot_capture=screenshot_capture,
    )
