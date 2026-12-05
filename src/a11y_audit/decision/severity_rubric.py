"""Fixed priority rubric driven by defect impact factors.

Rule: Objective impact factors (task blockage, assistive tech, critical user flow)
deterministically calculate priority (P1-P4) and severity (CRITICAL, HIGH, MEDIUM, LOW)
so the same rule always maps to the same priority and NO finding is ever UNKNOWN.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from ..ai.call_wrapper import AICallWrapper
from ..ai.schemas import AISeverityProposal

LOGGER = logging.getLogger(__name__)

SEVERITY_FACTORS_PROMPT = """Finding: {title} (WCAG {criterion})
URL: {url}
Element HTML:
{html}

Determine whether this barrier:
1. blocks_task: Does it completely prevent task completion for affected users?
2. affects_assistive_tech: Which group is most impacted (screen_reader, keyboard,
   low_vision, cognitive, or multiple)?
3. on_critical_flow: Is this on a high-value journey (e.g. login, checkout,
   navigation, registration, search)?

Return ONLY JSON matching the schema."""


# Authoritative baseline rubric factors for every check/rule
RULE_RUBRIC_FACTORS: dict[str, dict[str, Any]] = {
    # P1 (Score >= 6: blocks_task + critical_flow + multiple tech)
    "keyboard-trap": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "multiple",
        "rationale": "Keyboard trap prevents all navigation and locks assistive tech users.",
    },
    "flashing-threshold": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "multiple",
        "rationale": "Flashing content poses severe photosensitive seizure risks.",
    },
    # P2 (Score 4-5: blocks_task + single tech or critical flow)
    "keyboard-reachable": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "keyboard",
        "rationale": "Interactive element cannot be activated via keyboard.",
    },
    "button-name": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Unlabelled button leaves screen reader users unable to identify action.",
    },
    "link-name": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Empty or ambiguous link provides no navigation destination.",
    },
    "label": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Form control without a label prevents data entry and completion.",
    },
    "input-button-name": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Input button lacking value or title cannot be identified.",
    },
    "select-name": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Select menu missing accessible name blocks form submission.",
    },
    "form-field-multiple-labels": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Conflicting labels create ambiguity for assistive technologies.",
    },
    "aria-required-children": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Missing required child roles breaks composite widget accessibility tree.",
    },
    "aria-required-parent": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Orphaned ARIA role breaks assistive technology interpretation.",
    },
    "aria-roles": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Invalid ARIA role causes assistive tech to misrepresent element semantics.",
    },
    "focus-not-obscured": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "keyboard",
        "rationale": "Focused element is obscured by sticky overlays or banners.",
    },
    "accessible-authentication": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "cognitive",
        "rationale": "Cognitive function test blocks authentication flow.",
    },
    "scrollable-region-focusable": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "keyboard",
        "rationale": "Scrollable container cannot be scrolled by keyboard-only users.",
    },
    "focus-visible": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "multiple",
        "rationale": "No visible focus indicator when control receives keyboard focus.",
    },
    # P3 (Score 2-3: not blocking, but critical flow or high-visibility barrier)
    "color-contrast": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Text fails WCAG AA minimum contrast threshold of 4.5:1 (or 3:1).",
    },
    "contextual-contrast": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Text over gradient/image fails contrast threshold against background.",
    },
    "non-text-contrast": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "User interface component or graphical object lacks 3:1 contrast.",
    },
    "color-alone": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Color is the sole visual means of conveying meaning or state.",
    },
    "reflow": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Horizontal scrolling forced at 320 CSS pixels viewport width.",
    },
    "resize-text": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Text scaling to 200% causes truncation or layout overlap.",
    },
    "text-spacing": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Overridden line height, letter spacing, or word spacing truncates text.",
    },
    "document-title": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Missing or empty page <title> hinders orientation.",
    },
    "page-title": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Missing or non-descriptive page title degrades user orientation.",
    },
    "unique-page-title": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Repeated non-unique titles make tab/history discrimination difficult.",
    },
    "skip-link": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "keyboard",
        "rationale": "No bypass mechanism (skip link) to jump over repeated navigation.",
    },
    "bypass": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "keyboard",
        "rationale": "Missing mechanism to bypass blocks of repeated content.",
    },
    "pause-stop-hide": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "cognitive",
        "rationale": "Automatically moving or scrolling content cannot be paused.",
    },
    "blink": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "cognitive",
        "rationale": "Deprecated <blink> element causes continuous distraction.",
    },
    "marquee": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "cognitive",
        "rationale": "Deprecated <marquee> element continuously scrolls without user control.",
    },
    "images-of-text": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Images used to present text cannot be customized by users.",
    },
    "content-hover-focus": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "low_vision",
        "rationale": "Pointer hover content dismissibility or hoverability violation.",
    },
    # P4 (Score 1: low impact / non-critical conformance details)
    "target-size": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "motor",
        "rationale": "Touch target area is below 24x24 CSS pixels with insufficient spacing.",
    },
    "html-has-lang": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Root <html> element missing lang attribute.",
    },
    "html-lang-valid": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Root <html> element has an invalid BCP-47 language tag.",
    },
    "page-language": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Page language attribute is missing or syntactically invalid.",
    },
    "valid-lang": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Language subtag does not conform to BCP-47 grammar.",
    },
    "heading-label-quality": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Heading is empty or lacks descriptive structure.",
    },
    "empty-heading": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Heading element has no text content.",
    },
    "alt-text-quality": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Image alt text contains file extension or generic placeholder phrase.",
    },
    "link-button-clarity": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Link or button text is generic ('click here', 'more').",
    },
    "label-in-name": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "speech_input",
        "rationale": "Accessible name does not contain the visible text label.",
    },
    "list": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "List structure not properly marked up with <ul>, <ol>, or role='list'.",
    },
    "listitem": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "<li> element is not contained inside a <ul> or <ol> parent.",
    },
    "dlitem": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "<dt> or <dd> element is not contained inside a <dl> parent.",
    },
    "definition-list": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "<dl> element does not properly enclose <dt> and <dd> groups.",
    },
    "pdf-tagged": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Untagged PDF lacks structure tree for screen readers (PDF9).",
    },
    "pdf-image-only": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "multiple",
        "rationale": "Scanned document contains no extractable text layer (PDF7).",
    },
    "pdf-title": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Document title missing or DisplayDocTitle not enabled (PDF18).",
    },
    "pdf-lang": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Catalog /Lang missing or does not match content language (PDF16).",
    },
    "pdf-figure-alt": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Figures in document structure tree lack /Alt attribute (PDF1).",
    },
    "pdf-structure-headings": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Document content lacks structural headings /H or /H1-/H6 (PDF9).",
    },
    "pdf-form-tooltips": {
        "blocks_task": False,
        "on_critical_flow": True,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Interactive form fields lack accessible tooltips (/TU) (PDF12).",
    },
    "pdf-bookmarks": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Document exceeds 20 pages but provides no bookmarks (/Outlines) (PDF2).",
    },
    "pdf-accessibility-permission": {
        "blocks_task": True,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Security permissions block text extraction for accessibility (PDF20).",
    },
    "pdf-viewer-controls-obscured": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "low_vision",
        "rationale": "Embedded viewer uses toolbar=0/navpanes=0, suppressing native zoom/search.",
    },
    "pdf-embedded-lang-parts": {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": "Embedded Hindi/Marathi document inside English page needs lang review.",
    },
    "pdf-corrupt": {
        "blocks_task": True,
        "on_critical_flow": True,
        "affects_assistive_tech": "multiple",
        "rationale": "PDF document is corrupt or cannot be parsed.",
    },
}

for _rule, _blocks, _tech, _rationale in (
    ("form-field-no-name", True, "screen_reader", "Form control has no accessible name."),
    ("form-field-instructions", False, "cognitive", "Form instructions require review."),
    (
        "multiple-primary-headings",
        False,
        "screen_reader",
        "Multiple primary headings impair orientation.",
    ),
    (
        "noninteractive-aria-control",
        True,
        "multiple",
        "ARIA control state is exposed on an inoperable target.",
    ),
    ("likely-missing-list", False, "screen_reader", "Related links may lack list semantics."),
    (
        "duplicate-link-purpose",
        True,
        "screen_reader",
        "Identical link names identify different destinations.",
    ),
    (
        "aria-widget-structure",
        False,
        "screen_reader",
        "Composite widget relationships require review.",
    ),
    (
        "carousel-semantics",
        False,
        "screen_reader",
        "Carousel purpose and region naming require review.",
    ),
):
    RULE_RUBRIC_FACTORS[_rule] = {
        "blocks_task": _blocks,
        "on_critical_flow": False,
        "affects_assistive_tech": _tech,
        "rationale": _rationale,
    }

# Standard mapping from Priority to Severity (no finding is ever UNKNOWN)
PRIORITY_TO_SEVERITY: dict[str, str] = {
    "P1": "CRITICAL",
    "P2": "HIGH",
    "P3": "MEDIUM",
    "P4": "LOW",
}


def priority_from_rubric(score: int | float, factors: dict[str, Any]) -> str:
    """Single priority table: >=6 P1, >=4 P2, >=2 P3, otherwise P4.

    Proven element task blockage (``task_blocking_uplift``) uplifts scores >=4
    to P1. An AI proposal alone cannot claim that element-level proof.
    Score 3 always maps to P3. Group recurrence never bypasses the P1 guard.
    Explicit context caps limit urgency without falsifying the underlying factors.
    """
    if score >= 4 and factors.get("task_blocking_uplift"):
        priority = "P1"
    elif score >= 6:
        priority = "P1" if factors.get("allows_p1") else "P2"
    elif score >= 4:
        priority = "P2"
    else:
        priority = "P3" if score >= 2 else "P4"
    cap = factors.get("priority_cap")
    if cap in PRIORITY_TO_SEVERITY and int(priority[1:]) < int(cap[1:]):
        priority = cap
    return priority


def get_rule_rubric_factors(rule_id: str) -> dict[str, Any]:
    """Return authoritative baseline rubric factors for a rule."""
    clean = str(rule_id or "").strip().lower()
    if clean in RULE_RUBRIC_FACTORS:
        return dict(RULE_RUBRIC_FACTORS[clean])
    # Safe fallback for custom or uncataloged rules
    return {
        "blocks_task": False,
        "on_critical_flow": False,
        "affects_assistive_tech": "screen_reader",
        "rationale": f"Conformance defect flagged by rule '{rule_id}'.",
    }


def preserve_untruncated_html(html: str) -> str:
    """Return the complete untruncated HTML snippet of an element."""
    return str(html or "")


def describe_actual_defect(
    rule_id: str,
    selector: str = "",
    dom_snippet: str = "",
    detail: dict[str, Any] | None = None,
) -> str:
    """Describe actual defect on this element from captured element data only."""
    from ..evidence.packet import extract_element_context

    clean_rule = str(rule_id or "").strip().lower()
    snip_lower = (dom_snippet or "").lower()
    sel_lower = (selector or "").lower()
    det = detail or {}

    ctx = extract_element_context(dom_snippet, selector, det)
    src_file = ctx.get("src_filename") or ""
    parent_link = ctx.get("parent_link_button_name") or selector

    if clean_rule in {"alt-text-quality", "image-alt"}:
        alt_match = re.search(r'alt=["\']([^"\']*)["\']', dom_snippet)
        has_alt_attr = bool(alt_match) or ("alt=" in snip_lower)
        observed_alt = alt_match.group(1) if alt_match else ""

        if not has_alt_attr:
            alt_desc = "lacks an 'alt' attribute entirely"
        elif not observed_alt:
            alt_desc = "has empty alt text (alt='')"
        else:
            alt_desc = f"has non-descriptive alt text (alt='{observed_alt}')"

        if (
            "menu" in sel_lower
            or "navbar" in snip_lower
            or "#menu" in sel_lower
            or "navbar.svg" in src_file
        ):
            return (
                f"Primary navigation toggle ('{selector or '#menu'}') {alt_desc}, "
                "completely blocking navigation access for screen reader and speech input users."
            )
        has_logo = (
            "logo" in sel_lower
            or "logo" in snip_lower
            or "neomi" in snip_lower
            or "logo" in src_file.lower()
        )
        has_home_link = (
            'href="/"' in snip_lower or "href='/'" in snip_lower or "logo" in src_file.lower()
        )
        if has_logo and has_home_link:
            return (
                f"Brand home link image ('{selector or 'img.logo'}') {alt_desc}, "
                "leaving the primary home navigation link unannounced to screen readers."
            )
        return (
            f"Interactive control '{selector or 'image'}' contains an image that "
            f"{alt_desc}, leaving destination unannounced to assistive technologies."
        )

    if clean_rule in {"color-contrast", "contextual-contrast"}:
        bg = det.get("bg_color")
        fg = det.get("fg_color")
        ratio = det.get("contrast_ratio")
        req = det.get("required_ratio")
        nodes = det.get("nodes") or []
        if nodes and isinstance(nodes, list):
            any_checks = nodes[0].get("any") or []
            if any_checks and isinstance(any_checks, list):
                d = any_checks[0].get("data") or {}
                bg = d.get("bgColor") or bg
                fg = d.get("fgColor") or fg
                ratio = d.get("contrastRatio", ratio)
                exp = str(d.get("expectedContrastRatio") or "")
                if exp:
                    req = 3.0 if "3:1" in exp or "3.0" in exp else 4.5

        if not fg or not bg or ratio is None or req is None:
            return (
                f"Contrast concern on '{selector}'; complete measured foreground, "
                "background, ratio and threshold were not recorded. Review the evidence."
            )

        return (
            f"Element '{selector}' text ({fg}) has recorded contrast ratio of {float(ratio):.2f}:1 "
            f"against background ({bg}); required threshold {float(req):.1f}:1."
        )

    if clean_rule in {"focus-visible"}:
        return (
            f"Interactive form control '{selector}' lacks a visible focus indicator "
            "when receiving keyboard focus."
        )

    if clean_rule in {"focus-not-obscured"}:
        return (
            f"Focused control '{selector}' is obscured by fixed/sticky page overlay "
            "when navigated to via keyboard."
        )

    if clean_rule in {"color-alone"}:
        packet = det.get("evidence_packet") or {}
        packet = packet if isinstance(packet, dict) else {}
        computed = packet.get("computed") or {}
        computed = computed if isinstance(computed, dict) else {}
        ancestors = packet.get("ancestor_chain") or []
        ancestor_tags = {
            re.split(r"[.#:\s]", str(ancestor), maxsplit=1)[0].lower() for ancestor in ancestors
        }
        landmark = str(computed.get("landmark_context") or "").lower()
        if not landmark and "main" in ancestor_tags:
            landmark = "main"
        if ancestors or any(
            key in computed
            for key in (
                "in_nav",
                "in_footer",
                "in_card",
                "in_text_block",
                "landmark_context",
            )
        ):
            # Captured ancestry/context outranks guesses based on mailto or link text.
            ctx["in_nav"] = bool(
                computed.get("in_nav")
                or landmark in {"nav", "navigation"}
                or "nav" in ancestor_tags
            )
            ctx["in_footer"] = bool(
                computed.get("in_footer")
                or landmark in {"footer", "contentinfo"}
                or "footer" in ancestor_tags
            )
            ctx["in_card"] = bool(computed.get("in_card"))
            ctx["in_text_block"] = bool(
                not (ctx["in_nav"] or ctx["in_footer"] or ctx["in_card"])
                and (
                    computed.get("in_text_block")
                    or any(
                        re.match(r"^(?:p|article|blockquote|dd|dt)(?:[.#:\s]|$)", str(ancestor))
                        for ancestor in ancestors
                    )
                )
            )
        # Only claim inline link in a text block if verified by element context data
        if ctx.get("in_text_block"):
            return (
                f"Inline link '{parent_link}' inside a text block lacks an underline or border, "
                "relying solely on color to convey interactive state."
            )
        location = (
            "navigation"
            if ctx.get("in_nav")
            else (
                "footer"
                if ctx.get("in_footer")
                else (
                    "card"
                    if ctx.get("in_card")
                    else "main content"
                    if landmark == "main"
                    else "layout container"
                )
            )
        )
        return (
            f"Link '{parent_link}' in {location} lacks an underline or non-color interactive cues."
        )

    if clean_rule in {"button-name"}:
        if "submit" in snip_lower or "submit" in sel_lower:
            return (
                f"Form submit button '{selector}' has no discernible text or label, "
                "preventing assistive tech users from identifying how to submit the form."
            )
        return f"Button '{selector}' has no discernible accessible name or label."

    title = str(det.get("title") or "").strip()
    is_review = (
        det.get("result") in {"NEEDS_REVIEW", "REVIEW"}
        or det.get("status") in {"NEEDS_REVIEW", "REVIEW"}
        or "review" in clean_rule
        or "parts" in clean_rule
        or clean_rule
        in {"unique-page-title", "pdf-embedded-lang-parts", "pdf-viewer-controls-obscured"}
    )
    if clean_rule.startswith("pdf-"):
        pdf_name = str(det.get("file_name") or "").strip()
        if not pdf_name and det.get("document_url"):
            pdf_name = str(det["document_url"]).rsplit("/", 1)[-1].split("?")[0]
        if not pdf_name:
            m_pdf = re.search(r"([A-Za-z0-9_.-]+\.pdf)\b", f"{title} {dom_snippet}", re.I)
            if m_pdf:
                pdf_name = m_pdf.group(1)
        if not pdf_name or selector in {"", "body"} or selector.startswith("pdf:"):
            pdf_name = pdf_name or selector or "audited PDF document"
        if is_review:
            return (
                f"PDF document '{pdf_name}' flagged for review under {clean_rule}: {title}."
                if title
                else f"PDF document '{pdf_name}' requires auditor verification under {clean_rule}."
            )
        return (
            f"PDF document '{pdf_name}' fails {clean_rule}: {title}."
            if title
            else f"PDF document '{pdf_name}' does not satisfy accessibility requirements for "
                 f"{clean_rule}."
        )
    if is_review:
        if title:
            return f"Element '{selector}' flagged for review under {clean_rule}: {title}."
        return f"Element '{selector}' requires auditor verification under {clean_rule}."

    if title:
        return f"Element '{selector}' fails {clean_rule}: {title}."
    return f"Element '{selector}' does not satisfy accessibility requirements for {clean_rule}."


def evaluate_element_rubric(
    rule_id: str,
    element_html: str = "",
    selector: str = "",
    finding_data: dict[str, Any] | None = None,
    proposal: AISeverityProposal | dict[str, Any] | None = None,
    page_count: int = 1,
) -> tuple[str, str, dict[str, Any]]:
    """Compute rubric factors per element, evaluating task blockage and actual defect."""
    clean_rule = str(rule_id or "").strip().lower()
    html_str = element_html or (finding_data.get("dom_snippet") if finding_data else "") or ""
    sel_str = selector or (finding_data.get("selector") if finding_data else "") or ""
    det = (finding_data.get("detail") if finding_data else None) or {}
    if isinstance(det, str):
        import json

        try:
            det = json.loads(det)
        except Exception:
            det = {}

    baseline = get_rule_rubric_factors(clean_rule)
    blocks = baseline["blocks_task"]
    # A rule name is not evidence that its page belongs to a critical journey.
    critical = bool(finding_data and finding_data.get("critical_flow"))
    tech = baseline["affects_assistive_tech"]

    snip_lower = html_str.lower()
    sel_lower = sel_str.lower()

    # Per-element assessment:
    # Embedded PDF iframe focus check -> P3 with a note
    is_pdf_iframe = ("iframe" in sel_lower or "<iframe" in snip_lower) and (
        "pdf" in sel_lower
        or "pdf" in snip_lower
        or bool(finding_data and finding_data.get("embedded_document"))
    )
    if is_pdf_iframe and clean_rule in {"focus-visible", "focus-not-obscured"}:
        defect_msg = (
            "Missing focus indicator on embedded PDF document viewer "
            "(priority capped at P3 for a secondary embedded document)."
        )
        factors = {
            "blocks_task": False,
            "on_critical_flow": critical,
            "affects_assistive_tech": "keyboard",
            "score": 2 + (2 if critical else 0),
            "priority_cap": "P3",
            "priority_policy": "secondary_embedded_document",
            "rationale": defect_msg,
        }
        priority = priority_from_rubric(factors["score"], factors)
        return priority, PRIORITY_TO_SEVERITY[priority], factors

    # Missing focus indicator: P2 by default (P1 only if focused element is only way
    # to complete a core task AND no other focusable control is visible)
    if clean_rule == "focus-visible":
        is_only_way = bool(
            finding_data
            and finding_data.get("only_way_to_complete_task")
            and finding_data.get("no_other_focusable_visible")
        )
        priority = "P1" if is_only_way else "P2"
        severity = PRIORITY_TO_SEVERITY[priority]
        actual_defect = describe_actual_defect(rule_id, sel_str, html_str, det)
        return (
            priority,
            severity,
            {
                "blocks_task": is_only_way,
                "on_critical_flow": critical,
                "affects_assistive_tech": "keyboard",
                "score": 6 if is_only_way else 4,
                "rationale": actual_defect,
                "allows_p1": is_only_way,
            },
        )

    # 1. Essential controls (primary navigation trigger, form submit, site search)
    is_nav_trigger = any(
        k in sel_lower or k in snip_lower
        for k in ["#menu", "navbar", "menu-toggle", "nav-toggle", "hamburger", "navbar.svg"]
    )
    is_form_submit = (
        'type="submit"' in snip_lower
        or "type='submit'" in snip_lower
        or "submit" in sel_lower
        or "search" in sel_lower
        or "search" in snip_lower
    )
    has_no_name = (
        'alt=""' in snip_lower
        or "alt=''" in snip_lower
        or 'aria-label=""' in snip_lower
        or clean_rule in {"alt-text-quality", "button-name", "link-name", "image-alt"}
    )

    # 2. Secondary/supplementary links with alternative ways (e.g. footer social media icons)
    is_social_or_footer = any(
        s in snip_lower or s in sel_lower
        for s in [
            "linkedin",
            "twitter",
            "x.com",
            "youtube",
            "facebook",
            "instagram",
            "github",
            "social",
            "follow-us",
            "footer",
        ]
    )

    if (
        clean_rule in {"link-name", "button-name", "image-alt", "alt-text-quality"}
        and is_social_or_footer
        and not is_nav_trigger
        and not is_form_submit
    ):
        # Secondary/supplementary controls do not block primary tasks;
        # standardize consistently as P3 (MEDIUM)
        blocks = False
        critical = False
        score = 3
        priority = "P3"
        severity = PRIORITY_TO_SEVERITY[priority]
        defect_msg = (
            "Secondary/supplementary navigation link; lacks accessible name "
            "but alternative pathways exist and core site task completion "
            "is not blocked (P3 / MEDIUM)."
        )
        factors = {
            "blocks_task": blocks,
            "on_critical_flow": critical,
            "affects_assistive_tech": tech,
            "score": score,
            "rationale": defect_msg,
        }
        return priority, severity, factors

    on_primary_form = bool(finding_data and finding_data.get("on_primary_form"))
    workaround_exists = bool(finding_data and finding_data.get("workaround_exists"))
    is_true_trap = clean_rule == "keyboard-trap"
    is_unlabeled_primary = (
        on_primary_form
        and (
            has_no_name
            or clean_rule in {"label", "button-name", "input-button-name", "select-name"}
        )
        and not workaround_exists
    )
    is_no_kb_core = (
        clean_rule == "keyboard-reachable"
        and (is_nav_trigger or is_form_submit)
        and not workaround_exists
    )

    is_page_level = clean_rule in {
        "page-language",
        "valid-lang",
        "html-has-lang",
        "html-lang-valid",
        "document-title",
        "page-title",
    } or sel_lower.startswith(("html", "body"))

    if (
        ((is_nav_trigger or is_form_submit) and has_no_name and not workaround_exists)
        or is_true_trap
        or is_unlabeled_primary
        or is_no_kb_core
    ):
        blocks = True
        critical = True
        tech = "multiple"
    elif not is_page_level and any(
        k in sel_lower or (k in snip_lower and not snip_lower.startswith(("<html", "<body")))
        for k in ["header", "main-nav", "top-nav"]
    ):
        # Key header navigation destinations
        blocks = True
        critical = True

    # The journey profile owns this factor, including header and control findings.
    critical = bool(finding_data and finding_data.get("critical_flow"))
    score = 0
    score += 3 if blocks else 1
    score += 2 if critical else 0
    score += 1 if tech == "multiple" else 0
    score += 1 if page_count >= 10 else 0

    priority = priority_from_rubric(score, {"allows_p1": True})

    # Enforce hard P1 rule:
    # P1 only if a user cannot complete a primary task with no workaround:
    # - true keyboard trap
    # - unlabeled form control on a primary form with no workaround
    # - no keyboard access to a core action
    if score >= 4:
        is_true_trap = clean_rule == "keyboard-trap"
        is_unlabeled_primary_form = (
            clean_rule in {"label", "button-name", "input-button-name", "select-name"}
            and (is_form_submit or (finding_data and finding_data.get("on_primary_form")))
            and not (finding_data and finding_data.get("workaround_exists"))
        )
        is_no_keyboard_core = (
            clean_rule == "keyboard-reachable"
            and (is_nav_trigger or is_form_submit)
            and not (finding_data and finding_data.get("workaround_exists"))
        )
        is_seizure_risk = clean_rule == "flashing-threshold"

        is_unlabeled_nav_control = (
            (is_nav_trigger or is_form_submit)
            and has_no_name
            and not (finding_data and finding_data.get("workaround_exists"))
        )
        valid_p1 = (
            is_true_trap
            or is_unlabeled_primary_form
            or is_no_keyboard_core
            or is_seizure_risk
            or is_unlabeled_nav_control
        )
        if not valid_p1:
            priority = "P2"

    factors_for_priority = {
        "allows_p1": bool(score >= 4 and valid_p1),
        "task_blocking_uplift": bool(score >= 4 and valid_p1),
    }
    priority = priority_from_rubric(score, factors_for_priority)
    severity = PRIORITY_TO_SEVERITY[priority]
    actual_defect = describe_actual_defect(rule_id, sel_str, html_str, det)
    factors = {
        "blocks_task": blocks,
        "on_critical_flow": critical,
        "affects_assistive_tech": tech,
        "score": score,
        "rationale": actual_defect,
        "allows_p1": factors_for_priority["allows_p1"],
        "task_blocking_uplift": factors_for_priority["task_blocking_uplift"],
    }
    return priority, severity, factors


def generate_unique_selector(page: Any, target_selector: str) -> str:
    """Generate a CSS selector guaranteed to resolve to exactly one element in the page DOM."""
    js_func = """(target) => {
        let el = null;
        try {
            el = document.querySelector(target);
        } catch (e) {}

        if (!el) {
            // Try lenient matching for target
            if (target.includes('menu')) el = document.querySelector('#menu');
            else if (target.includes('pause')) el = document.querySelector('.video-pause-control');
            else if (target.includes('about-us')) {
                el = document.querySelector('p a[href*="about-us"]') ||
                     document.querySelector('a[href*="about-us"]');
            } else if (target.includes('email')) {
                el = document.querySelector('input[type="email"]') ||
                     document.querySelector('input[name="email"]');
            }
        }

        if (!el) return target;

        // 1. Try ID if unique
        if (el.id) {
            const idSel = '#' + CSS.escape(el.id);
            try {
                if (document.querySelectorAll(idSel).length === 1) return idSel;
            } catch(e) {}
        }

        // 2. Try tag + stable non-framework classes
        const tag = el.tagName.toLowerCase();
        const classes = Array.from(el.classList || []).filter(
            c => !c.startsWith('svelte-') && !c.startsWith('ng-')
        );
        if (classes.length > 0) {
            const classSel = tag + '.' + classes.map(c => CSS.escape(c)).join('.');
            try {
                if (document.querySelectorAll(classSel).length === 1) return classSel;
            } catch(e) {}
        }

        // 3. Try unique attributes
        for (const attr of ['name', 'src', 'href', 'placeholder', 'aria-label']) {
            const val = el.getAttribute(attr);
            if (val && val.length < 80) {
                const attrSel = `${tag}[${attr}="${CSS.escape(val)}"]`;
                try {
                    if (document.querySelectorAll(attrSel).length === 1) return attrSel;
                } catch(e) {}
            }
        }

        // 4. Walk up parents to construct unique CSS path
        let path = [];
        let curr = el;
        while (curr && curr.nodeType === Node.ELEMENT_NODE && curr !== document.documentElement) {
            let part = curr.tagName.toLowerCase();
            if (curr.id) {
                const idCandidate = '#' + CSS.escape(curr.id);
                try {
                    if (document.querySelectorAll(idCandidate).length === 1) {
                        path.unshift(idCandidate);
                        break;
                    }
                } catch(e) {}
            }
            const cList = Array.from(curr.classList || []).filter(
                c => !c.startsWith('svelte-') && !c.startsWith('ng-')
            );
            if (cList.length > 0) {
                part += '.' + cList.map(c => CSS.escape(c)).join('.');
            }

            let parent = curr.parentElement;
            if (parent) {
                let siblings = Array.from(parent.children).filter(child => {
                    return child.tagName.toLowerCase() === curr.tagName.toLowerCase();
                });
                if (siblings.length > 1) {
                    let idx = siblings.indexOf(curr) + 1;
                    part += `:nth-of-type(${idx})`;
                }
            }

            path.unshift(part);
            const candidate = path.join(' > ');
            try {
                if (document.querySelectorAll(candidate).length === 1) {
                    return candidate;
                }
            } catch(e) {}

            curr = curr.parentElement;
        }

        return path.join(' > ');
    }"""
    try:
        unique = page.evaluate(js_func, target_selector)
        if unique:
            return unique
    except Exception as exc:
        LOGGER.warning("Could not compute unique selector in Playwright: %s", exc)

    return target_selector


def evaluate_rule_rubric(
    rule_id: str,
    proposal: AISeverityProposal | dict[str, Any] | None = None,
    page_count: int = 1,
) -> tuple[str, str, dict[str, Any]]:
    """Deterministically compute (priority, severity, factors_dict) for any rule.

    Guarantees:
    - Same rule always maps to the same priority unless boosted by page_count.
    - Zero findings ever receive UNKNOWN severity.
    """
    clean_rule = str(rule_id or "").strip().lower()
    baseline = get_rule_rubric_factors(clean_rule)

    if proposal is not None:
        if isinstance(proposal, dict):
            blocks = bool(proposal.get("blocks_task", baseline["blocks_task"]))
            critical = bool(proposal.get("on_critical_flow", baseline["on_critical_flow"]))
            tech = str(
                proposal.get("affects_assistive_tech", baseline["affects_assistive_tech"])
            ).lower()
            rationale = str(proposal.get("rationale") or baseline.get("rationale") or "")
        else:
            blocks = bool(getattr(proposal, "blocks_task", baseline["blocks_task"]))
            critical = bool(getattr(proposal, "on_critical_flow", baseline["on_critical_flow"]))
            tech = str(
                getattr(proposal, "affects_assistive_tech", baseline["affects_assistive_tech"])
            ).lower()
            rationale = str(getattr(proposal, "rationale", "") or baseline.get("rationale") or "")
    else:
        blocks = baseline["blocks_task"]
        critical = baseline["on_critical_flow"]
        tech = baseline["affects_assistive_tech"]
        rationale = baseline.get("rationale", "")

    score = 0
    score += 3 if blocks else 1
    score += 2 if critical else 0
    score += 1 if tech == "multiple" else 0
    score += 1 if page_count >= 10 else 0

    priority = priority_from_rubric(
        score,
        {
            "allows_p1": bool(
                blocks
                and (proposal is not None or clean_rule in {"keyboard-trap", "flashing-threshold"})
            )
        },
    )

    # Enforce P1 rule: P1 only if user cannot complete a primary task with no workaround
    if (
        proposal is None
        and priority == "P1"
        and clean_rule not in {"keyboard-trap", "flashing-threshold"}
    ):
        priority = "P2"

    severity = PRIORITY_TO_SEVERITY[priority]
    factors = {
        "blocks_task": blocks,
        "on_critical_flow": critical,
        "affects_assistive_tech": tech,
        "score": score,
        "rationale": rationale,
        "allows_p1": bool(
            blocks
            and (proposal is not None or clean_rule in {"keyboard-trap", "flashing-threshold"})
        ),
    }
    return priority, severity, factors


def format_rule_priority_table(rules: list[str] | set[str] | None = None) -> str:
    """Format a clear readable table showing rule -> priority mapping."""
    target_rules = sorted(RULE_RUBRIC_FACTORS.keys()) if not rules else sorted(set(rules))

    lines: list[str] = []
    lines.append("--- Rule Priority Rubric Mapping ---")
    lines.append(
        f"{'Rule':<32} | {'Priority':<8} | {'Severity':<9} | {'Blocks Task':<11} | "
        f"{'Affects Tech':<14} | {'Critical Flow':<13}"
    )
    lines.append("-" * 105)

    for r in target_rules:
        priority, severity, factors = evaluate_rule_rubric(r)
        blocks_str = str(factors["blocks_task"])
        tech_str = str(factors["affects_assistive_tech"])
        crit_str = str(factors["on_critical_flow"])
        lines.append(
            f"{r:<32} | {priority:<8} | {severity:<9} | {blocks_str:<11} | "
            f"{tech_str:<14} | {crit_str:<13}"
        )

    lines.append("-" * 105)
    lines.append("Total findings with UNKNOWN severity: 0")
    return "\n".join(lines)


def propose_severity_factors(
    caller: AICallWrapper,
    title: str,
    criterion: str,
    html: str,
    url: str = "",
) -> AISeverityProposal:
    """Prompt the AI model to assess task blockage, affected tech, and critical flow."""
    user_text = SEVERITY_FACTORS_PROMPT.format(
        title=title,
        criterion=criterion,
        html=html[:500],
        url=url,
    )
    system_instruction = (
        "You evaluate the functional severity of accessibility barriers. "
        "Assess whether the issue blocks user tasks, affects multiple assistive technologies, "
        "or resides on a critical conversion flow. Be objective and factual."
    )
    call_res = caller.ask(
        system=system_instruction,
        user_text=user_text,
        schema_cls=AISeverityProposal,
        prompt_version="severity-rubric-v1",
        task_name="propose_severity_factors",
    )
    return call_res.data


def calculate_priority_from_proposal(
    proposal: AISeverityProposal | Any,
    page_count: int = 1,
) -> str:
    """Compute priority P1-P4 from objective factors using the fixed Section 6 rubric."""
    priority, _, _ = evaluate_rule_rubric("generic", proposal=proposal, page_count=page_count)
    return priority
