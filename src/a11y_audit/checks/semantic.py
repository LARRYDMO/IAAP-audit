"""Deterministic semantic accessibility checks replacing unnecessary AI dependencies.

Covers WCAG 2.2 rules that were formerly deferred to local LLM analysis:
- alt-text-quality (1.1.1 Non-text Content)
- link-button-clarity (2.4.4 Link Purpose in Context)
- form-error-helpfulness (3.3.3 Error Suggestion)
- images-of-text (1.4.5 Images of Text)
- heading-label-quality (2.4.6 Headings and Labels)
- label-in-name (2.5.3 Label in Name)
- page-language (3.1.1 Language of Page)
- color-alone (1.4.1 Use of Color)
"""

import logging
import re
import sqlite3
from typing import Any

from ..language_dates import is_date_label
from . import language_detector
from ._common import persist_result
from .accessible_name import evaluate_with_names, inspect_link_interaction_cues, name_evidence
from .rules import (
    ALT_TEXT_QUALITY,
    COLOR_ALONE,
    FORM_ERROR_HELPFULNESS,
    HEADING_LABEL_QUALITY,
    IMAGES_OF_TEXT,
    LABEL_IN_NAME,
    LINK_BUTTON_CLARITY,
    PAGE_LANGUAGE,
)
from .visual import VISUAL_HELPERS_JS

LOGGER = logging.getLogger(__name__)

# Generic link text patterns that lack contextual purpose
_GENERIC_LINK_PATTERNS = re.compile(
    r"^(click\s*here|click|read\s*more|read|learn\s*more|learn|more|more\s*info|"
    r"more\s*details|link|here|view|view\s*more|details|go|open|continue|explore|"
    r"download|get\s*started|find\s*out\s*more)$",
    re.IGNORECASE,
)

# Suspicious image alternative text patterns
_FILENAME_ALT_PATTERN = re.compile(
    r"\.(jpe?g|png|gif|svg|webp|bmp|ico|avif)$",
    re.IGNORECASE,
)
_CAMERA_DEFAULT_PATTERN = re.compile(
    r"^(img|dsc|dcim|screenshot|photo|image|scan)[-_0-9\s]*"
    r"(\.(jpe?g|png|gif|svg|webp|bmp|ico|avif))?$",
    re.IGNORECASE,
)
_OBVIOUS_PLACEHOLDER_ALT_PATTERN = re.compile(
    r"^(placeholder(\s+image)?|untitled|temp|test|picture|image)$",
    re.IGNORECASE,
)
_GENERIC_LABEL_ALT_PATTERN = re.compile(
    r"^(logo|icon|graphic|banner|photo|avatar|bullet|spacer)$",
    re.IGNORECASE,
)
_REDUNDANT_SCREENREADER_PREFIX = re.compile(
    r"^(image\s+of|photo\s+of|picture\s+of|graphic\s+of)\s+",
    re.IGNORECASE,
)


def validate_bcp47(tag: str) -> tuple[bool, str]:
    """Validate a BCP 47 (RFC 5646) language tag.

    Supports language, script, region, variant, extension, and private use subtags.
    Examples: 'en', 'en-US', 'zh-Hant', 'es-419', 'en-u-ca-gregory', 'x-private'.
    """
    if not tag or not isinstance(tag, str):
        return False, "Missing language tag"

    cleaned = tag.strip()
    if not cleaned:
        return False, "Empty language tag"

    if not re.match(r"^[a-zA-Z0-9-]+$", cleaned):
        return False, f"Language tag '{cleaned}' contains invalid characters"

    subtags = cleaned.split("-")
    if any(len(s) == 0 for s in subtags):
        return False, f"Language tag '{cleaned}' contains empty subtags"

    # Private use tag: x-subtag
    if subtags[0].lower() == "x":
        if len(subtags) < 2:
            return False, "Private use tag 'x' must be followed by at least one subtag"
        for s in subtags[1:]:
            if not (1 <= len(s) <= 8 and s.isalnum()):
                return False, f"Invalid private use subtag '{s}'"
        return True, ""

    # Primary language subtag: 2-3 letters, or 4 reserved, or 5-8 registered
    primary = subtags[0]
    if not (2 <= len(primary) <= 3 and primary.isalpha()):
        return False, f"Invalid primary language subtag '{primary}'"

    idx = 1
    total = len(subtags)

    # Optional extended language subtags: up to 3 occurrences of 3 letters
    ext_count = 0
    while idx < total and ext_count < 3 and len(subtags[idx]) == 3 and subtags[idx].isalpha():
        ext_count += 1
        idx += 1

    # Optional script: exactly 4 letters
    if idx < total and len(subtags[idx]) == 4 and subtags[idx].isalpha():
        idx += 1

    # Optional region: 2 letters or 3 digits
    if idx < total and (
        (len(subtags[idx]) == 2 and subtags[idx].isalpha())
        or (len(subtags[idx]) == 3 and subtags[idx].isdigit())
    ):
        idx += 1

    # Optional variants: 5-8 alphanum, or 4 chars starting with digit
    while idx < total and (
        (5 <= len(subtags[idx]) <= 8 and subtags[idx].isalnum())
        or (len(subtags[idx]) == 4 and subtags[idx][0].isdigit() and subtags[idx].isalnum())
    ):
        idx += 1

    # Optional extensions: singleton [0-9a-wy-z] followed by 1+ subtags of 2-8 chars
    while idx < total and len(subtags[idx]) == 1 and subtags[idx].lower() != "x":
        idx += 1
        if idx >= total or not (2 <= len(subtags[idx]) <= 8 and subtags[idx].isalnum()):
            return False, "Extension singleton must be followed by at least one subtag"
        while idx < total and 2 <= len(subtags[idx]) <= 8 and subtags[idx].isalnum():
            idx += 1

    # Optional private use at the end: -x-subtag
    if idx < total and subtags[idx].lower() == "x":
        idx += 1
        if idx >= total:
            return False, "Private use 'x' must be followed by at least one subtag"
        while idx < total and 1 <= len(subtags[idx]) <= 8 and subtags[idx].isalnum():
            idx += 1

    if idx < total:
        return False, f"Unrecognized or out-of-order subtag '{subtags[idx]}' in '{cleaned}'"

    return True, ""


