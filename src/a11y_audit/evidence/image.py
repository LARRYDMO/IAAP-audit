"""Validation and pixel processing helpers for captured image evidence."""

from __future__ import annotations

import base64
import contextlib
import io
import logging
import math
import re
import struct
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urljoin, urlparse

from PIL import Image

if TYPE_CHECKING:
    from playwright.sync_api import Page

LOGGER = logging.getLogger(__name__)

# The 32×32 DCT always uses the same eight basis vectors on both axes.
_DCT_BASIS = tuple(
    tuple(math.cos((2 * x + 1) * u * math.pi / 64.0) for x in range(32))
    for u in range(8)
)
_DCT_Y = tuple(vector * 32 for vector in _DCT_BASIS)


class ImageCaptureResult(NamedTuple):
    """Result of capturing pixels from an element."""

    crop_b64: str | None
    phash: str
    pixels_captured: bool
    capture_method: str
    failure_reason: str
    byte_size: int = 0
    is_non_blank: bool = False
    methods_tried: list[str] = []


def is_crop_non_blank(image_input: bytes | str | Image.Image) -> bool:
    """Validate that an image crop is non-blank (has dimensions and is not fully transparent)."""
    try:
        img, _ = decode_image_bytes(image_input)
        if img.width <= 0 or img.height <= 0:
            return False
        if img.mode in ("RGBA", "LA"):
            alpha = img.getchannel("A")
            extrema = alpha.getextrema()
            if extrema == (0, 0):
                return False  # Fully transparent
        return True
    except Exception:
        return False


def is_sufficient_image_crop(crop_b64: str | None, minimum_dimension: int = 8) -> bool:
    """Validate that an image crop contains decodable PNG pixels of useful size."""
    if not crop_b64:
        return False
    encoded = crop_b64.strip()
    if encoded.startswith("data:image/"):
        encoded = encoded.split(",", 1)[1]
    try:
        image_bytes = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError):
        return False
    if (
        len(image_bytes) < 40
        or image_bytes[:8] != b"\x89PNG\r\n\x1a\n"
        or b"IDAT" not in image_bytes
        or not image_bytes.endswith(b"IEND\xaeB`\x82")
    ):
        return False
    width, height = struct.unpack(">II", image_bytes[16:24])
    return width >= minimum_dimension and height >= minimum_dimension


def decode_image_bytes(image_input: bytes | str | Image.Image) -> tuple[Image.Image, bytes]:
    """Decode image input into a PIL Image and raw bytes."""
    if isinstance(image_input, Image.Image):
        buf = io.BytesIO()
        image_input.save(buf, format="PNG")
        return image_input, buf.getvalue()

    if isinstance(image_input, str):
        clean_str = image_input.strip()
        if clean_str.startswith("data:image/"):
            clean_str = clean_str.split(",", 1)[1]
        raw_bytes = base64.b64decode(clean_str)
    else:
        raw_bytes = image_input

    img = Image.open(io.BytesIO(raw_bytes))
    return img, raw_bytes


def resize_image_crop(
    image_input: bytes | str | Image.Image,
    max_longest_side: int = 768,
) -> tuple[str, int, int]:
    """Resize image so its longest side is at most max_longest_side (default 768).

    Returns (base64_png, width, height).
    """
    img, _ = decode_image_bytes(image_input)
    w, h = img.size
    if max(w, h) > max_longest_side:
        ratio = max_longest_side / float(max(w, h))
        new_w = max(1, int(round(w * ratio)))
        new_h = max(1, int(round(h * ratio)))
        img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        w, h = img.size

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    out_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return out_b64, w, h


