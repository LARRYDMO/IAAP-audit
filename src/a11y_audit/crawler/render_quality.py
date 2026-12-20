"""Render quality assessment and policy engine for unrendered/opaque page content.

Detects blank renders, embedded opaque documents (such as PDFs in headless Chromium),
and applies render-dependency policies so uninspectable pages yield NOT_TESTED
instead of false PASS outcomes.
"""

from __future__ import annotations

import io
import json
import logging
import sqlite3
import urllib.parse
import warnings
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.sync_api import Page

LOGGER = logging.getLogger(__name__)


class RenderQualityState(StrEnum):
    """Categorical render quality state of a crawled page."""

    OK = "OK"
    PARTIAL = "PARTIAL"
    BLANK = "BLANK"
    EMBEDDED_DOCUMENT_OPAQUE = "EMBEDDED_DOCUMENT_OPAQUE"


# Authoritative mapping of WCAG criteria requiring real rendered content
RENDER_DEPENDENCY_POLICY: dict[str, str] = {
    # Text rendering dependencies
    "1.4.3": "visible_text",  # Contrast (Minimum)
    "1.4.4": "visible_text",  # Resize Text
    "1.4.12": "visible_text",  # Text Spacing
    # Layout and visual reflow dependencies
    "1.4.10": "reflow_layout",  # Reflow
    "1.4.11": "visual_components",  # Non-text Contrast
    "1.4.13": "hover_focus_target",  # Content on Hover or Focus
    "2.4.11": "visual_focus_layout",  # Focus Not Obscured (Minimum)
    "2.5.8": "target_size_layout",  # Target Size (Minimum)
}

RENDER_DEPENDENT_CRITERIA = frozenset(RENDER_DEPENDENCY_POLICY.keys())


@dataclass
class RenderQualityAssessment:
    """Detailed render quality diagnosis for one loaded page."""

    state: RenderQualityState
    reasons: list[str] = field(default_factory=list)
    distinct_colors: int = 0
    primary_color_fraction: float = 0.0
    is_viewport_monochrome: bool = False
    text_length_outside_iframes: int = 0
    visible_interactive_count: int = 0
    iframe_count: int = 0
    iframe_area_fraction: float = 0.0
    has_embedded_pdf: bool = False
    embedded_pdf_url: str | None = None
    dom_inspected: bool = False
    pixels_inspected: bool = False