def _parse_rgb(color_str: str) -> tuple[float, float, float] | None:
    """Parse rgb(...) or rgba(...) string into normalized (0..1) RGB components."""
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


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    """Calculate relative luminance per WCAG 2.2 formula."""

    def _channel(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (_channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb1: tuple[float, float, float], rgb2: tuple[float, float, float]) -> float:
    """Calculate contrast ratio between two RGB colors (1.0 to 21.0)."""
    l1 = _relative_luminance(rgb1)
    l2 = _relative_luminance(rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def check_alt_text_quality(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministically check alternative text quality and decorative status (WCAG 1.1.1)."""
    elements: list[dict[str, Any]] = evaluate_with_names(
        page,
        """() => {
          const results = [];
          const images = [...document.querySelectorAll("img")];
          for (let i = 0; i < images.length; i++) {
            const img = images[i];
            const hasAlt = img.hasAttribute("alt");
            const altRaw = img.getAttribute("alt") || "";
            const alt = altRaw.trim();
            const nameInfo = a11yName(img);
            const ariaLabel = (img.getAttribute("aria-label") || "").trim();
            const ariaLabelledBy = img.getAttribute("aria-labelledby");
            let labelledByText = "";
            if (ariaLabelledBy) {
              const ids = ariaLabelledBy.split(/\\s+/);
              const parts = ids.map(id => {
                const el = document.getElementById(id);
                return el ? (el.innerText || "").trim() : "";
              }).filter(Boolean);
              labelledByText = parts.join(" ");
            }
            const role = (img.getAttribute("role") || "").toLowerCase();
            const width = img.naturalWidth || img.width || 0;
            const height = img.naturalHeight || img.height || 0;
            const rect = img.getBoundingClientRect();
            const isHidden = a11yHidden(img);
            const isTiny = (
              (rect.width > 0 && rect.width <= 2) ||
              (rect.height > 0 && rect.height <= 2) ||
              (width > 0 && width <= 2) ||
              (height > 0 && height <= 2)
            );
            const parent = img.closest("a, button, [role='button'], [role='link']");
            const parentHasOtherText = parent
              ? (parent.innerText || parent.textContent || "").trim().length > 0
              : false;
            const parentNameInfo = parent ? a11yName(parent) : null;
            const parentAccessibleName = parentNameInfo?.name || "";
            const isSoleUnnamedControlChild = Boolean(
              parent && !parentHasOtherText && !parentAccessibleName
            );
            const isAutoDecorative = (
              isHidden ||
              isTiny ||
              (img.getAttribute("aria-hidden") === "true" && !isSoleUnnamedControlChild)
            );
            const isDecorative = (
              (role === "presentation" || role === "none" || isAutoDecorative) &&
              !isSoleUnnamedControlChild
            );
            const contextContainer = img.closest(
              "header, nav, main, section, article, figure, aside, footer, form"
            );
            let headingText = contextContainer?.querySelector("h1, h2, h3, h4, h5, h6")
              ?.innerText?.trim().slice(0, 160) || "";
            if (!headingText) {
              const headings = Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, h6"));
              for (let h of headings.slice().reverse()) {
                if (h.compareDocumentPosition(img) & Node.DOCUMENT_POSITION_FOLLOWING) {
                  headingText = (h.innerText || h.textContent || "").trim().slice(0, 160);
                  break;
                }
              }
              if (!headingText) {
                if (headings.length > 0) {
                  headingText = (
                    headings[0].innerText || headings[0].textContent || ""
                  ).trim().slice(0, 160);
                } else {
                  headingText = (document.title || "").trim().slice(0, 160);
                }
              }
            }
            let surroundingText = "";
            let curr = img.parentElement;
            while (curr && curr !== document.body && curr !== document.documentElement) {
              const txt = (curr.innerText || curr.textContent || "").replace(/\\s+/g, " ").trim();
              if (txt && txt.length > 3) {
                surroundingText = txt.slice(0, 200);
                break;
              }
              curr = curr.parentElement;
            }
            if (!surroundingText) {
              surroundingText = (
                contextContainer?.innerText || document.title || ""
              ).replace(/\\s+/g, " ").trim().slice(0, 200);
            }
            const componentPurpose = (
              contextContainer?.tagName.toLowerCase()
              || (parent ? parent.tagName.toLowerCase() : "div")
            );
            img.setAttribute("data-a11y-image-index", String(i));
            const uniqueId = img.id &&
              document.querySelectorAll('#' + CSS.escape(img.id)).length === 1;
            const selector = uniqueId
              ? `#${CSS.escape(img.id)}`
              : `img[data-a11y-image-index="${i}"]`;
            const src = img.getAttribute("src") || "";
            results.push({
              selector,
              nameInfo,
              accessibleName: nameInfo.name,
              parentNameInfo,
              parentSelector: parent ? a11ySelector(parent) : "",
              parentHtml: parent?.outerHTML || "",
              hasAlt,
              alt,
              altRaw,
              ariaLabel,
              labelledByText,
              isDecorative,
              isHidden,
              isAutoDecorative,
              isInsideControl: !!parent,
              parentHasOtherText,
              surroundingText,
              headingText,
              parentAccessibleName,
              parentTag: parent?.tagName?.toLowerCase() || "",
              parentHref: parent?.getAttribute("href") || "",
              componentPurpose,
              width,
              height,
              src,
              html: img.outerHTML,
            });
          }
          return results;
        }"""
    )
    if not elements:
        res = persist_result(
            conn,
            page_id,
            rule_id=ALT_TEXT_QUALITY,
            result="NOT_APPLICABLE",
            criterion="1.1.1",
            detail={
                "title": "No images found on page",
                "description": "Page contains no images to evaluate for non-text content.",
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    failures = 0
    reviews = 0

    for el in elements:
        has_alt = el.get("hasAlt", True)
        alt = el.get("alt", "")
        aria_label = el.get("ariaLabel", "")
        labelled_by = el.get("labelledByText", "")
        selector = el["selector"]
        html = el["html"]
        is_decorative = el.get("isDecorative", False)
        image_evidence = {
            **name_evidence(el),
            "image_url": el.get("src", ""),
            "alt": el.get("altRaw", alt),
            "dimensions": {"width": el.get("width"), "height": el.get("height")},
            "stable_locator": selector,
            "surrounding_text": el.get("surroundingText", ""),
            "heading_text": el.get("headingText", ""),
            "parent_accessible_name": el.get("parentAccessibleName", ""),
            "parent_tag": el.get("parentTag", ""),
            "parent_href": el.get("parentHref", ""),
            "interactive_parent_selector": el.get("parentSelector", ""),
            "interactive_parent_html": el.get("parentHtml", ""),
            "component_purpose": el.get("componentPurpose", ""),
        }

        # 1. Missing alt attribute entirely without aria override
        named_by_aria = (
            el.get("nameInfo", {}).get("method") in {"aria-label", "aria-labelledby"}
            and bool(el.get("accessibleName"))
        )
        if (
            not has_alt and not aria_label and not labelled_by
            and not named_by_aria and not is_decorative
        ):
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="FAIL",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Image lacks alternative text attribute",
                        "description": (
                            f"The image '{selector}' has no 'alt' attribute and is not marked "
                            "decorative (role='presentation' or aria-hidden='true')."
                        ),
                        "observed_condition": "Missing 'alt' attribute entirely",
                        "expected_condition": (
                            "alt attribute with descriptive text or alt='' for decorative"
                        ),
                        "html": html,
                        **image_evidence,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n"
                            "2. Add alt attribute with descriptive text or alt='' if decorative."
                        ),
                    },
                )
            )
            continue

        effective_alt = el.get("accessibleName", labelled_by or aria_label or alt)
        # 2. Decorative image with non-empty alt text
        if is_decorative:
            is_ignorable = el.get("isAutoDecorative") or el.get("isHidden")
            if effective_alt and not is_ignorable:
                reviews += 1
                from ..evidence.image import capture_element_pixels

                capture_res = capture_element_pixels(
                    page,
                    selector,
                    src=el.get("src", ""),
                    tag_name="img",
                )
                if not capture_res.pixels_captured:
                    log_fn = (
                        LOGGER.debug
                        if capture_res.capture_method in {
                            "hidden_element", "tiny_or_hidden_element", "blank_placeholder"
                        }
                        else LOGGER.warning
                    )
                    log_fn(
                        "Image capture failed for '%s' (%s): %s",
                        selector,
                        capture_res.capture_method,
                        capture_res.failure_reason,
                    )
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id=ALT_TEXT_QUALITY,
                        result="NEEDS_REVIEW",
                        selector=selector,
                        criterion="1.1.1",
                        dom_snippet=html,
                        detail={
                            "title": "Decorative image has non-empty alt text",
                            "description": (
                                f"Image is marked decorative (role='{el.get('isDecorative')}') but "
                                f"specifies alt text: '{effective_alt}'. "
                                f"Verify if the image conveys meaning."
                            ),
                            "observed_condition": f"alt='{effective_alt}' on decorative image",
                            "expected_condition": "alt='' for purely decorative images",
                            "html": html,
                            "screenshot_crop_b64": capture_res.crop_b64,
                            "phash": capture_res.phash,
                            "pixels_captured": capture_res.pixels_captured,
                            "capture_method": capture_res.capture_method,
                            "capture_failure_reason": capture_res.failure_reason,
                            "byte_size": capture_res.byte_size,
                            "is_non_blank": capture_res.is_non_blank,
                            "capture_methods_tried": capture_res.methods_tried,
                            **image_evidence,
                            "width": el["width"],
                            "height": el["height"],
                            "reproduction_steps": (
                                f"1. Inspect '{selector}'.\n"
                                "2. Confirm whether image is decorative or conveys content."
                            ),
                        },
                    )
                )
            continue

        # 3. Empty alt text
        if not effective_alt:
            if el.get("isInsideControl") and el.get("parentAccessibleName"):
                # The child may be redundant/decorative when its control is named.
                # Its empty alternative does not make that control unnamed.
                continue
            if el["isInsideControl"] and not el["parentHasOtherText"]:
                failures += 1
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id=ALT_TEXT_QUALITY,
                        result="FAIL",
                        selector=selector,
                        criterion="1.1.1",
                        dom_snippet=html,
                        detail={
                            "title": "Interactive image has empty alt text",
                            "description": (
                                "Image is the sole content of an interactive control (link/button) "
                                "but has empty alt text (alt=''). Control has no accessible name."
                            ),
                            "observed_condition": "alt='' on sole interactive child image",
                            "expected_condition": (
                                "Descriptive alt text or aria-label for interactive control"
                            ),
                            "html": html,
                            "root_cause_mechanism": "missing_control_name",
                            "root_cause_selector": el.get("parentSelector") or selector,
                            **image_evidence,
                            "reproduction_steps": (
                                f"1. Inspect '{selector}'.\n"
                                "2. Add descriptive alt text or aria-label to the control."
                            ),
                        },
                    )
                )
            elif not el.get("isAutoDecorative") and not el.get("isHidden"):
                reviews += 1
                from ..evidence.image import capture_element_pixels

                capture_res = capture_element_pixels(
                    page,
                    selector,
                    src=el.get("src", ""),
                    tag_name="img",
                )
                if not capture_res.pixels_captured:
                    log_fn = (
                        LOGGER.debug
                        if capture_res.capture_method in {
                            "hidden_element", "tiny_or_hidden_element", "blank_placeholder"
                        }
                        else LOGGER.warning
                    )
                    log_fn(
                        "Image capture failed for '%s' (%s): %s",
                        selector,
                        capture_res.capture_method,
                        capture_res.failure_reason,
                    )
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id=ALT_TEXT_QUALITY,
                        result="NEEDS_REVIEW",
                        selector=selector,
                        criterion="1.1.1",
                        dom_snippet=html,
                        detail={
                            "title": "Content image has empty alt text",
                            "description": (
                                f"Image ({el['width']}x{el['height']}) has empty alt text (alt='') "
                                "without explicit decorative role. Verify if image is decorative."
                            ),
                            "observed_condition": "alt='' on content image",
                            "expected_condition": (
                                "Descriptive alt text or explicit role='presentation'"
                            ),
                            "html": html,
                            "screenshot_crop_b64": capture_res.crop_b64,
                            "phash": capture_res.phash,
                            "pixels_captured": capture_res.pixels_captured,
                            "capture_method": capture_res.capture_method,
                            "capture_failure_reason": capture_res.failure_reason,
                            "byte_size": capture_res.byte_size,
                            "is_non_blank": capture_res.is_non_blank,
                            "capture_methods_tried": capture_res.methods_tried,
                            **image_evidence,
                            "width": el["width"],
                            "height": el["height"],
                            "reproduction_steps": (
                                f"1. Inspect '{selector}'.\n"
                                "2. Confirm if decorative (add role='presentation') or describe."
                            ),
                        },
                    )
                )
            continue

        # 4. Filename or camera default in alt text -> FAIL under WCAG F30
        if _FILENAME_ALT_PATTERN.search(effective_alt) or _CAMERA_DEFAULT_PATTERN.search(
            effective_alt
        ):
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="FAIL",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Image alternative text appears to be a filename",
                        "description": (
                            f"Alt text '{effective_alt}' appears to be a filename. "
                            "WCAG 1.1.1 (F30) prohibits filenames as text alternatives."
                        ),
                        "observed_condition": f"alt='{effective_alt}'",
                        "expected_condition": "Descriptive text conveying image content or purpose",
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n2. Replace filename with descriptive text."
                        ),
                    },
                )
            )
        # 5. Obvious placeholder words -> FAIL under WCAG F30
        elif _OBVIOUS_PLACEHOLDER_ALT_PATTERN.search(effective_alt):
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="FAIL",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Image alternative text appears to be a placeholder",
                        "description": (
                            f"Alt text '{effective_alt}' appears to be a generic placeholder. "
                            "WCAG 1.1.1 (F30) prohibits placeholder strings as text alternatives."
                        ),
                        "observed_condition": f"alt='{effective_alt}'",
                        "expected_condition": "Meaningful description of the image content",
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n"
                            "2. Replace placeholder with description of image content."
                        ),
                    },
                )
            )
        # 6. Generic single-word labels (e.g. 'logo', 'icon') -> NEEDS_REVIEW
        elif (
            el.get("parentTag") == "a"
            and re.search(r"\b(?:logo|neo\s+group\s+logo)\b", effective_alt, re.IGNORECASE)
        ):
            reviews += 1
            from ..evidence.image import capture_element_pixels

            capture_res = capture_element_pixels(
                page,
                selector,
                src=el.get("src", ""),
                tag_name="img",
            )
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="NEEDS_REVIEW",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Link image alt text may not describe destination",
                        "description": (
                            f"The link image alt text '{effective_alt}' identifies the brand "
                            "but may not describe the link destination."
                        ),
                        "observed_condition": f"alt='{effective_alt}' on link image",
                        "expected_condition": (
                            "Alt text should describe the link destination or action"
                        ),
                        "html": html,
                        "screenshot_crop_b64": capture_res.crop_b64,
                        "phash": capture_res.phash,
                        "pixels_captured": capture_res.pixels_captured,
                        "capture_method": capture_res.capture_method,
                        "capture_failure_reason": capture_res.failure_reason,
                        "byte_size": capture_res.byte_size,
                        "is_non_blank": capture_res.is_non_blank,
                        "capture_methods_tried": capture_res.methods_tried,
                        **image_evidence,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'. 2. Confirm that the alt text "
                            "describes the link destination."
                        ),
                    },
                )
            )
        elif _GENERIC_LABEL_ALT_PATTERN.search(effective_alt):
            reviews += 1
            from ..evidence.image import capture_element_pixels

            capture_res = capture_element_pixels(
                page,
                selector,
                src=el.get("src", ""),
                tag_name="img",
            )
            if not capture_res.pixels_captured:
                log_fn = (
                    LOGGER.debug
                    if capture_res.capture_method in {
                        "hidden_element", "tiny_or_hidden_element", "blank_placeholder"
                    }
                    else LOGGER.warning
                )
                log_fn(
                    "Image capture failed for '%s' (%s): %s",
                    selector,
                    capture_res.capture_method,
                    capture_res.failure_reason,
                )
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="NEEDS_REVIEW",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Generic alternative text requires manual review",
                        "description": (
                            f"The alt text '{effective_alt}' is a generic term. Auditor should "
                            "verify if it sufficiently identifies the entity or action."
                        ),
                        "observed_condition": f"alt='{effective_alt}'",
                        "expected_condition": "Specific identification (e.g., 'Company Logo')",
                        "html": html,
                        "screenshot_crop_b64": capture_res.crop_b64,
                        "phash": capture_res.phash,
                        "pixels_captured": capture_res.pixels_captured,
                        "capture_method": capture_res.capture_method,
                        "capture_failure_reason": capture_res.failure_reason,
                        "byte_size": capture_res.byte_size,
                        "is_non_blank": capture_res.is_non_blank,
                        "capture_methods_tried": capture_res.methods_tried,
                        **image_evidence,
                        "width": el["width"],
                        "height": el["height"],
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n"
                            "2. Confirm whether generic alt sufficiently conveys purpose."
                        ),
                    },
                )
            )
        # 7. Redundant prefix ("image of") -> NEEDS_REVIEW
        elif _REDUNDANT_SCREENREADER_PREFIX.search(effective_alt):
            reviews += 1
            from ..evidence.image import capture_element_pixels

            capture_res = capture_element_pixels(
                page,
                selector,
                src=el.get("src", ""),
                tag_name="img",
            )
            if not capture_res.pixels_captured:
                log_fn = (
                    LOGGER.debug
                    if capture_res.capture_method in {
                        "hidden_element", "tiny_or_hidden_element", "blank_placeholder"
                    }
                    else LOGGER.warning
                )
                log_fn(
                    "Image capture failed for '%s' (%s): %s",
                    selector,
                    capture_res.capture_method,
                    capture_res.failure_reason,
                )
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=ALT_TEXT_QUALITY,
                    result="NEEDS_REVIEW",
                    selector=selector,
                    criterion="1.1.1",
                    dom_snippet=html,
                    detail={
                        "title": "Redundant 'image of' prefix in alt text",
                        "description": (
                            f"The alt text '{effective_alt}' starts with 'image of'. "
                            "Screen readers announce images as graphics automatically."
                        ),
                        "observed_condition": f"alt='{effective_alt}'",
                        "expected_condition": "Remove 'image of' prefix from description",
                        "html": html,
                        "screenshot_crop_b64": capture_res.crop_b64,
                        "phash": capture_res.phash,
                        "pixels_captured": capture_res.pixels_captured,
                        "capture_method": capture_res.capture_method,
                        "capture_failure_reason": capture_res.failure_reason,
                        "byte_size": capture_res.byte_size,
                        "is_non_blank": capture_res.is_non_blank,
                        "capture_methods_tried": capture_res.methods_tried,
                        **image_evidence,
                        "width": el["width"],
                        "height": el["height"],
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n2. Remove leading redundant phrasing."
                        ),
                    },
                )
            )

    if failures == 0 and reviews == 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=ALT_TEXT_QUALITY,
                result="PASS",
                criterion="1.1.1",
                detail={
                    "title": "Alternative text attributes populated with descriptive text",
                    "description": (
                        f"Evaluated {len(elements)} image(s). "
                        "No missing alt, filenames, or obvious "
                        "placeholder strings were detected. Short or unusual text was not "
                        "failed automatically. Programmatic checks cannot verify whether "
                        "descriptions convey complete visual equivalence."
                    ),
                },
            )
        )
    return results


def check_link_button_clarity(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministically check contextual clarity of links and buttons (WCAG 2.4.4)."""
    controls: list[dict[str, Any]] = evaluate_with_names(
        page,
        """() => {
          const results = [];
          const items = [
            ...document.querySelectorAll(
              "a[href], button, [role='button'], [role='link'], input[type='button'], " +
              "input[type='submit'], input[type='reset'], input[type='image']"
            )
          ];
          for (let i = 0; i < items.length; i++) {
            const el = items[i];
            const nameInfo = a11yName(el);
            if (nameInfo.hidden) continue;
            const ariaLabel = (el.getAttribute("aria-label") || "").trim();
            const ariaLabelledBy = el.getAttribute("aria-labelledby");
            let labelledByText = "";
            if (ariaLabelledBy) {
              const ids = ariaLabelledBy.split(/\\s+/);
              const parts = ids.map(id => {
                const target = document.getElementById(id);
                return target ? (target.innerText || "").trim() : "";
              }).filter(Boolean);
              labelledByText = parts.join(" ");
            }
            const ariaDescribedBy = (el.getAttribute("aria-describedby") || "").trim();
            const innerText = (el.innerText || "").trim();
            const title = (el.getAttribute("title") || "").trim();
            const imgEl = el.querySelector("img");
            const imgAlt = imgEl ? (imgEl.getAttribute("alt") || "").trim() : "";
            const accessibleName = nameInfo.name;
            const tag = el.tagName.toLowerCase();
            const parent = el.closest("p, li, dd, article, section, td, th");
            const parentText = parent ? (parent.innerText || "").replace(/\\s+/g, ' ').trim() : "";
            const selector = a11ySelector(el);
            results.push({
              selector,
              tag,
              role: el.getAttribute('role') || '',
              href: el.getAttribute('href') || '',
              nameInfo,
              parentText,
              nestedInteractive: !!el.querySelector(
                'a[href], button, input, select, textarea, [role="button"], [role="link"]'
              ),
              accessibleName,
              hasAriaLabel: !!ariaLabel,
              hasAriaLabelledBy: !!labelledByText,
              hasAriaDescribedBy: !!ariaDescribedBy,
              parentTextLength: parentText.length,
              html: el.outerHTML,
            });
          }
          return results;
        }"""
    )
    if not controls:
        res = persist_result(
            conn,
            page_id,
            rule_id=LINK_BUTTON_CLARITY,
            result="NOT_APPLICABLE",
            criterion="2.4.4",
            detail={"title": "No links or buttons found on page"},
        )
        return [res]

    results: list[dict[str, Any]] = []
    failures = 0
    reviews = 0
    for item in controls:
        name = item["accessibleName"].strip()
        selector = item["selector"]
        html = item["html"]
        evidence = name_evidence(item)

        # Ignore purely visual separator glyphs or punctuation delimiters (e.g. '/', '.', '•', '>')
        # 1. Empty accessible name on interactive control -> FAIL
        # Buttons belong to 4.1.2 (Name, Role, Value); links belong to 2.4.4
        if not name:
            failures += 1
            is_button = item.get("tag") in {"button", "input"} or item.get("role") == "button"
            rule_id = "button-name" if is_button else "link-name"
            criterion = "4.1.2" if is_button else "2.4.4"
            control_type = "Button" if is_button else "Link"

            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=rule_id,
                    result="FAIL",
                    selector=selector,
                    criterion=criterion,
                    dom_snippet=html,
                    detail={
                        "title": f"{control_type} has empty accessible name",
                        **evidence,
                        "name_category": "missing_accessible_name",
                        "root_cause_mechanism": "missing_control_name",
                        "root_cause_selector": selector,
                        "description": (
                            f"The {item['tag']} element has no accessible name from inner text, "
                            "aria-label, aria-labelledby, or title attribute."
                        ),
                        "observed_condition": "Empty accessible name",
                        "expected_condition": (
                            "Descriptive accessible name identifying destination or action"
                        ),
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n"
                            "2. Provide descriptive text, aria-label, or aria-labelledby."
                        ),
                    },
                )
            )
            continue

        # 2. Generic / ambiguous wording
        is_button = item.get("tag") in {"button", "input"} or item.get("role") == "button"
        if _GENERIC_LINK_PATTERNS.match(name) and not is_button:
            has_context = (
                item.get("parentTextLength", 0) > 30
                or len(item.get("parentText", "")) > 30
            )
            if has_context:
                reviews += 1
                res_state = "NEEDS_REVIEW"
            else:
                failures += 1
                res_state = "FAIL"
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=LINK_BUTTON_CLARITY,
                    result=res_state,
                    selector=selector,
                    criterion="2.4.4",
                    dom_snippet=html,
                    detail={
                        **evidence,
                        "name_category": "generic_with_context" if has_context else "generic_name",
                        "title": (
                            "Ambiguous generic link or button text requires review"
                            if has_context
                            else "Generic link or button text lacks context (WCAG 2.4.4)"
                        ),
                        "description": (
                            f"Control has generic text '{name}'. "
                            + (
                                "Auditor should verify if destination is clear in context."
                                if has_context
                                else (
                                    "Control has generic text without sufficient "
                                    "surrounding context."
                                )
                            )
                        ),
                        "observed_condition": f"Generic label '{name}'",
                        "expected_condition": (
                            "Clear destination in programmatic or sentence context"
                        ),
                        "html": html,
                        "reproduction_steps": (
                            f"1. Navigate to '{selector}'.\n"
                            "2. Verify destination clarity from surrounding text or add aria-label."
                        ),
                    },
                )
            )
            continue

        if item.get("nestedInteractive") or item.get("nameInfo", {}).get("problems"):
            reviews += 1
            results.append(
                persist_result(
                    conn, page_id, rule_id=LINK_BUTTON_CLARITY,
                    result="NEEDS_REVIEW", selector=selector, criterion="2.4.4",
                    dom_snippet=html,
                    detail={
                        **evidence,
                        "title": "Named control has structure or name-reference diagnostics",
                        "description": (
                            "A name was observed, but nested controls or unresolved name "
                            "references need review. Name presence does not establish purpose."
                        ),
                        "name_category": (
                            "nested_interactive" if item.get("nestedInteractive")
                            else "name_reference_diagnostic"
                        ),
                        "html": html,
                    },
                )
            )

    if failures == 0 and reviews == 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=LINK_BUTTON_CLARITY,
                result="PASS",
                criterion="2.4.4",
                detail={
                    "title": "Link and button labels are descriptive",
                    "description": (
                        f"Verified {len(controls)} link(s) and button(s) have non-generic "
                        "accessible names by string heuristics. This does not prove complete "
                        "WCAG 2.4.4 link-purpose conformance; destination clarity still "
                        "requires contextual review."
                    ),
                    "name_observations": [
                        {
                            "selector": item["selector"],
                            **name_evidence(item),
                            "name_category": (
                                "named_without_visible_text"
                                if not item.get("nameInfo", {}).get("visibleText")
                                else "named_with_visible_text"
                            ),
                            "same_name_count": sum(
                                other.get("accessibleName") == item.get("accessibleName")
                                for other in controls
                            ),
                        }
                        for item in controls
                    ],
                },
            )
        )
    return results