def compute_phash(image_input: bytes | str | Image.Image) -> str:
    """Compute a canonical 64-bit DCT perceptual hash (pHash) formatted as 16 hex chars.

    Returns an empty string if the image cannot be decoded or is invalid.
    """
    try:
        img, _ = decode_image_bytes(image_input)
        # 1. Grayscale & resize to 32x32
        gray_32 = img.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
        get_data_fn = getattr(gray_32, "get_flattened_data", gray_32.getdata)
        pixels = list(get_data_fn())

        # 2. 2D DCT for 8x8 low frequency coefficients
        dct: list[float] = []
        columns = [pixels[x::32] for x in range(32)]
        for basis_x in _DCT_BASIS:
            # Keep x-major summation and multiplication order bit-for-bit:
            # tiny rounding changes near the median would invalidate cache keys.
            weighted = [
                pixel * cos_x
                for column, cos_x in zip(columns, basis_x, strict=True)
                for pixel in column
            ]
            for basis_y in _DCT_Y:
                sum_val = 0.0
                for pixel_x, cos_y in zip(weighted, basis_y, strict=True):
                    sum_val += pixel_x * cos_y
                dct.append(sum_val)

        # 3. Median excluding DC (u=0, v=0)
        vals = dct[1:]
        vals_sorted = sorted(vals)
        median = vals_sorted[len(vals_sorted) // 2]

        # 4. 64-bit hash
        bits = 0
        for i, val in enumerate(dct):
            if val > median:
                bits |= 1 << (63 - i)
        return f"{bits:016x}"
    except Exception:
        return ""


def _fetch_image_bytes(page: Any, url: str, authorized: set[str] | None = None) -> bytes:
    """Bound and authorize direct image fetches; rendered/browser fallbacks stay local."""
    from ..crawler.safe_fetch import FetchError, fetch_bytes

    page_host = urlparse(str(getattr(page, "url", "") or "")).hostname
    allowed = authorized if authorized is not None else ({page_host} if page_host else set())
    fetched = fetch_bytes(url, allowed, max_bytes=10 * 1024 * 1024, timeout_seconds=5, page=page)
    if fetched.content_type and not (
        fetched.content_type.startswith("image/")
        or fetched.content_type in {"application/octet-stream", "binary/octet-stream"}
    ):
        raise FetchError("response is not an image resource")
    return fetched.content


def capture_element_pixels(
    page: Page,
    selector: str,
    *,
    src: str = "",
    tag_name: str = "img",
    is_svg: bool = False,
    is_bg: bool = False,
    padding: int = 8,
    max_longest_side: int = 768,
    authorized: set[str] | None = None,
) -> ImageCaptureResult:
    """Associate an image asset only with one unchanged original DOM target."""
    from .capture import (
        TargetCaptureUnavailable,
        guard_target_capture,
        require_unique_target,
        temporary_evidence_redaction,
    )

    try:
        locator = page.locator(selector)
        require_unique_target(locator)
        with temporary_evidence_redaction(page), guard_target_capture(locator):
            return _capture_element_pixels(
                page, selector, src=src, tag_name=tag_name, is_svg=is_svg, is_bg=is_bg,
                padding=padding, max_longest_side=max_longest_side, authorized=authorized)
    except TargetCaptureUnavailable as exc:
        return ImageCaptureResult(None, "", False, "target_unavailable", str(exc))
    except Exception as exc:
        return ImageCaptureResult(None, "", False, "target_unavailable",
                                  f"Target could not be qualified: {type(exc).__name__}: {exc}")


def _capture_element_pixels(
    page: Page,
    selector: str,
    *,
    src: str = "",
    tag_name: str = "img",
    is_svg: bool = False,
    is_bg: bool = False,
    padding: int = 8,
    max_longest_side: int = 768,
    authorized: set[str] | None = None,
) -> ImageCaptureResult:
    """Capture real pixels for an <img>, <svg>, <canvas>, or CSS background element.

    Strategies supported:
    - <img>: data URL / direct request / canvas extraction / locator.screenshot / clip
    - <svg>: element screenshot / canvas rasterization
    - CSS background: url() request / element screenshot

    Resizes longest side to at most max_longest_side (default 1024) and computes pHash.
    Returns ImageCaptureResult with base64 crop, hash, success status, and metadata.
    """
    sel = (selector or "").strip()
    if not sel or sel in {"element", "none", "None"}:
        return ImageCaptureResult(
            crop_b64=None,
            phash="",
            pixels_captured=False,
            capture_method="none",
            failure_reason="Invalid or missing selector",
            byte_size=0,
            is_non_blank=False,
            methods_tried=[],
        )

    # Inspect element in DOM if selector is available
    meta: dict[str, Any] = {}
    locator = None
    try:
        locator = page.locator(sel)
        meta = locator.evaluate(
            """(el) => {
                const tag = el.tagName.toLowerCase();
                const srcAttr = el.getAttribute('src') || el.src || '';
                const style = window.getComputedStyle(el);
                const bg = style.backgroundImage || '';
                const alt = el.getAttribute('alt') || '';
                const cls = typeof el.className === 'string' ? el.className : '';
                const rect = el.getBoundingClientRect();
                let hidden = el.hasAttribute('hidden') ||
                    style.display === 'none' ||
                    style.visibility === 'hidden' ||
                    parseFloat(style.opacity || '1') === 0 ||
                    rect.width <= 0 ||
                    rect.height <= 0;
                let ancestor = el.parentElement;
                while (ancestor && !hidden) {
                    const ancestorStyle = window.getComputedStyle(ancestor);
                    hidden = ancestor.hasAttribute('hidden') ||
                        ancestorStyle.display === 'none' ||
                        ancestorStyle.visibility === 'hidden' ||
                        parseFloat(ancestorStyle.opacity || '1') === 0;
                    ancestor = ancestor.parentElement;
                }
                return {
                    tag: tag,
                    src: srcAttr,
                    bg: bg,
                    alt: alt,
                    cls: cls,
                    hidden: hidden,
                    ariaHidden: el.getAttribute('aria-hidden') === 'true',
                    width: rect.width,
                    height: rect.height,
                    naturalWidth: el.naturalWidth || 0,
                    naturalHeight: el.naturalHeight || 0,
                    isSvg: tag === 'svg' || srcAttr.endsWith('.svg'),
                    isBg: bg && bg !== 'none' && bg.includes('url(')
                };
            }""",
            timeout=1500,
        )
    except Exception as exc:
        LOGGER.debug("DOM probe for selector '%s' failed: %s", sel, exc)

    resolved_tag = str(meta.get("tag") or tag_name or "img").lower()
    resolved_src = str(meta.get("src") or src or "").strip()
    resolved_is_svg = bool(meta.get("isSvg") or is_svg or resolved_tag == "svg")
    resolved_is_bg = bool(meta.get("isBg") or is_bg)
    resolved_bg = str(meta.get("bg") or "")

    raw_bytes: bytes | None = None
    method_used = "none"
    error_details: list[str] = []
    methods_tried: list[str] = []

    rect_w = float(meta.get("width") or 0)
    rect_h = float(meta.get("height") or 0)
    nat_w = float(meta.get("naturalWidth") or 0)
    nat_h = float(meta.get("naturalHeight") or 0)
    is_tiny = (
        (0 < rect_w <= 2)
        or (0 < rect_h <= 2)
        or (nat_w > 0 and nat_h > 0 and (nat_w <= 2 or nat_h <= 2))
    )
    if meta.get("hidden") or meta.get("ariaHidden") or is_tiny:
        capture_method = "tiny_or_hidden_element" if is_tiny else "hidden_element"
        reason = (
            f"Element '{sel}' is a spacer/divider (<=2px) and skipped before capture"
            if is_tiny
            else f"Element '{sel}' is hidden or has no rendered area"
        )
        return ImageCaptureResult(
            crop_b64=None,
            phash="",
            pixels_captured=False,
            capture_method=capture_method,
            failure_reason=reason,
            byte_size=0,
            is_non_blank=False,
            methods_tried=[],
        )

    # 1. Pre-handling for <img> with lazy loading: scroll into view and trigger decode
    decode_pending = False
    if locator is not None:
        with contextlib.suppress(Exception):
            locator.scroll_into_view_if_needed(timeout=1500)
        if resolved_tag == "img":
            with contextlib.suppress(Exception):
                # The locator timeout only bounds resolution. A promise returned
                # from page code can otherwise keep this scan waiting indefinitely.
                decode_pending = locator.evaluate(
                    """async (img) => {
                        if (!img.complete || img.naturalWidth === 0) {
                            try {
                                return await Promise.race([
                                    img.decode().then(() => false),
                                    new Promise(done => setTimeout(() => done(true), 1500))
                                ]);
                            } catch (e) {}
                        }
                        return false;
                    }""",
                    timeout=1500,
                ) is True

    # 2. Strategy for <svg>: prefer locator.screenshot
    if resolved_is_svg and locator is not None and not decode_pending:
        methods_tried.append("canvas/SVG screenshot")
        try:
            raw_bytes = locator.screenshot(timeout=3000)
            if raw_bytes and len(raw_bytes) > 40:
                method_used = "svg_screenshot"
        except Exception as e:
            error_details.append(f"svg_screenshot failed: {e}")

    # 3. Strategy for <img>: direct HTTP request or data URL ("img request")
    if not raw_bytes and not resolved_is_svg and resolved_src:
        if "img request" not in methods_tried:
            methods_tried.append("img request")
        if resolved_src.startswith("data:image/"):
            try:
                comma = resolved_src.find(",")
                if comma != -1:
                    decoded = base64.b64decode(resolved_src[comma + 1 :])
                    if decoded and is_crop_non_blank(decoded):
                        raw_bytes = decoded
                        method_used = "data_url"
                    else:
                        error_details.append(
                            "data_url was blank; falling back to element screenshot"
                        )
            except Exception as e:
                error_details.append(f"data_url failed: {e}")
        elif resolved_src.startswith(("http://", "https://", "/")):
            try:
                base_page_url = getattr(page, "url", "") or ""
                target_url = urljoin(base_page_url, resolved_src)
                raw_bytes = _fetch_image_bytes(page, target_url, authorized)
                method_used = "http_request"
            except Exception:
                error_details.append("img request blocked, invalid, or exceeded transport limits")

    # 4. Strategy for CSS Background: attempt request if url(...) is present
    if not raw_bytes and resolved_is_bg and resolved_bg:
        if "CSS background" not in methods_tried:
            methods_tried.append("CSS background")
        url_match = re.search(r'url\s*\(\s*["\']?(.*?)["\']?\s*\)', resolved_bg)
        if url_match:
            bg_url = url_match.group(1).strip()
            if bg_url.startswith("data:image/"):
                try:
                    comma = bg_url.find(",")
                    if comma != -1:
                        raw_bytes = base64.b64decode(bg_url[comma + 1 :])
                        method_used = "CSS background"
                except Exception as e:
                    error_details.append(f"css_background data_url failed: {e}")
            elif bg_url.startswith(("http://", "https://", "/")):
                try:
                    base_page_url = getattr(page, "url", "") or ""
                    target_url = urljoin(base_page_url, bg_url)
                    raw_bytes = _fetch_image_bytes(page, target_url, authorized)
                    method_used = "CSS background"
                except Exception:
                    error_details.append("CSS image blocked, invalid, or exceeded transport limits")

    # 5. Canvas extraction fallback for <img> ("canvas/SVG screenshot")
    if not raw_bytes and decode_pending and locator is not None:
        # A request fallback may have given a lazy image time to finish.
        with contextlib.suppress(Exception):
            decode_pending = not locator.evaluate(
                "img => img.complete && img.naturalWidth > 0", timeout=1500,
            )
    if not raw_bytes and resolved_tag == "img" and locator is not None and not decode_pending:
        if "canvas/SVG screenshot" not in methods_tried:
            methods_tried.append("canvas/SVG screenshot")
        try:
            canvas_b64 = locator.evaluate(
                """(img) => {
                    try {
                        const w = img.naturalWidth || img.width || 0;
                        const h = img.naturalHeight || img.height || 0;
                        if (w <= 0 || h <= 0) return null;
                        const canvas = document.createElement('canvas');
                        canvas.width = w;
                        canvas.height = h;
                        const ctx = canvas.getContext('2d');
                        ctx.drawImage(img, 0, 0);
                        return canvas.toDataURL('image/png');
                    } catch (e) {
                        return null;
                    }
                }""",
                timeout=1500,
            )
            if canvas_b64 and "base64," in canvas_b64:
                raw_bytes = base64.b64decode(canvas_b64.split("base64,", 1)[1])
                method_used = "canvas/SVG screenshot"
        except Exception as e:
            error_details.append(f"canvas_extract failed: {e}")

    # 6. Element screenshot fallback (locator.screenshot)
    box = None
    if not raw_bytes and decode_pending:
        error_details.append("Image decode timed out; a pending placeholder cannot be evidence")
    if not raw_bytes and locator is not None and not decode_pending:
        if "element screenshot" not in methods_tried:
            methods_tried.append("element screenshot")
        try:
            with contextlib.suppress(Exception):
                locator.scroll_into_view_if_needed(timeout=1000)
            with contextlib.suppress(Exception):
                box = locator.bounding_box(timeout=1000)

            raw_bytes = locator.screenshot(timeout=2500)
            if raw_bytes and len(raw_bytes) > 40:
                method_used = "element screenshot"
        except Exception as e:
            error_details.append(f"element screenshot failed: {e}")

        # Viewport clip fallback if locator.screenshot failed but bounding box exists
        if not raw_bytes and box and box["width"] > 0 and box["height"] > 0:
            try:
                viewport = page.viewport_size or {"width": 1280, "height": 720}
                clip_x = max(0.0, box["x"] - padding)
                clip_y = max(0.0, box["y"] - padding)
                clip_w = min(float(viewport["width"] - clip_x), box["width"] + (padding * 2))
                clip_h = min(float(viewport["height"] - clip_y), box["height"] + (padding * 2))
                if clip_w > 0 and clip_h > 0:
                    raw_bytes = page.screenshot(
                        clip={
                            "x": clip_x,
                            "y": clip_y,
                            "width": clip_w,
                            "height": clip_h,
                        },
                        timeout=2500,
                    )
                    if raw_bytes and len(raw_bytes) > 40:
                        method_used = "element screenshot"
            except Exception as e:
                error_details.append(f"viewport_clip failed: {e}")

    # If no raw bytes captured, return failure result with explicit logged reasons
    if not raw_bytes:
        failure_msg = (
            f"Capture failed for selector '{sel}'; tried: "
            + (", ".join(error_details) if error_details else "no locator/src available")
        )
        LOGGER.info(
            "Image capture '%s': methods tried=%s, result=FAILED, size=0 bytes, "
            "non_blank=False. Reason: %s",
            sel,
            ", ".join(methods_tried),
            failure_msg,
        )
        return ImageCaptureResult(
            crop_b64=None,
            phash="",
            pixels_captured=False,
            capture_method=method_used,
            failure_reason=failure_msg,
            byte_size=0,
            is_non_blank=False,
            methods_tried=methods_tried,
        )

    # Process and validate captured image bytes
    try:
        byte_size = len(raw_bytes)
        non_blank = is_crop_non_blank(raw_bytes)
        if not non_blank:
            failure_msg = "Captured image crop is blank (uniform flat color or fully transparent)"
            LOGGER.debug(
                "Image capture '%s': methods tried=%s, result=SKIPPED_BLANK, size=%d bytes, "
                "non_blank=False. Reason: %s",
                sel,
                ", ".join(methods_tried),
                byte_size,
                failure_msg,
            )
            return ImageCaptureResult(
                crop_b64=None,
                phash="",
                pixels_captured=False,
                capture_method="blank_placeholder",
                failure_reason=failure_msg,
                byte_size=byte_size,
                is_non_blank=False,
                methods_tried=methods_tried,
            )

        crop_b64, w, h = resize_image_crop(raw_bytes, max_longest_side=max_longest_side)
        if not is_sufficient_image_crop(crop_b64, minimum_dimension=8):
            failure_msg = f"Image dimensions ({w}x{h}) below minimum 8x8 threshold or invalid PNG."
            LOGGER.debug(
                "Image capture '%s': methods tried=%s, result=SKIPPED_TINY, size=%d bytes, "
                "non_blank=True. Reason: %s",
                sel,
                ", ".join(methods_tried),
                byte_size,
                failure_msg,
            )
            return ImageCaptureResult(
                crop_b64=None,
                phash="",
                pixels_captured=False,
                capture_method=method_used,
                failure_reason=failure_msg,
                byte_size=byte_size,
                is_non_blank=True,
                methods_tried=methods_tried,
            )

        phash = compute_phash(crop_b64)
        LOGGER.info(
            "Image capture '%s': methods tried=%s, result=SUCCESS, size=%d bytes, "
            "non_blank=True, method=%s, dims=%dx%d",
            sel,
            ", ".join(methods_tried),
            byte_size,
            method_used,
            w,
            h,
        )
        return ImageCaptureResult(
            crop_b64=crop_b64,
            phash=phash,
            pixels_captured=True,
            capture_method=method_used,
            failure_reason="",
            byte_size=byte_size,
            is_non_blank=True,
            methods_tried=methods_tried,
        )
    except Exception as exc:
        failure_msg = f"Failed processing captured image bytes: {exc}"
        LOGGER.info(
            "Image capture '%s': methods tried=%s, result=FAILED, size=%d bytes. Reason: %s",
            sel,
            ", ".join(methods_tried),
            len(raw_bytes),
            failure_msg,
        )
        return ImageCaptureResult(
            crop_b64=None,
            phash="",
            pixels_captured=False,
            capture_method=method_used,
            failure_reason=failure_msg,
            byte_size=len(raw_bytes),
            is_non_blank=False,
            methods_tried=methods_tried,
        )