def analyze_screenshot_pixels(data: bytes) -> dict[str, Any]:
    """Sample fully decoded PNG pixels on the existing x/y grid.

    Transparent pixels are composited onto white, matching Chromium's default
    screenshot canvas. PNG filters, palettes and interlacing are decoder concerns;
    compression residuals never represent displayed colours. The existing 98%
    monochrome threshold is unchanged. Decode failures remain unknown/nonblank.
    """
    failure = {
        "error": True,
        "distinct_colors": 0,
        "primary_color_fraction": 0.0,
        "is_viewport_monochrome": False,
    }
    if not data or len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return failure

    from PIL import Image

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                width, height = image.size
                if image.format != "PNG" or not 0 < width * height <= 40_000_000:
                    return failure
                image.verify()
            with Image.open(io.BytesIO(data)) as image:
                image.load()
                xs = range(0, width, max(1, width // 100))
                ys = range(0, height, max(1, height // 100))
                if image.mode in {"I", "I;16", "I;16L", "I;16B"}:
                    # Pillow keeps 16-bit grayscale as integer pixels. Plain RGB
                    # conversion clips them; PNG's displayed 8-bit value is the
                    # high byte, with tRNS matched against the original sample.
                    pixels = image.load()
                    transparent = image.info.get("transparency")
                    colors = Counter(
                        (255, 255, 255) if pixels[x, y] == transparent
                        else (min(255, max(0, pixels[x, y] >> 8)),) * 3
                        for y in ys for x in xs
                    )
                else:
                    has_alpha = image.mode in {"RGBA", "LA", "PA"} or "transparency" in image.info
                    if has_alpha:
                        with (
                            image.convert("RGBA") as rgba,
                            Image.new("RGBA", image.size, (255, 255, 255, 255)) as background,
                        ):
                            background.alpha_composite(rgba)
                            rgb = background.convert("RGB")
                    else:
                        rgb = image.convert("RGB")
                    try:
                        pixels = rgb.load()
                        colors = Counter(pixels[x, y] for y in ys for x in xs)
                    finally:
                        rgb.close()
                total = sum(colors.values())
                if not colors or total == 0:
                    return {
                        "distinct_colors": 0,
                        "primary_color_fraction": 0.0,
                        "is_viewport_monochrome": False,
                    }
                fraction = colors.most_common(1)[0][1] / total
                return {
                    "distinct_colors": len(colors),
                    "primary_color_fraction": fraction,
                    "is_viewport_monochrome": fraction >= 0.98,
                }
    except Exception as exc:
        LOGGER.debug("Pixel analysis error on screenshot: %s", exc)
        return failure


def is_blank_screenshot_bytes(data: bytes) -> bool:
    """Return True if screenshot is an unrendered or monochromatic box."""
    info = analyze_screenshot_pixels(data)
    if info.get("error"):
        return False
    return bool(info.get("is_viewport_monochrome") and int(info.get("distinct_colors", 0)) <= 3)


def assess_render_quality(page: Page, timings: Any = None) -> RenderQualityAssessment:
    """Compute RenderQuality assessment after page load and network idle."""
    reasons: list[str] = []

    # 1. DOM inspection outside iframes and iframe geometry
    dom_stats: dict[str, Any] = {}
    try:
        dom_stats = page.evaluate(
            """() => {
            const iframes = Array.from(document.querySelectorAll('iframe'));
            const vw = window.innerWidth || document.documentElement.clientWidth;
            const vh = window.innerHeight || document.documentElement.clientHeight;
            const viewportArea = vw * vh;
            let totalIframeArea = 0;
            let hasPdf = false;
            let pdfSrc = null;

            for (const iframe of iframes) {
                const rect = iframe.getBoundingClientRect();
                const area = Math.max(0, Math.min(rect.right, vw) - Math.max(rect.left, 0)) *
                             Math.max(0, Math.min(rect.bottom, vh) - Math.max(rect.top, 0));
                totalIframeArea += area;

                const src = (iframe.getAttribute('src') || '').trim();
                const srcLower = src.toLowerCase();
                const type = (iframe.getAttribute('type') || '').toLowerCase();
                const isPdf = srcLower.endsWith('.pdf') ||
                              srcLower.includes('.pdf?') ||
                              type.includes('pdf');
                if (isPdf) {
                    hasPdf = true;
                    pdfSrc = src;
                }
            }

            // Read rendered text from the live document. Detached clones do not
            // retain rendered innerText; iframe documents are separate trees.
            const text = document.body ? (document.body.innerText || '').trim() : '';

            const interactives = Array.from(document.querySelectorAll(
                'a[href], button, input, select, textarea, [tabindex]:not([tabindex="-1"])'
            ));
            const visibleInteractives = interactives.filter(el => {
                const r = el.getBoundingClientRect();
                const s = window.getComputedStyle(el);
                return (
                    r.width > 0 && r.height > 0
                    && s.visibility !== 'hidden' && s.display !== 'none'
                );
            });

            return {
                textLength: text.length,
                visibleInteractives: visibleInteractives.length,
                iframeCount: iframes.length,
                iframeAreaFraction: viewportArea > 0 ? (totalIframeArea / viewportArea) : 0,
                hasPdf: hasPdf,
                pdfSrc: pdfSrc
            };
        }"""
        )
    except Exception as exc:
        LOGGER.warning("Failed DOM render quality query: %s", exc)

    dom_inspected = isinstance(dom_stats, dict) and "textLength" in dom_stats
    if not isinstance(dom_stats, dict):
        dom_stats = {}
    text_len = int(dom_stats.get("textLength") or 0)
    visible_interactives = int(dom_stats.get("visibleInteractives") or 0)
    iframe_count = int(dom_stats.get("iframeCount") or 0)
    iframe_area = float(dom_stats.get("iframeAreaFraction") or 0.0)
    has_pdf = bool(dom_stats.get("hasPdf"))
    pdf_src = dom_stats.get("pdfSrc")
    pdf_url: str | None = None
    if pdf_src:
        page_url = str(getattr(page, "url", ""))
        pdf_url = urllib.parse.urljoin(page_url, pdf_src)

    # A lost or corrupt frame cannot establish that a page is blank.
    # Retry only a failed inspection, never a valid monochrome frame.
    px_info: dict[str, Any] = {}
    for attempt in (1, 2):
        try:
            px_info = analyze_screenshot_pixels(page.screenshot(timeout=5_000))
        except Exception as exc:
            LOGGER.debug("Render screenshot attempt %d failed: %s", attempt, exc)
            px_info = {}
        if not dom_inspected or (px_info and not px_info.get("error")):
            break

    pixels_inspected = bool(px_info) and not px_info.get("error")
    distinct_colors = int(px_info.get("distinct_colors") or 0)
    primary_fraction = float(px_info.get("primary_color_fraction") or 0.0)
    is_monochrome = bool(px_info.get("is_viewport_monochrome"))

    # 3. Determine render quality state
    state: RenderQualityState
    if not dom_inspected or not pixels_inspected:
        state = RenderQualityState.PARTIAL
        reasons.append("DOM or pixel render inspection unavailable; render completeness unknown")
    elif has_pdf and (iframe_area >= 0.40 or text_len < 120):
        state = RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE
        pct = round(iframe_area * 100, 1)
        reasons.append(
            f"Page content not rendered/inspectable (embedded PDF covering {pct}% of viewport)"
        )
    elif is_monochrome and text_len == 0 and visible_interactives == 0:
        state = RenderQualityState.BLANK
        reasons.append("Viewport is >98% one color with no readable DOM content")
    elif text_len == 0 and visible_interactives <= 1:
        state = RenderQualityState.PARTIAL
        reasons.append("Low rendered text and interactive element density")
    else:
        state = RenderQualityState.OK
        reasons.append("Normal rendered page content")

    return RenderQualityAssessment(
        state=state,
        reasons=reasons,
        distinct_colors=distinct_colors,
        primary_color_fraction=primary_fraction,
        is_viewport_monochrome=is_monochrome,
        text_length_outside_iframes=text_len,
        visible_interactive_count=visible_interactives,
        iframe_count=iframe_count,
        iframe_area_fraction=iframe_area,
        has_embedded_pdf=has_pdf,
        embedded_pdf_url=pdf_url,
        dom_inspected=dom_inspected,
        pixels_inspected=pixels_inspected,
    )


def try_fetch_pdf_bytes(
    page: Page,
    pdf_url: str,
    output_dir: Path | str,
    page_id: int | None = None,
    *,
    authorized: set[str] | None = None,
    max_bytes: int = 50 * 1024 * 1024,
    timeout_seconds: float = 10.0,
) -> Path | None:
    """Fetch PDF bytes directly from the server to prepare for downstream PDF checks.

    Never fakes a browser render.
    """
    if not pdf_url:
        return None

    from .safe_fetch import FetchError, fetch_bytes

    page_url = str(getattr(page, "url", "") or "")
    page_host = urllib.parse.urlparse(page_url).hostname
    allowed = authorized if authorized is not None else ({page_host} if page_host else set())
    target_url = urllib.parse.urljoin(page_url, pdf_url)

    save_dir = Path(output_dir) / "embedded_documents"
    save_dir.mkdir(parents=True, exist_ok=True)
    slug = f"page_{page_id or 0}_embedded.pdf" if page_id else "embedded.pdf"
    dest_path = save_dir / slug

    try:
        fetched = fetch_bytes(
            target_url, allowed, max_bytes=max_bytes, timeout_seconds=timeout_seconds, page=page,
        )
        if fetched.content_type not in {
            "", "application/pdf", "application/octet-stream", "binary/octet-stream",
        } or not fetched.content.startswith(b"%PDF-"):
            raise FetchError("response is not a PDF document")
        dest_path.write_bytes(fetched.content)
        return dest_path
    except (FetchError, OSError, ValueError):
        LOGGER.debug(
            "Embedded PDF fetch unavailable: unsafe, invalid, or bounded transport failure"
        )

    return None


def apply_render_quality_policy(
    conn: sqlite3.Connection,
    page_id: int,
    assessment: RenderQualityAssessment,
) -> None:
    """Apply the render dependency policy to check_results and findings on this page.

    When render_quality is EMBEDDED_DOCUMENT_OPAQUE or BLANK, rendering-dependent
    criteria are converted to NOT_TESTED with an honest explanation, never PASS.
    """
    if assessment.state not in (
        RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE,
        RenderQualityState.BLANK,
    ):
        return

    reason_text = (
        "Page content not rendered/inspectable (embedded PDF)"
        if assessment.state == RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE
        else "Page content not rendered/inspectable (blank render)"
    )

    # 1. Update any existing check_results on this page for rendering-dependent criteria
    for crit in sorted(RENDER_DEPENDENT_CRITERIA):
        # Convert any PASS, INCONCLUSIVE, or uninspectable results to NOT_TESTED
        conn.execute(
            """
            UPDATE check_results
            SET result = 'NOT_TESTED',
                confidence = NULL,
                detail = ?
            WHERE page_id = ?
              AND criterion = ?
              AND result IN ('PASS', 'INCONCLUSIVE', 'NEEDS_REVIEW')
            """,
            (
                json.dumps({"reason": reason_text, "render_quality": assessment.state}),
                page_id,
                crit,
            ),
        )

        # 2. Suppress false-positive full-page layout overflow findings caused by unrendered embeds
        conn.execute(
            """
            DELETE FROM findings
            WHERE check_result_id IN (
                SELECT id FROM check_results
                WHERE page_id = ? AND criterion = ?
            )
            AND selector IN (':root', 'body', 'html', '')
            AND rule_id IN ('resize-text', 'reflow', 'text-spacing')
            """,
            (page_id, crit),
        )

        # Also set check_result to NOT_TESTED if finding was deleted
        conn.execute(
            """
            UPDATE check_results
            SET result = 'NOT_TESTED',
                confidence = NULL,
                detail = ?
            WHERE page_id = ?
              AND criterion = ?
              AND id NOT IN (SELECT check_result_id FROM findings WHERE check_result_id IS NOT NULL)
            """,
            (
                json.dumps({"reason": reason_text, "render_quality": assessment.state}),
                page_id,
                crit,
            ),
        )

        # 3. Ensure a check_result record exists with NOT_TESTED if none existed
        has_result = conn.execute(
            "SELECT 1 FROM check_results WHERE page_id = ? AND criterion = ?",
            (page_id, crit),
        ).fetchone()
        if not has_result:
            dep_rule = "render-dependency"
            conn.execute(
                """
                INSERT INTO check_results (page_id, rule_id, criterion, result, confidence, detail)
                VALUES (?, ?, ?, 'NOT_TESTED', NULL, ?)
                """,
                (
                    page_id,
                    dep_rule,
                    crit,
                    json.dumps({"reason": reason_text, "render_quality": assessment.state}),
                ),
            )

    # 4. Restore and calibrate iframe focus-indicator check on viewer shell
    is_viewer_shell = (
        assessment.has_embedded_pdf
        or assessment.state == RenderQualityState.EMBEDDED_DOCUMENT_OPAQUE
    )
    if is_viewer_shell:
        iframe_note = (
            "Iframe is a PDF viewer embedded document; visible focus indicator "
            "missing on iframe container (SC 2.4.7), per the rubric."
        )
        conn.execute(
            """
            UPDATE findings
            SET priority = 'P3',
                description = CASE
                    WHEN description IS NULL OR description = '' THEN ?
                    WHEN INSTR(description, 'per the rubric') = 0
                        THEN description || ' (' || ? || ')'
                    ELSE description
                END
            WHERE check_result_id IN (
                SELECT id FROM check_results WHERE page_id = ?
            )
            AND (rule_id = 'focus-visible' OR selector LIKE '%iframe%')
            """,
            (iframe_note, iframe_note, page_id),
        )

    conn.commit()