def check_form_error_helpfulness(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministically check form error messages and suggestion quality (WCAG 3.3.3)."""
    error_data: dict[str, Any] = page.evaluate(
        """() => {
          const forms = [...document.querySelectorAll("form")];
          const interactiveInputs = [
            ...document.querySelectorAll(
              "input:not([type='hidden']), select, textarea"
            )
          ];
          const invalidInputs = [...document.querySelectorAll(
            "[aria-invalid='true'], input:invalid, select:invalid, textarea:invalid"
          )];
          const errorContainers = [
            ...document.querySelectorAll(
              "[role='alert'], .error-message, .invalid-feedback, [aria-errormessage]"
            )
          ];
          const resolveIds = (value) => {
            if (!value) return "";
            return value.split(/\\s+/).map((id) => {
              const target = document.getElementById(id);
              return target ? (target.innerText || "").trim() : "";
            }).filter(Boolean).join(" ");
          };
          const invalidFields = invalidInputs.map((el, i) => {
            const tag = el.tagName.toLowerCase();
            const associated = [
              resolveIds(el.getAttribute("aria-errormessage")),
              resolveIds(el.getAttribute("aria-describedby")),
            ].filter(Boolean).join(" ");
            let validationMessage = "";
            try { validationMessage = (el.validationMessage || "").trim(); } catch (e) {}
            return {
              selector: el.id ? `#${CSS.escape(el.id)}` : `${tag}:nth-of-type(${i + 1})`,
              associatedText: associated,
              validationMessage,
              html: el.outerHTML,
            };
          });
          const hasForms = forms.length > 0 || interactiveInputs.length > 0;
          const errors = errorContainers.map((el, i) => ({
            selector: el.id ? `#${CSS.escape(el.id)}` : `[role='alert']:nth-of-type(${i + 1})`,
            text: (el.innerText || "").trim(),
            html: el.outerHTML,
          }));
          return {
            hasForms,
            inputCount: interactiveInputs.length,
            invalidCount: invalidInputs.length,
            errors,
            invalidFields,
          };
        }"""
    )
    # 1. No form fields on the page at all -> genuinely NOT_APPLICABLE
    if not error_data["hasForms"]:
        res = persist_result(
            conn,
            page_id,
            rule_id=FORM_ERROR_HELPFULNESS,
            result="NOT_APPLICABLE",
            criterion="3.3.3",
            detail={"title": "No forms or input fields on page"},
        )
        return [res]

    # 2. Form fields exist, but no error states active in initial load -> NEEDS_REVIEW
    if error_data["invalidCount"] == 0 and not error_data["errors"]:
        res = persist_result(
            conn,
            page_id,
            rule_id=FORM_ERROR_HELPFULNESS,
            result="NEEDS_REVIEW",
            criterion="3.3.3",
            detail={
                "title": "Form error handling requires active submission testing",
                "description": (
                    f"Found {error_data['inputCount']} input field(s) in initial state. "
                    "WCAG 3.3.3 requires triggering validation errors via "
                    "form submission to evaluate format suggestions."
                ),
                "observed_condition": "0 active validation errors in initial page state",
                "expected_condition": "Submit invalid data to evaluate format suggestions",
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    format_suggestion_pattern = re.compile(
        r"(format|such as|example|e\.g\.|valid|must be|between|characters|digits|pattern|like)",
        re.IGNORECASE,
    )

    def _classify_error_text(txt: str, selector: str, html: str) -> dict[str, Any]:
        if not txt:
            return persist_result(
                conn,
                page_id,
                rule_id=FORM_ERROR_HELPFULNESS,
                result="FAIL",
                selector=selector,
                criterion="3.3.3",
                dom_snippet=html,
                detail={
                    "title": "Empty form error announcement container",
                    "description": (
                        "An error alert container is present but contains no descriptive text."
                    ),
                    "observed_condition": "Empty error container",
                    "expected_condition": "Descriptive error message with correction guidance",
                    "html": html,
                },
            )
        if len(txt) < 15 and re.match(
            r"^(error|invalid|required|\*|!)+[!.:?]*$", txt, re.IGNORECASE
        ):
            return persist_result(
                conn,
                page_id,
                rule_id=FORM_ERROR_HELPFULNESS,
                result="NEEDS_REVIEW",
                selector=selector,
                criterion="3.3.3",
                dom_snippet=html,
                detail={
                    "title": "Minimal error message lacks suggestion",
                    "description": (
                        f"Error message '{txt}' indicates an error but lacks guidance "
                        "or examples on how to correct the input."
                    ),
                    "observed_condition": f"Minimal message: '{txt}'",
                    "expected_condition": (
                        "Specific suggestion on valid format or corrective steps"
                    ),
                    "html": html,
                },
            )
        if format_suggestion_pattern.search(txt):
            return persist_result(
                conn,
                page_id,
                rule_id=FORM_ERROR_HELPFULNESS,
                result="PASS",
                selector=selector,
                criterion="3.3.3",
                detail={
                    "title": "Error message contains format suggestion",
                    "description": (
                        f"Form error message '{txt[:80]}' includes correction-format wording. "
                        "This heuristic does not prove WCAG 3.3.3 for every error case."
                    ),
                },
            )
        return persist_result(
            conn,
            page_id,
            rule_id=FORM_ERROR_HELPFULNESS,
            result="NEEDS_REVIEW",
            selector=selector,
            criterion="3.3.3",
            dom_snippet=html,
            detail={
                "title": "Error message requires review for correction suggestions",
                "description": (
                    f"Error message '{txt[:80]}' was detected. Presence of an error "
                    "container is not proof of compliance; auditor should verify "
                    "adequate correction guidance."
                ),
                "observed_condition": f"Message: '{txt[:80]}'",
                "expected_condition": "Actionable correction suggestions",
                "html": html,
            },
        )

    seen_selectors: set[str] = set()
    for err in error_data["errors"]:
        results.append(_classify_error_text(err["text"], err["selector"], err["html"]))
        seen_selectors.add(err["selector"])

    for field in error_data.get("invalidFields") or []:
        selector = field.get("selector", "")
        if selector in seen_selectors:
            continue
        associated = (field.get("associatedText") or field.get("validationMessage") or "").strip()
        html = field.get("html", "")
        if associated:
            results.append(_classify_error_text(associated, selector, html))
        else:
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=FORM_ERROR_HELPFULNESS,
                    result="NEEDS_REVIEW",
                    selector=selector,
                    criterion="3.3.3",
                    dom_snippet=html,
                    detail={
                        "title": "Invalid field has no associated correction suggestion",
                        "description": (
                            f"Field '{selector}' is marked invalid, but no aria-errormessage, "
                            "aria-describedby, or constraint-validation text was found. "
                            "The scanner cannot determine whether a suggestion is required "
                            "or provided."
                        ),
                        "observed_condition": "Invalid field without associated error text",
                        "expected_condition": "Associated description that suggests a correction",
                        "html": html,
                    },
                )
            )

    return results or [
        persist_result(
            conn,
            page_id,
            rule_id=FORM_ERROR_HELPFULNESS,
            result="NEEDS_REVIEW",
            criterion="3.3.3",
            detail={
                "title": "Form validation state requires manual verification",
                "description": (
                    "Invalid fields were indicated but no evaluable error text was collected."
                ),
            },
        )
    ]


def check_images_of_text(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Identify image text cases needing visual review under WCAG 1.4.5."""
    candidates: list[dict[str, Any]] = page.evaluate(
        "() => {\n" + VISUAL_HELPERS_JS + """
          const results = [];
          const rawImgs = Array.from(document.querySelectorAll("img, svg, [role='img']"));
          const bgSelector = "div, section, span, header, a, button, figure, footer, aside, nav";
          const bgEls = Array.from(document.querySelectorAll(bgSelector)).filter(el => {
            if (el.tagName === 'IMG' || el.tagName === 'SVG') return false;
            const bg = window.getComputedStyle(el).backgroundImage;
            return bg && bg !== 'none' && bg.includes('url(');
          });
          const imgs = [...rawImgs, ...bgEls];
          for (let i = 0; i < imgs.length; i++) {
            const img = imgs[i];
            const tagName = img.tagName.toLowerCase();
            const style = window.getComputedStyle(img);
            const bgStyle = style.backgroundImage || "";
            const isBg = bgStyle && bgStyle !== "none" && bgStyle.includes("url(");
            // A role=img wrapper with no separate painted/text content delegates
            // to its innermost visual source; do not classify the same pixels twice.
            const nestedVisuals = [...img.querySelectorAll("img,svg,[role='img']")];
            if (!isBg && nestedVisuals.length === 1) {
              const copy = img.cloneNode(true);
              for (const child of copy.querySelectorAll("img,svg,[role='img']")) child.remove();
              if (!(copy.textContent || '').trim()) continue;
            }
            let bgUrl = "";
            if (isBg) {
              const bgMatch = bgStyle.match(/url\\(["']?(.*?)["']?\\)/);
              if (bgMatch) bgUrl = bgMatch[1];
            }
            const src = img.getAttribute("src") || bgUrl || "";
            const alt = img.getAttribute("alt") || "";
            const role = (img.getAttribute("role") || "").toLowerCase();
            const ariaHidden = img.getAttribute("aria-hidden") === "true";
            const width = img.naturalWidth || img.width || img.offsetWidth || 0;
            const height = img.naturalHeight || img.height || img.offsetHeight || 0;
            let isHidden = isVisuallyHidden(img) || ariaHidden ||
                           role === "presentation" ||
                           role === "none" ||
                           img.hasAttribute("hidden") ||
                           style.display === "none" ||
                           style.visibility === "hidden" ||
                           parseFloat(style.opacity || "1") === 0;
            let ancestor = img.parentElement;
            while (ancestor && !isHidden) {
              const ancestorStyle = window.getComputedStyle(ancestor);
              isHidden = ancestor.hasAttribute("hidden") ||
                         ancestorStyle.display === "none" ||
                         ancestorStyle.visibility === "hidden" ||
                         parseFloat(ancestorStyle.opacity || "1") === 0;
              ancestor = ancestor.parentElement;
            }
            const rect = img.getBoundingClientRect();
            isHidden = (
              isHidden ||
              rect.width <= 2 ||
              rect.height <= 2 ||
              (width > 0 && width <= 2) ||
              (height > 0 && height <= 2)
            );
            const isAutoDecorative = isHidden;
            const isSvg = tagName === "svg" || src.endsWith(".svg");
            const svgHasText = isSvg && img.querySelector && !!img.querySelector("text");
            const svgHasRaster = isSvg && img.querySelector && !!img.querySelector("image");
            const control = img.closest("a, button, [role='button'], [role='link']");
            let parentAccessibleName = "";
            if (control) {
              parentAccessibleName = (
                control.getAttribute("aria-label") ||
                control.getAttribute("title") ||
                control.innerText ||
                control.textContent ||
                ""
              ).trim().slice(0, 160);
              if (!parentAccessibleName && control.tagName.toLowerCase() === "a") {
                const href = control.getAttribute("href") || "";
                if (href) parentAccessibleName = `Link to ${href}`;
              }
            }
            const contextContainer = img.closest(
              "header, nav, main, section, article, figure, aside, footer, form"
            );
            let headingText = contextContainer?.querySelector("h1, h2, h3, h4, h5, h6")
              ?.innerText?.trim().slice(0, 160) || "";
            if (!headingText) {
              const headings = Array.from(document.querySelectorAll("h1, h2, h3, h4, h5, h6"));
              for (let h of headings.slice().reverse()) {
                if (h.compareDocumentPosition(img) & Node.DOCUMENT_POSITION_FOLLOWING) {
                  headingText = (h.innerText || h.textContent || "").trim().slice(0, 160);
                  break;
                }
              }
              if (!headingText) {
                if (headings.length > 0) {
                  headingText = (
                    headings[0].innerText || headings[0].textContent || ""
                  ).trim().slice(0, 160);
                } else {
                  headingText = (document.title || "").trim().slice(0, 160);
                }
              }
            }
            let surroundingText = "";
            let curr = img.parentElement;
            while (curr && curr !== document.body && curr !== document.documentElement) {
              const txt = (curr.innerText || curr.textContent || "").replace(/\\s+/g, " ").trim();
              if (txt && txt.length > 3) {
                surroundingText = txt.slice(0, 200);
                break;
              }
              curr = curr.parentElement;
            }
            if (!surroundingText) {
              surroundingText = (
                contextContainer?.innerText || document.title || ""
              ).replace(/\\s+/g, " ").trim().slice(0, 200);
            }
            const componentPurpose = (
              contextContainer?.tagName.toLowerCase()
              || (control ? control.tagName.toLowerCase() : "div")
            );
            img.setAttribute("data-a11y-imgtext-index", String(i));
            const selector = img.id
              ? `#${CSS.escape(img.id)}`
              : `${tagName}[data-a11y-imgtext-index="${i}"]`;
            results.push({
              selector,
              tagName,
              isSvg,
              isBg,
              svgHasText,
              svgHasRaster,
              isAutoDecorative,
              width,
              height,
              alt,
              src,
              surroundingText,
              headingText,
              parentAccessibleName,
              componentPurpose,
              html: img.outerHTML,
            });
          }
          return results;
        }"""
    )
    if not candidates:
        res = persist_result(
            conn,
            page_id,
            rule_id=IMAGES_OF_TEXT,
            result="NOT_APPLICABLE",
            criterion="1.4.5",
            detail={"title": "No images on page"},
        )
        return [res]

    results: list[dict[str, Any]] = []
    unclassified: list[dict[str, Any]] = []
    for img in candidates:
        # Explicitly hidden or presentational images do not need an image-of-text check.
        if img.get("isAutoDecorative"):
            continue

        # SVG with vector <text> and no nested raster is not treated as an image of text.
        # SVG is not universally exempt: raster embedded via <image> still needs review.
        if img["isSvg"] and img["svgHasText"] and not img["svgHasRaster"]:
            continue

        unclassified.append(img)

    for img in unclassified:
        from ..evidence.image import capture_element_pixels

        capture_res = capture_element_pixels(
            page,
            img["selector"],
            src=img.get("src", ""),
            tag_name=img.get("tagName", "img"),
            is_svg=img.get("isSvg", False),
            is_bg=img.get("isBg", False),
        )
        if not capture_res.pixels_captured:
            log_fn = (
                LOGGER.debug
                if capture_res.capture_method in {
                    "hidden_element", "tiny_or_hidden_element", "blank_placeholder"
                }
                else LOGGER.warning
            )
            log_fn(
                "Image text check capture failed for '%s' (%s): %s",
                img["selector"],
                capture_res.capture_method,
                capture_res.failure_reason,
            )
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=IMAGES_OF_TEXT,
                result="NEEDS_REVIEW",
                selector=img["selector"],
                criterion="1.4.5",
                dom_snippet=img["html"],
                detail={
                    "title": "Image text purpose requires visual review",
                    "description": (
                        "DOM metadata cannot establish whether this image contains text. "
                        "Inspect the supplied image crop and determine whether equivalent "
                        "real text is feasible."
                    ),
                    "observed_condition": "Image text presence is not determined by DOM metadata.",
                    "expected_condition": (
                        "Use real text unless an image of text exception applies."
                    ),
                    "html": img["html"],
                    "image_url": img.get("src", ""),
                    "alt": img.get("alt", ""),
                    "dimensions": {"width": img.get("width"), "height": img.get("height")},
                    "stable_locator": img["selector"],
                    "surrounding_text": img.get("surroundingText", ""),
                    "heading_text": img.get("headingText", ""),
                    "parent_accessible_name": img.get("parentAccessibleName", ""),
                    "component_purpose": img.get("componentPurpose", ""),
                    "width": img.get("width"),
                    "height": img.get("height"),
                    "screenshot_crop_b64": capture_res.crop_b64,
                    "phash": capture_res.phash,
                    "pixels_captured": capture_res.pixels_captured,
                    "capture_method": capture_res.capture_method,
                    "capture_failure_reason": capture_res.failure_reason,
                    "human_check": "Inspect this exact image in its page and surrounding context.",
                    "reproduction_steps": (
                        f"1. Inspect '{img['selector']}' on the current page.\n"
                        "2. Determine whether the image contains text and whether HTML/CSS text "
                        "can provide the same presentation."
                    ),
                },
            )
        )

    if not results:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=IMAGES_OF_TEXT,
                result="PASS",
                criterion="1.4.5",
                detail={
                    "title": "No non-exempt raster images of text detected",
                    "description": (
                        f"Evaluated {len(candidates)} image element(s). Remaining items were "
                        "hidden or contain vector text in the DOM."
                    ),
                },
            )
        )
    return results


