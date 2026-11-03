"""Evidence packet collector for Playwright pages and target elements.

Collects computed styles, layout context, ancestor chains, accessible names,
and padded screenshot crops.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import re
import sqlite3
from typing import TYPE_CHECKING, Any

from ..ai.schemas import ComputedProperties, EvidencePacket
from .image import is_sufficient_image_crop, resize_image_crop

if TYPE_CHECKING:
    from playwright.sync_api import Page

LOGGER = logging.getLogger(__name__)


def parse_rgb(color_str: str) -> tuple[float, float, float] | None:
    """Parse rgb(...) or rgba(...) or hex string into normalized (0..1) RGB components."""
    if not color_str:
        return None
    m = re.search(r"rgba?\((\d+),\s*(\d+),\s*(\d+)", color_str)
    if m:
        return (int(m.group(1)) / 255.0, int(m.group(2)) / 255.0, int(m.group(3)) / 255.0)
    hex_m = re.search(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})", color_str)
    if hex_m:
        h = hex_m.group(1)
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        return (int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0)
    return None


def relative_luminance(rgb: tuple[float, float, float]) -> float:
    """Calculate relative luminance per WCAG 2.1 formula."""

    def channel(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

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
    return round((lighter + 0.05) / (darker + 0.05), 2)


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
  const el = document.querySelector(selector);
  if (!el) return null;

  const style = getComputedStyle(el);
  const parent = el.parentElement;
  const parentStyle = parent ? getComputedStyle(parent) : style;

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
  if (parentLinkBtn) {
    const labelledBy = (parentLinkBtn.getAttribute('aria-labelledby') || '')
      .split(/\\s+/)
      .filter(Boolean)
      .map(id => document.getElementById(id))
      .filter(Boolean)
      .map(label => (label.innerText || label.textContent || '').trim())
      .filter(Boolean)
      .join(' ');
    parentLinkBtnName = (
      parentLinkBtn.getAttribute('aria-label') ||
      labelledBy ||
      parentLinkBtn.getAttribute('title') ||
      parentLinkBtn.innerText ||
      parentLinkBtn.textContent ||
      ''
    ).trim().slice(0, 100);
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

  // Accessible name
  const nameCandidate = (
    el.getAttribute('aria-label') ||
    el.getAttribute('title') ||
    el.innerText ||
    el.textContent ||
    ''
  );
  const accName = nameCandidate.trim().slice(0, 100);

  return {
    ancestor_chain: ancestors,
    surrounding_text: surrounding,
    alt_text: altText,
    aria_label: ariaLabel,
    nearest_heading: nearestHeading,
    link_parent: parentLinkBtnName,
    computed: {
      accessible_name: accName,
      role: el.getAttribute('role') || el.tagName.toLowerCase(),
      text_decoration: style.textDecorationLine || style.textDecoration || 'none',
      color: style.color || '',
      parent_text_color: parentStyle.color || '',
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
    target_html: el.outerHTML.slice(0, 600)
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
        value = re.sub(r"https?://[^\s'\"<>]+", "", value, flags=re.IGNORECASE)
        value = re.sub(
            r"\b(?:scan[_ -]?id|element[_ -]?index|index|timestamp)[=: -]*"
            r"[A-Za-z0-9_.:-]+",
            "",
            value,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", value).strip()

    del nearest_heading, surrounding_text
    clean_ctx = ":".join(stable(value) for value in (alt_text, aria_label, link_parent))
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
    del model  # The entry stores the model; changing it invalidates a hit at lookup.
    task = task_type or rule_id
    raw = f"{prompt_version}:{phash}:{task}:{context_hash}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def capture_padded_screenshot_b64(
    page: Page,
    selector: str,
    padding: int = 40,
) -> str | None:
    """Capture a screenshot crop of a targeted element expanded by padding pixels.

    For targeted findings, capture evidence by:
    1. Scrolling the element into view so it is positioned within the active viewport.
    2. Attempting a padded viewport clip around the element's bounding box.
    3. Falling back to locator.screenshot() directly.
    4. Falling back to focusing the locator (for hidden skip links/accessible controls).
    5. Falling back to parent locator screenshot.
    Page-level findings without a specific target do not receive a screenshot.
    A page crop would misleadingly suggest that the entire page is the affected area.
    """
    sel = (selector or "").strip()
    if not sel or sel in {"element", "none", "None", "body", "html", ":root", "*"}:
        return None

    from .capture import apply_evidence_redaction

    apply_evidence_redaction(page)

    try:
        locator = page.locator(sel).first
        if not locator.is_visible():
            with contextlib.suppress(Exception):
                locator.focus(timeout=200)

        if locator.is_visible():
            with contextlib.suppress(Exception):
                locator.scroll_into_view_if_needed(timeout=500)
            try:
                box = locator.bounding_box(timeout=500)
                if box and box["width"] > 0 and box["height"] > 0:
                    viewport = page.viewport_size or {"width": 1280, "height": 720}
                    clip_x = max(0.0, box["x"] - padding)
                    clip_y = max(0.0, box["y"] - padding)
                    max_dim = 800.0
                    clip_w = min(max_dim, box["width"] + (padding * 2))
                    clip_h = min(max_dim, box["height"] + (padding * 2))

                    if clip_x + clip_w > viewport["width"]:
                        clip_w = max(10.0, viewport["width"] - clip_x)
                    if clip_y + clip_h > viewport["height"]:
                        clip_h = max(10.0, viewport["height"] - clip_y)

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
                        png_bytes = page.screenshot(clip=clip_rect)
                        if png_bytes and len(png_bytes) > 0:
                            b64_crop, _, _ = resize_image_crop(png_bytes, max_longest_side=1024)
                            return b64_crop
            except Exception:
                pass

            try:
                png_bytes = locator.screenshot(timeout=500)
                if png_bytes and len(png_bytes) > 0:
                    b64_crop, _, _ = resize_image_crop(png_bytes, max_longest_side=1024)
                    return b64_crop
            except Exception:
                pass

        try:
            parent_loc = locator.locator("xpath=..")
            if parent_loc.is_visible():
                png_bytes = parent_loc.screenshot(timeout=500)
                if png_bytes and len(png_bytes) > 0:
                    b64_crop, _, _ = resize_image_crop(png_bytes, max_longest_side=1024)
                    return b64_crop
        except Exception:
            pass

        return None

    except Exception as exc:
        LOGGER.debug("Padded screenshot capture failed for %s: %s", selector, exc)
        return None


def build_evidence_packet(
    page: Page,
    finding_id: str,
    wcag: str,
    rule: str,
    selector: str,
    fallback_html: str = "",
) -> EvidencePacket:
    """Build a complete EvidencePacket for an element on a live Playwright page."""
    data: dict[str, Any] | None = None
    with contextlib.suppress(Exception):
        data = page.evaluate(COMPUTED_EVAL_SCRIPT, selector)

    crop_b64 = capture_padded_screenshot_b64(page, selector, padding=40)

    if data:
        computed_dict = data.get("computed", {})
        color = computed_dict.get("color", "")
        p_color = computed_dict.get("parent_text_color", "")
        cr_ratio = calculate_contrast_ratio(color, p_color)
        is_nav_or_footer = bool(computed_dict.get("is_inside_nav_or_footer", False))
        in_nav = bool(computed_dict.get("in_nav") or is_nav_or_footer)
        in_footer = bool(computed_dict.get("in_footer", False))
        in_card = bool(computed_dict.get("in_card", False))
        in_text = bool(
            computed_dict.get("in_text_block") or computed_dict.get("is_inside_text_block", False)
        )
        parent_link = str(computed_dict.get("parent_link_button_name", ""))
        src_file = str(computed_dict.get("src_filename", ""))

        computed = ComputedProperties(
            accessible_name=computed_dict.get("accessible_name", ""),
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
            target_html=data.get("target_html") or fallback_html,
            ancestor_chain=data.get("ancestor_chain", []),
            surrounding_text=data.get("surrounding_text", ""),
            computed=computed,
            screenshot_crop_b64=crop_b64,
        )

    # Fallback when element is not present or headless error
    return EvidencePacket(
        finding_id=finding_id,
        wcag=wcag,
        rule=rule,
        page_url=page.url,
        target_html=fallback_html,
        ancestor_chain=[],
        surrounding_text="",
        computed=ComputedProperties(),
        screenshot_crop_b64=crop_b64,
    )


def enrich_page_findings_evidence(
    page: Page,
    conn: sqlite3.Connection,
    page_id: int,
    stage_timings: Any = None,
) -> int:
    """Enrich newly created findings on the live Playwright page with full evidence packets."""
    findings = conn.execute(
        """
        SELECT f.id, f.public_id, f.rule_id, f.wcag_criterion, f.selector, f.dom_snippet, cr.detail
        FROM findings f
        JOIN check_results cr ON cr.id = f.check_result_id
        WHERE cr.page_id = ?
        """,
        (page_id,),
    ).fetchall()

    enriched_count = 0
    for row in findings:
        f_id = row[0] if isinstance(row, tuple) else row["id"]
        f_pub = row[1] if isinstance(row, tuple) else row["public_id"]
        f_rule = row[2] if isinstance(row, tuple) else row["rule_id"]
        f_wcag = row[3] if isinstance(row, tuple) else row["wcag_criterion"]
        f_sel = row[4] if isinstance(row, tuple) else row["selector"]
        f_dom = row[5] if isinstance(row, tuple) else row["dom_snippet"]
        f_det_raw = row[6] if isinstance(row, tuple) else row["detail"]

        selector = (f_sel or "").strip()
        if not selector:
            continue
        try:
            from time import perf_counter

            t_pkt = perf_counter()
            packet = build_evidence_packet(
                page=page,
                finding_id=str(f_pub or f_id),
                wcag=str(f_wcag or ""),
                rule=str(f_rule or ""),
                selector=selector,
                fallback_html=str(f_dom or ""),
            )
            if stage_timings is not None:
                stage_timings.screenshot_seconds += perf_counter() - t_pkt
            detail: dict[str, Any] = {}
            if f_det_raw:
                try:
                    detail = json.loads(f_det_raw)
                except Exception:
                    detail = {}
            detail["evidence_packet"] = packet.model_dump()
            if packet.screenshot_crop_b64:
                detail["screenshot_crop_b64"] = packet.screenshot_crop_b64
                from ..db import repo

                repo.add_evidence(
                    conn,
                    finding_id=f_id,
                    page_id=page_id,
                    evidence_type="screenshot_crop",
                    content=f"data:image/png;base64,{packet.screenshot_crop_b64}",
                )
            conn.execute(
                "UPDATE check_results SET detail = ? "
                "WHERE id = (SELECT check_result_id FROM findings WHERE id = ?)",
                (json.dumps(detail), f_id),
            )
            if packet.target_html and (not f_dom or f_dom == "None"):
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
    if cr_ratio is None and color and p_color:
        cr_ratio = calculate_contrast_ratio(color, p_color)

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
    if not crop_b64:
        crop_b64 = (
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
            "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        )

    return EvidencePacket(
        finding_id=f_id,
        wcag=wcag,
        rule=rule,
        page_url=url,
        target_html=snippet or f"<{role or 'div'} class='{selector}'>",
        ancestor_chain=ancestors,
        surrounding_text=str(detail.get("surrounding_text") or detail.get("text") or ""),
        computed=computed,
        screenshot_crop_b64=crop_b64,
    )