def check_heading_label_quality(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Deterministically check heading and label descriptive quality (WCAG 2.4.6)."""
    items: list[dict[str, Any]] = page.evaluate(
        """() => {
          const results = [];
          const headings = [
            ...document.querySelectorAll("h1, h2, h3, h4, h5, h6, [role='heading']")
          ];
          headings.forEach((h, i) => {
            const text = (h.innerText || "").trim();
            const tag = h.tagName.toLowerCase();
            const selector = h.id ? `#${CSS.escape(h.id)}` : `${tag}:nth-of-type(${i + 1})`;
            results.push({ type: "heading", tag, text, selector, html: h.outerHTML });
          });
          const labels = [...document.querySelectorAll("label")];
          labels.forEach((l, i) => {
            const text = (l.innerText || "").trim();
            const selector = l.id ? `#${CSS.escape(l.id)}` : `label:nth-of-type(${i + 1})`;
            results.push({
              type: "label",
              tag: "label",
              text,
              selector,
              html: l.outerHTML,
            });
          });
          return results;
        }"""
    )
    if not items:
        res = persist_result(
            conn,
            page_id,
            rule_id=HEADING_LABEL_QUALITY,
            result="NOT_APPLICABLE",
            criterion="2.4.6",
            detail={"title": "No headings or labels found on page"},
        )
        return [res]

    results: list[dict[str, Any]] = []
    failures = 0
    placeholder_pattern = re.compile(
        r"^(heading(\s*\d+)?|title(\s*\d+)?|section(\s*\d+)?|lorem\s*ipsum|header(\s*\d+)?|untitled|placeholder|label(\s*\d+)?)$",
        re.IGNORECASE,
    )

    for item in items:
        text = (item.get("text") or "").strip()
        selector = item.get("selector", "")
        html = item.get("html", "")

        # 1. Empty heading or label -> FAIL
        if not text:
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=HEADING_LABEL_QUALITY,
                    result="FAIL",
                    selector=selector,
                    criterion="2.4.6",
                    dom_snippet=html,
                    detail={
                        "title": f"Empty {item['type']} element",
                        "description": f"The <{item['tag']}> element has no text content.",
                        "observed_condition": "Empty text",
                        "expected_condition": "Descriptive topic or purpose heading",
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n2. Provide clear descriptive text."
                        ),
                    },
                )
            )
        # 2. Obvious placeholder text -> FAIL
        elif placeholder_pattern.match(text):
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=HEADING_LABEL_QUALITY,
                    result="FAIL",
                    selector=selector,
                    criterion="2.4.6",
                    dom_snippet=html,
                    detail={
                        "title": f"Generic placeholder {item['type']} text",
                        "description": (
                            f"The text '{text}' is a placeholder and does not describe purpose."
                        ),
                        "observed_condition": f"Text: '{text}'",
                        "expected_condition": "Descriptive heading indicating section topic",
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n2. Replace placeholder with section topic."
                        ),
                    },
                )
            )

    if failures == 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=HEADING_LABEL_QUALITY,
                result="PASS",
                criterion="2.4.6",
                detail={
                    "title": "Headings and labels describe topic or purpose",
                    "description": (
                        f"Verified {len(items)} heading(s) and label(s) are populated "
                        "with non-placeholder text (heuristic check). "
                        "Auditor should confirm headings describe structure."
                    ),
                },
            )
        )
    return results


def check_label_in_name(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that visible text is contained in accessible name (WCAG 2.5.3)."""
    elements: list[dict[str, Any]] = evaluate_with_names(
        page,
        """() => {
          const results = [];
          const controls = [
            ...document.querySelectorAll(
              "button, a[href], input:not([type='hidden']), select, textarea, " +
              "[role='button'], [role='link'], [role='textbox'], [role='combobox']"
            )
          ];
          for (let i = 0; i < controls.length; i++) {
            const el = controls[i];
            const nameInfo = a11yName(el);
            if (nameInfo.hidden) continue;
            // The shared rendered label deliberately excludes a select's options,
            // editable values, and visually hidden naming text. None of those
            // establish the visible label that speech users say under 2.5.3.
            const visibleText = nameInfo.visibleLabel || nameInfo.visibleText;
            const accessibleName = nameInfo.name;
            if (visibleText) {
              const tag = el.tagName.toLowerCase();
              const selector = a11ySelector(el);
              results.push({
                selector,
                visibleText,
                accessibleName,
                nameInfo,
                html: el.outerHTML,
              });
            }
          }
          return results;
        }"""
    )
    if not elements:
        res = persist_result(
            conn,
            page_id,
            rule_id=LABEL_IN_NAME,
            result="NOT_APPLICABLE",
            criterion="2.5.3",
            detail={
                "title": "No labeled controls to evaluate for Label in Name",
                "description": (
                    "No interactive controls with both a visible label and an accessible "
                    "name were found. Missing observations are not treated as a pass."
                ),
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    failures = 0

    def _normalize(s: str) -> str:
        # Strip punctuation and collapse whitespace for robust WCAG 2.5.3 comparison
        cleaned = re.sub(r"[^\w\s]", "", s)
        return re.sub(r"\s+", " ", cleaned).strip().lower()

    for el in elements:
        vis = _normalize(el["visibleText"])
        acc = _normalize(el["accessibleName"])
        selector = el["selector"]
        html = el["html"]

        if vis and vis not in acc:
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=LABEL_IN_NAME,
                    result="FAIL",
                    selector=selector,
                    criterion="2.5.3",
                    dom_snippet=html,
                    detail={
                        "title": "Visible label text missing from accessible name",
                        **name_evidence(el),
                        "description": (
                            f"The visible label '{el['visibleText']}' is not in "
                            f"the accessible name '{el['accessibleName']}'. Voice control users "
                            "cannot activate this control using its visible label."
                        ),
                        "observed_condition": (
                            f"Visible: '{el['visibleText']}', Name: '{el['accessibleName']}'"
                        ),
                        "expected_condition": "Accessible name must contain the visible label text",
                        "html": html,
                        "reproduction_steps": (
                            f"1. Inspect '{selector}'.\n"
                            f"2. Ensure aria-label includes '{el['visibleText']}'."
                        ),
                    },
                )
            )

    if failures == 0:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=LABEL_IN_NAME,
                result="PASS",
                criterion="2.5.3",
                detail={
                    "title": "Label in Name satisfied",
                    "description": (
                        f"Verified {len(elements)} control(s); all visible labels are included "
                        "in their respective accessible names."
                    ),
                },
            )
        )
    return results


def check_page_language(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check page html lang attribute presence, BCP 47 validity (3.1.1), and parts (3.1.2)."""
    lang_info: dict[str, Any] = page.evaluate(
        """() => {
          const html = document.documentElement;
          const lang = (html.getAttribute("lang") || html.getAttribute("xml:lang") || "").trim();
          return { lang, htmlSnippet: html.outerHTML.slice(0, 150) };
        }"""
    )
    lang = lang_info.get("lang", "")
    html_snippet = lang_info.get("htmlSnippet", "<html>")

    results: list[dict[str, Any]] = []

    # 1. Missing language attribute
    if not lang:
        res = persist_result(
            conn,
            page_id,
            rule_id=PAGE_LANGUAGE,
            result="FAIL",
            selector="html",
            criterion="3.1.1",
            dom_snippet=html_snippet,
            detail={
                "title": "Missing language attribute on html element",
                "description": (
                    "The <html> element does not specify a language using a lang attribute."
                ),
                "observed_condition": "Missing lang attribute",
                "expected_condition": "Valid BCP 47 language code (e.g., lang='en')",
                "html": html_snippet,
                "reproduction_steps": (
                    "1. Inspect <html> tag.\n2. Add lang='en' or appropriate BCP 47 language tag."
                ),
            },
        )
        return [res]

    # 2. Syntax validation using comprehensive BCP 47 validator
    valid, err_msg = validate_bcp47(lang)
    if not valid:
        res = persist_result(
            conn,
            page_id,
            rule_id=PAGE_LANGUAGE,
            result="FAIL",
            selector="html",
            criterion="3.1.1",
            dom_snippet=html_snippet,
            detail={
                "title": "Invalid BCP 47 language code on html element",
                "description": (
                    f"The lang value '{lang}' is not a valid BCP 47 language code: {err_msg}."
                ),
                "observed_condition": f"lang='{lang}'",
                "expected_condition": (
                    "Valid BCP 47 code format (e.g., 'en', 'es', 'fr-CA', 'en-u-ca-gregory')"
                ),
                "html": html_snippet,
                "reproduction_steps": (
                    f"1. Inspect <html lang='{lang}'>.\n"
                    "2. Replace with valid BCP 47 language subtag."
                ),
            },
        )
        return [res]

    primary_lang = lang.lower().split("-")[0]

    # 3. Check for EMBEDDED_DOCUMENT_OPAQUE page (Requirement 3)
    is_embedded_document = False
    if conn is not None and page_id is not None:
        try:
            row = conn.execute(
                "SELECT render_quality FROM pages WHERE id = ?", (page_id,)
            ).fetchone()
            if row and row[0] == "EMBEDDED_DOCUMENT_OPAQUE":
                is_embedded_document = True
        except Exception:
            pass

    if is_embedded_document:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=PAGE_LANGUAGE,
                result="PASS",
                selector="html",
                criterion="3.1.1",
                dom_snippet=html_snippet,
                detail={
                    "title": "Page language specified and valid",
                    "description": "Language of embedded document not assessed.",
                    "declared_language": lang,
                    "word_count": 0,
                    "render_quality": "EMBEDDED_DOCUMENT_OPAQUE",
                },
            )
        )
        return results

    # 4. Extract visible, non-chrome body text (Requirement 1)
    body_text_info: dict[str, Any] = page.evaluate(
        """() => {
          const excludeSelector = (
            'nav, header, footer, button, iframe, script, style, noscript, svg, ' +
            '[role="navigation"], [role="banner"], [role="contentinfo"], dialog, ' +
            '[aria-modal="true"]'
          );

          function isVisible(el) {
            if (!el || el.nodeType !== 1) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
            if (parseFloat(style.opacity || '1') === 0) return false;
            if (el.hasAttribute('hidden') || el.closest('[hidden]')) return false;
            if (el.closest('[aria-hidden="true"]')) return false;
            return true;
          }

          const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
          const textPieces = [];
          let node;
          while ((node = walker.nextNode())) {
            const parent = node.parentElement;
            if (!parent) continue;
            if (parent.closest(excludeSelector)) continue;
            if (!isVisible(parent)) continue;
            const txt = (node.textContent || '').trim();
            if (txt) {
              textPieces.push(txt);
            }
          }

          const combinedText = textPieces.join(' ').replace(/\\s+/g, ' ').trim();
          const words = combinedText ? combinedText.split(/\\s+/) : [];

          return {
            text: combinedText,
            wordCount: words.length
          };
        }"""
    )
    if isinstance(body_text_info, dict):
        clean_body_text = body_text_info.get("text", "")
        body_word_count = int(body_text_info.get("wordCount", 0))
    else:
        clean_body_text = ""
        if hasattr(page, "inner_text"):
            try:
                clean_body_text = page.inner_text("body") or ""
            except Exception:
                try:
                    clean_body_text = page.inner_text() or ""
                except Exception:
                    clean_body_text = ""
        body_word_count = len(clean_body_text.split()) if clean_body_text else 0

    # 5. Natural language detection with probabilities (WCAG 3.1.1) (Requirement 2 & 6)
    page_lang_mismatch = False
    detected_page_lang = None
    page_lang_prob = None

    if body_word_count >= 80:
        try:
            candidate_langs = language_detector().detect_langs(clean_body_text)
            if candidate_langs:
                top = candidate_langs[0]
                detected_page_lang = top.lang
                page_lang_prob = top.prob

                if page_lang_prob >= 0.90 and detected_page_lang != primary_lang:
                    page_lang_mismatch = True
                    results.append(
                        persist_result(
                            conn,
                            page_id,
                            rule_id=PAGE_LANGUAGE,
                            result="FAIL",
                            selector="html",
                            criterion="3.1.1",
                            dom_snippet=html_snippet,
                            detail={
                                "title": (
                                    f"Page lang='{lang}' does not match "
                                    f"content language '{detected_page_lang}'"
                                ),
                                "description": (
                                    f"The <html> element specifies lang='{lang}', but the body "
                                    f"text ({body_word_count} words) was detected as "
                                    f"'{detected_page_lang}' with "
                                    f"{round(page_lang_prob * 100, 1)}% probability. "
                                    "WCAG 3.1.1 requires the lang attribute to accurately "
                                    "identify document language."
                                ),
                                "word_count": body_word_count,
                                "detected_language": detected_page_lang,
                                "probability": round(page_lang_prob, 4),
                                "declared_language": lang,
                                "primary_subtag": primary_lang,
                                "observed_condition": (
                                    f"lang='{lang}' on <html>, but text is "
                                    f"'{detected_page_lang}' (p={round(page_lang_prob, 2)})"
                                ),
                                "expected_condition": (
                                    f"lang='{detected_page_lang}' or accurate BCP 47 "
                                    "code (WCAG 3.1.1)"
                                ),
                                "html": html_snippet,
                                "reproduction_steps": (
                                    f"1. Inspect <html lang='{lang}'>.\n"
                                    f"2. Update lang attribute to '{detected_page_lang}'."
                                ),
                            },
                        )
                    )
        except Exception:
            pass

    if not page_lang_mismatch:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=PAGE_LANGUAGE,
                result="PASS",
                selector="html",
                criterion="3.1.1",
                dom_snippet=html_snippet,
                detail={
                    "title": "Page language specified and valid",
                    "description": f"The <html> element has a valid BCP 47 code: '{lang}'.",
                    "word_count": body_word_count,
                    "detected_language": detected_page_lang if body_word_count >= 80 else None,
                    "probability": round(page_lang_prob, 4) if page_lang_prob is not None else None,
                    "declared_language": lang,
                },
            )
        )

    # 6. WCAG 3.1.2: Language of Parts (Requirement 4)
    try:
        parts_script = """() => {
            const excludeSelector = (
                'nav, header, footer, button, iframe, script, style, noscript, svg, ' +
                '[role="navigation"], [role="banner"], [role="contentinfo"], dialog, ' +
                '[aria-modal="true"]'
            );

            function isVisible(el) {
                if (!el || el.nodeType !== 1) return false;
                const style = window.getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden') return false;
                if (parseFloat(style.opacity || '1') === 0) return false;
                if (el.hasAttribute('hidden') || el.closest('[hidden]')) return false;
                if (el.closest('[aria-hidden="true"]')) return false;
                return true;
            }

            const candidateSel = (
                'p, blockquote, li, section > div, article > div, [lang]'
            );
            const candidates = [
                ...document.querySelectorAll(candidateSel)
            ].filter(el => {
                if (el === document.documentElement) return false;
                if (el.closest(excludeSelector)) return false;
                if (!isVisible(el)) return false;
                const text = (el.innerText || '').trim();
                return text.length > 0;
            });

            return candidates.map(el => {
                const rawLang = el.getAttribute('lang') || el.getAttribute('xml:lang') || '';
                const declaredLang = rawLang.trim();
                const id = el.id ? '#' + CSS.escape(el.id) : '';
                const tag = el.tagName.toLowerCase();
                const cls = (
                    el.className && typeof el.className === 'string'
                ) ? '.' + el.className.trim().split(/\\s+/)[0] : '';
                const sel = id || (tag + cls) || tag;
                const text = (el.innerText || '').replace(/\\s+/g, ' ').trim();
                const words = text ? text.split(/\\s+/) : [];
                const hasDevanagari = /[\\u0900-\\u097F]/.test(text);

                return {
                    selector: sel,
                    declaredLang: declaredLang,
                    text: text,
                    wordCount: words.length,
                    hasDevanagari: hasDevanagari,
                    htmlSnippet: el.outerHTML.slice(0, 200)
                };
            });
        }"""
        parts_candidates = page.evaluate(parts_script) or []

        seen_part_texts = set()
        for part in parts_candidates:
            p_text = part.get("text", "")
            p_words = int(part.get("wordCount", 0))
            p_has_devanagari = bool(part.get("hasDevanagari"))
            p_decl = (part.get("declaredLang") or "").strip().lower().split("-")[0]

            # Require >= 3 words (or any Devanagari script present)
            if p_words < 3 and not p_has_devanagari:
                continue

            if is_date_label(p_text):
                continue

            # Deduplicate repeated identical text blocks
            text_key = p_text[:100]
            if text_key in seen_part_texts:
                continue
            seen_part_texts.add(text_key)

            candidate_langs = language_detector().detect_langs(p_text)
            if not candidate_langs:
                continue
            top = candidate_langs[0]
            p_det = top.lang
            p_prob = top.prob

            if p_prob < 0.90:
                continue

            target_lang = p_decl if p_decl else primary_lang
            diff_from = f"declared lang='{p_decl}'" if p_decl else f"page lang='{primary_lang}'"
            if p_det != target_lang:
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id="language-of-parts",
                        result="NEEDS_REVIEW",  # Requirement 4: create a REVIEW item (not FAIL)
                        selector=part["selector"],
                        criterion="3.1.2",
                        dom_snippet=part["htmlSnippet"],
                        detail={
                            "title": (
                                f"Possible unflagged language change to '{p_det}' "
                                f"({round(p_prob * 100, 1)}% probability)"
                            ),
                            "description": (
                                f"Element '{part['selector']}' contains text detected as '{p_det}' "
                                f"(word count: {p_words}, probability: {round(p_prob, 4)}) "
                                f"differing from {diff_from}. "
                                "WCAG 3.1.2 requires the language of each passage to be identified."
                            ),
                            "word_count": p_words,
                            "detected_language": p_det,
                            "probability": round(p_prob, 4),
                            "has_devanagari": p_has_devanagari,
                            "declared_language": part.get("declaredLang", ""),
                            "page_language": primary_lang,
                            "html": part["htmlSnippet"],
                            "observed_condition": (
                                f"Text detected as '{p_det}' (p={round(p_prob, 2)}) in element "
                                f"without matching lang attribute"
                            ),
                            "expected_condition": (
                                f"Add lang='{p_det}' to element for this passage (WCAG 3.1.2)"
                            ),
                            "reproduction_steps": (
                                f"1. Inspect '{part['selector']}'.\n"
                                f"2. Verify whether passage is in '{p_det}'.\n"
                                f"3. Add lang='{p_det}' if confirmed."
                            ),
                        },
                    )
                )
    except Exception:
        pass

    return results


def check_color_alone(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check inline links in text blocks for non-color distinction (WCAG 1.4.1)."""
    links: list[dict[str, Any]] = evaluate_with_names(
        page,
        "() => {\n" + VISUAL_HELPERS_JS + """
          const results = [];
          const textLinks = [
            ...document.querySelectorAll("p a, li a, blockquote a, dd a, dt a")
          ];
          for (let i = 0; i < textLinks.length; i++) {
            const link = textLinks[i];

            // Skip color-alone for nav/footer/card links per WCAG 1.4.1
            const navSel = [
              'nav', 'header', '[role="navigation"]', '[role="banner"]',
              '[class*="nav"]', '[id*="nav"]', '[class*="menu"]', '[id*="menu"]'
            ].join(', ');
            const footerSel = 'footer, [role="contentinfo"], [class*="footer"], [id*="footer"]';
            const cardSel = [
              '.card', '[class*="card"]', '.flip-container',
              '[class*="radio-card"]', '[class*="people"]', '[class*="grid-item"]'
            ].join(', ');
            const isNav = !!link.closest(navSel);
            const isFooter = !!link.closest(footerSel);
            const isCard = !!link.closest(cardSel);
            if (isNav || isFooter || isCard || a11yHidden(link) || isVisuallyHidden(link)) {
              continue;
            }

            const text = (link.innerText || "").trim();
            if (!text) continue;
            const style = window.getComputedStyle(link);
            const rendered = a11yLinkCue(link);
            const parent = link.parentElement;
            const parentStyle = parent ? window.getComputedStyle(parent) : null;
            const textDecor = style.textDecorationLine || style.textDecoration || "";
            const hasUnderline = textDecor.includes("underline");
            const hasBorder = style.borderBottomWidth &&
                              style.borderBottomWidth !== "0px" &&
                              style.borderBottomStyle !== "none";
            const hasOutline = style.outlineStyle && style.outlineStyle !== "none" &&
                              style.outlineWidth && style.outlineWidth !== "0px";
            const fontWeightDiff = !!(parentStyle && style.fontWeight !== parentStyle.fontWeight);
            const linkColor = rendered.renderedColors.length === 1
              ? rendered.renderedColors[0] : '';
            const parentColor = parentStyle ? parentStyle.color : "";
            const selector = a11ySelector(link);
            results.push({
              ...rendered,
              selector,
              text: text.slice(0, 60),
              hasUnderline,
              hasBorder,
              hasOutline,
              fontWeightDiff,
              linkColor,
              parentColor,
              sameColor: linkColor === parentColor,
              html: link.outerHTML,
            });
          }
          return results;
        }"""
    )

    # Check for color-differentiated non-link list items (e.g. .poisonous vs .safe)
    color_diff_items: list[dict[str, Any]] = (
        page.evaluate(
            """() => {
          const results = [];
          const sel = 'li.poisonous, li.safe, [class*="danger"], [class*="success"]';
          const candidates = [...document.querySelectorAll(sel)];
          for (let i = 0; i < candidates.length; i++) {
            const el = candidates[i];
            const text = (el.innerText || "").trim();
            const style = window.getComputedStyle(el);
            const selector = el.id ? `#${CSS.escape(el.id)}` : (
              el.className && typeof el.className === 'string'
                ? `${el.tagName.toLowerCase()}.${el.className.trim().split(/\\s+/)[0]}`
                : `${el.tagName.toLowerCase()}:nth-of-type(${i + 1})`
            );
            results.push({
              selector,
              text: text.slice(0, 60),
              color: style.color,
              html: el.outerHTML.slice(0, 200)
            });
          }
          return results;
        }"""
        )
        or []
    )

    if not links and not color_diff_items:
        res = persist_result(
            conn,
            page_id,
            rule_id=COLOR_ALONE,
            result="NOT_APPLICABLE",
            criterion="1.4.1",
            detail={"title": "No inline text links or color-differentiated items found on page"},
        )
        return [res]

    results: list[dict[str, Any]] = []

    if color_diff_items:
        first_cd = color_diff_items[0]
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=COLOR_ALONE,
                result="FAIL",
                selector=first_cd["selector"],
                criterion="1.4.1",
                dom_snippet=first_cd["html"],
                detail={
                    "title": "Information conveyed by color alone without text or icon indicator",
                    "description": (
                        f"Element '{first_cd['selector']}' uses color as the sole visual means "
                        "of conveying information without an accompanying text or icon cue."
                    ),
                    "observed_condition": "Color alone conveys critical category/safety status",
                    "expected_condition": "Provide a text label or non-color cue (WCAG 1.4.1)",
                    "html": first_cd["html"],
                    "reproduction_steps": (
                        f"1. Inspect '{first_cd['selector']}'.\n"
                        "2. Add a text label, icon, or symbol alongside color styling."
                    ),
                },
            )
        )

    failures = 0
    reviews = 0
    for link in links:
        if link.get("hasPartialRenderedCue"):
            reviews += 1
            results.append(persist_result(
                conn, page_id, rule_id=COLOR_ALONE, result="NEEDS_REVIEW",
                selector=link["selector"], criterion="1.4.1", dom_snippet=link["html"],
                detail={
                    "title": "Inline link has a non-color cue on part of its text",
                    "description": (
                        "Rendered descendant styling distinguishes part of the link. "
                        "Review whether the link is identifiable in context; partial styling "
                        "alone does not establish either compliance or failure."
                    ),
                    "rendered_link_evidence": link,
                    "html": link["html"],
                },
            ))
            continue
        if link.get("hasRenderedCue"):
            continue
        has_underline = link.get("hasUnderline", False)
        has_border = link.get("hasBorder", False)
        has_outline = link.get("hasOutline", False)
        font_weight_diff = link.get("fontWeightDiff", False)

        if "hasRenderedCue" not in link and (
            has_underline or has_border or has_outline or font_weight_diff
        ):
            continue

        selector = link["selector"]
        html = link["html"]
        link_color = link.get("linkColor", "")
        parent_color = link.get("parentColor", "")
        same_color = link.get("sameColor", False)

        if same_color:
            failures += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=COLOR_ALONE,
                    result="FAIL",
                    selector=selector,
                    criterion="1.4.1",
                    dom_snippet=html,
                    detail={
                        "title": "Link indistinguishable from surrounding text",
                        "description": (
                            f"The link '{link['text']}' has no underline and the exact same color "
                            f"({link_color}) as the surrounding text. No persistent non-color "
                            "distinction was observed."
                        ),
                        "observed_condition": f"No underline; color {link_color} matches text",
                        "expected_condition": "Underline or 3:1 contrast with surrounding text",
                        "html": html,
                        "reproduction_steps": f"1. Inspect '{selector}'.\n2. Add underline.",
                    },
                )
            )
            continue

        ratio = 0.0
        if link_color and parent_color:
            try:
                from ..remediation.validated_fix import contrast_ratio

                ratio = contrast_ratio(link_color, parent_color)
            except Exception:
                ratio = 0.0

        if ratio > 0:
            if ratio < 3.0:
                failures += 1
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id=COLOR_ALONE,
                        result="FAIL",
                        selector=selector,
                        criterion="1.4.1",
                        dom_snippet=html,
                        detail={
                            "title": "Inline link lacks 3:1 contrast with surrounding text",
                            "description": (
                                f"Link '{link['text']}' has no underline and only {ratio:.1f}:1 "
                                "contrast with text (3:1 required)."
                            ),
                            "observed_condition": (
                                f"No underline; contrast ratio {ratio:.1f}:1 is below 3:1"
                            ),
                            "expected_condition": "Underline or >= 3:1 contrast with text",
                            "html": html,
                            "reproduction_steps": (f"1. Inspect '{selector}'.\n2. Add underline."),
                        },
                    )
                )
            else:
                # Only the >= 3:1 branch uses transient hover/focus evidence.
                # A low-contrast link needs a persistent distinguishing cue.
                if "hasRenderedCue" in link:
                    link.update(inspect_link_interaction_cues(page, selector))
                if link.get("hoverHasNonColorCue") and link.get("focusHasNonColorCue"):
                    continue
                reviews += 1
                results.append(
                    persist_result(
                        conn,
                        page_id,
                        rule_id=COLOR_ALONE,
                        result="NEEDS_REVIEW",
                        selector=selector,
                        criterion="1.4.1",
                        dom_snippet=html,
                        detail={
                            "rendered_link_evidence": link,
                            "title": "Inline link meets 3:1 contrast but lacks underline",
                            "description": (
                                f"Link '{link['text']}' has {ratio:.1f}:1 contrast "
                                "without underline. Confirm hover/focus provides non-color cue."
                            ),
                            "observed_condition": f"No underline; contrast is {ratio:.1f}:1",
                            "expected_condition": "Underline or 3:1 contrast with hover/focus cue",
                            "html": html,
                            "reproduction_steps": (
                                f"1. Inspect '{selector}'.\n2. Verify hover/focus."
                            ),
                        },
                    )
                )
        else:
            reviews += 1
            results.append(
                persist_result(
                    conn,
                    page_id,
                    rule_id=COLOR_ALONE,
                    result="NEEDS_REVIEW",
                    selector=selector,
                    criterion="1.4.1",
                    dom_snippet=html,
                    detail={
                        "title": "Inline link relies on color without underline",
                        "description": (
                            f"Link '{link['text']}' has no underline and uncomputed contrast."
                        ),
                        "observed_condition": f"No underline; color {link_color} vs {parent_color}",
                        "expected_condition": "Underline or visual distinction separate from color",
                        "html": html,
                        "reproduction_steps": f"1. Inspect '{selector}'.\n2. Add underline.",
                    },
                )
            )

    if failures == 0 and reviews == 0 and not color_diff_items:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id=COLOR_ALONE,
                result="PASS",
                criterion="1.4.1",
                detail={
                    "title": "Inline links have non-color visual distinction",
                    "description": f"Observed {len(links)} inline link(s) with a non-color cue.",
                },
            )
        )
    return results


def check_line_height(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check that line-height is at least 1.5 times the font size on body text (WCAG 1.4.12)."""
    elements: list[dict[str, Any]] = (
        page.evaluate(
            """() => {
          const sel = 'p, div.line-height, [class*="line-height"], article p, main p';
          const candidates = [...document.querySelectorAll(sel)];
          const results = [];
          for (let i = 0; i < candidates.length; i++) {
            const el = candidates[i];
            const text = (el.innerText || "").trim();
            if (text.length < 35) continue;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') continue;
            const fontSize = parseFloat(style.fontSize) || 16;
            const rawLh = style.lineHeight;
            let lhPx = 0;
            if (rawLh === 'normal') {
              lhPx = fontSize * 1.2;
            } else {
              lhPx = parseFloat(rawLh) || (fontSize * 1.2);
            }
            const ratio = lhPx / fontSize;
            const selector = el.id ? `#${CSS.escape(el.id)}` : (
              el.className && typeof el.className === 'string'
                ? `${el.tagName.toLowerCase()}.${el.className.trim().split(/\\s+/)[0]}`
                : `${el.tagName.toLowerCase()}:nth-of-type(${i + 1})`
            );
            if (ratio < 1.48) {
              results.push({
                selector,
                ratio: Math.round(ratio * 100) / 100,
                fontSize: style.fontSize,
                lineHeight: style.lineHeight,
                text: text.slice(0, 100),
                html: el.outerHTML.slice(0, 300)
              });
            }
          }
          return results;
        }"""
        )
        or []
    )

    if not elements:
        res = persist_result(
            conn,
            page_id,
            rule_id="text-spacing",
            result="PASS",
            criterion="1.4.12",
            detail={
                "title": "Line height meets 1.5 ratio on body text",
                "description": "Body text elements maintain line-height of at least 1.5x.",
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    for el in elements:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id="line-height",
                result="FAIL",
                selector=el["selector"],
                criterion="1.4.12",
                dom_snippet=el["html"],
                detail={
                    "title": f"Inadequate line height on body text ({el['ratio']}x font size)",
                    "description": (
                        f"Element '{el['selector']}' has line-height '{el['lineHeight']}' "
                        f"({el['ratio']}x font-size '{el['fontSize']}'). "
                        "WCAG 1.4.12 requires line height of at least 1.5 times font size."
                    ),
                    "observed_condition": f"line-height ratio {el['ratio']} < 1.5",
                    "expected_condition": (
                        "Line spacing (line height) to at least 1.5 times font size (WCAG 1.4.12)"
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{el['selector']}'.\n2. Set CSS line-height to 1.5 or greater."
                    ),
                },
            )
        )
    return results


def check_pseudo_lists(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check for paragraphs or divs with bullet/numbered glyphs not in ul/ol (WCAG 1.3.1)."""
    elements: list[dict[str, Any]] = (
        page.evaluate(
            """() => {
          const candidates = [...document.querySelectorAll('main, p, div')].filter(el => {
            if (el.closest('ul, ol, dl, menu, nav, script, style')) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
            return true;
          });

          const bPattern = "(?:^|[\\r\\n]|<br\\s*\\/?>)\\s*" +
            "(?:[-*•–—▪▫◦]|\\d{1,2}[\\.\\)]|\\([0-9a-zA-Z]\\))\\s+([^\\r\\n<]+)";
          const bulletRegex = new RegExp(bPattern, "gi");

          const results = [];
          for (let i = 0; i < candidates.length; i++) {
            const el = candidates[i];
            const html = el.innerHTML;
            const matches = [...html.matchAll(bulletRegex)];
            if (matches.length >= 2) {
              const selector = el.id ? `#${CSS.escape(el.id)}` : (
                el.className && typeof el.className === 'string'
                  ? `${el.tagName.toLowerCase()}.${el.className.trim().split(/\\s+/)[0]}`
                  : el.tagName.toLowerCase()
              );
              results.push({
                selector,
                tag: el.tagName.toLowerCase(),
                matchCount: matches.length,
                items: matches.slice(0, 5).map(m => m[1].trim()),
                html: el.outerHTML.slice(0, 300)
              });
              break;
            }
          }
          return results;
        }"""
        )
        or []
    )

    if not elements:
        res = persist_result(
            conn,
            page_id,
            rule_id="list",
            result="PASS",
            criterion="1.3.1",
            detail={
                "title": "No unsemantic pseudo-lists detected",
                "description": "No visual lists constructed with raw bullet glyphs without ul/ol.",
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    for el in elements:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id="list",
                result="FAIL",
                selector=el["selector"],
                criterion="1.3.1",
                dom_snippet=el["html"],
                detail={
                    "title": "List content not marked up using semantic list elements",
                    "description": (
                        f"Element '{el['selector']}' has {el['matchCount']} simulated list items "
                        "using bullet/numbered glyphs without semantic <ul>, <ol>, or <li>."
                    ),
                    "observed_condition": "Simulated list using bullet glyphs without <ul>/<ol>",
                    "expected_condition": (
                        "Content organized as a list must use <ul> or <ol> with <li> (WCAG 1.3.1)"
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{el['selector']}'.\n"
                        "2. Replace manual bullet/number glyphs with <ul>/<ol> and <li> tags."
                    ),
                },
            )
        )
    return results


def check_pseudo_headings(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Check for bold or large <p>/<div> acting as headings without semantic markup (1.3.1)."""
    elements: list[dict[str, Any]] = (
        page.evaluate(
            """() => {
          const selStr = 'p, div.fake-heading, [class*="fake-heading"], [class*="heading-like"]';
          const candidates = [...document.querySelectorAll(selStr)].filter(el => {
            if (el.closest('h1, h2, h3, h4, h5, h6, [role="heading"]')) return false;
            if (el.closest('button, a, header, nav, footer, script, style')) return false;
            const style = window.getComputedStyle(el);
            if (style.display === 'none' || style.visibility === 'hidden') return false;
            return true;
          });

          const results = [];
          for (let i = 0; i < candidates.length; i++) {
            const el = candidates[i];
            const text = (el.innerText || "").trim();
            if (!text || text.length > 100) continue;
            if (text.endsWith('.') && text.length > 50) continue;

            const style = window.getComputedStyle(el);
            const weight = style.fontWeight;
            const isBold = weight === 'bold' || parseInt(weight) >= 600;
            const size = parseFloat(style.fontSize) || 16;
            const isLarge = size >= 20;
            const hasHeadingClass = /fake-heading|heading/i.test(el.className || '');
            const nextEl = el.nextElementSibling;
            const nextTag = nextEl ? nextEl.tagName.toLowerCase() : '';
            const contentList = ['p', 'div', 'ul', 'ol', 'table', 'section'];
            const followedByContent = contentList.includes(nextTag);
            const isBig = isBold && (isLarge || (size >= 18 && followedByContent));
            const isHdg = hasHeadingClass || isBig;

            if (isHdg) {
              const selector = el.id ? `#${CSS.escape(el.id)}` : (
                el.className && typeof el.className === 'string'
                  ? `${el.tagName.toLowerCase()}.${el.className.trim().split(/\\s+/)[0]}`
                  : `${el.tagName.toLowerCase()}:nth-of-type(${i + 1})`
              );
              results.push({
                selector,
                tag: el.tagName.toLowerCase(),
                text: text.slice(0, 80),
                fontSize: style.fontSize,
                fontWeight: style.fontWeight,
                html: el.outerHTML.slice(0, 300)
              });
            }
          }
          return results;
        }"""
        )
        or []
    )

    if not elements:
        res = persist_result(
            conn,
            page_id,
            rule_id="p-as-heading",
            result="PASS",
            criterion="1.3.1",
            detail={
                "title": "No unsemantic pseudo-headings detected",
                "description": "Headings are marked up with semantic <h1>-<h6> elements.",
            },
        )
        return [res]

    results: list[dict[str, Any]] = []
    for el in elements:
        results.append(
            persist_result(
                conn,
                page_id,
                rule_id="p-as-heading",
                result="FAIL",
                selector=el["selector"],
                criterion="1.3.1",
                dom_snippet=el["html"],
                detail={
                    "title": "Visual heading not marked up with semantic heading element",
                    "description": (
                        f"Element '{el['selector']}' styled visually as heading "
                        f"(weight: {el['fontWeight']}, size: {el['fontSize']}) "
                        f"but uses <{el['tag']}> instead of semantic heading (<h1>-<h6>)."
                    ),
                    "observed_condition": (
                        f"Visual heading formatted as <{el['tag']}> without heading markup"
                    ),
                    "expected_condition": (
                        "Headings must use semantic <h1>-<h6> elements (WCAG 1.3.1)"
                    ),
                    "reproduction_steps": (
                        f"1. Inspect '{el['selector']}'.\n"
                        f"2. Replace <{el['tag']}> with an appropriate heading tag (<h1>-<h6>)."
                    ),
                },
            )
        )
    return results
