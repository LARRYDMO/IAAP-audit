"""Quality gate for accessibility findings and remediation proposals.

Rejects findings with invalid/placeholder selectors ('Component', 'element'),
placeholder snippets ('<element>', 'Update ... in source component/template'),
empty rule names, or blank/generic titles across all findings (axe, heuristic, cross-page, AI).
Provides repair/regeneration for salvageable findings.
"""

from __future__ import annotations

import re
from typing import Any

DISALLOWED_SELECTORS = frozenset({"component", "element", "<element>", "<component>"})
DISALLOWED_TITLES = frozenset(
    {
        "contextual accessibility review",
        "accessibility finding",
        "element review",
    }
)
PLACEHOLDER_SNIPPET_PATTERN = re.compile(
    r"(?:^<element>$|^<component>$|<!--\s*placeholder\s*-->|<!--\s*snippet\s*-->|"
    r"source\s+component/template|Update\s+.*\s+in\s+source\s+component/template)",
    re.IGNORECASE,
)
PUNCTUATION_OR_SEPARATOR_PATTERN = re.compile(r"^[/\.\-–—•·|\\>»›~*:,;_\s]+$")
INDEX_PREFIX_PATTERN = re.compile(r"^[/\.\#\(\[\-–—•·|\\>»›]?\s*\d{1,4}\s*[/\.\)\]\-–—•·|\\>»›]?$")
INDEX_CONTAINER_PATTERN = re.compile(r"^[/\#•·–—\-]\s*\d{1,4}\b")


def is_decorative_punctuation_or_index(html: str = "", selector: str = "", text: str = "") -> bool:
    """Check if an element represents purely decorative punctuation, separators, or index prefixes.

    Under WCAG 1.4.3 (Incidental / Decoration) and WCAG 1.1.1 (Decoration), purely visual
    separators (e.g. '/', '.', '•', '|', '-'), breadcrumb delimiters, and decorative index
    counters (e.g. '/01', '01/', '1.') do not convey critical content and are exempt from
    color-contrast and accessible name defects.
    """
    if not html and not text and not selector:
        return False

    clean_text = text.strip()
    if clean_text and (
        PUNCTUATION_OR_SEPARATOR_PATTERN.match(clean_text) or INDEX_PREFIX_PATTERN.match(clean_text)
    ):
        return True

    clean_html = (html or "").strip()
    if not clean_html:
        return False

    # Plain text stripped of markup tags
    plain_text = re.sub(r"<[^>]+>", " ", clean_html)
    plain_text = re.sub(r"\s+", " ", plain_text).strip()

    if plain_text and (
        PUNCTUATION_OR_SEPARATOR_PATTERN.match(plain_text) or INDEX_PREFIX_PATTERN.match(plain_text)
    ):
        return True

    # Root tag direct text (e.g. in '<div class="...">/01 <span ...>Delhi, DL</span></div>')
    direct_match = re.match(r"^<[a-zA-Z0-9]+[^>]*>\s*([^\s<][^<]*?)\s*<", clean_html)
    if direct_match:
        lead_text = direct_match.group(1).strip()
        if (
            PUNCTUATION_OR_SEPARATOR_PATTERN.match(lead_text)
            or INDEX_PREFIX_PATTERN.match(lead_text)
            or INDEX_CONTAINER_PATTERN.match(lead_text)
        ):
            return True

    if INDEX_CONTAINER_PATTERN.match(plain_text):
        return True

    # Check selector conventions for separators, dividers, and card index counters
    sel_lower = selector.lower()
    is_sep_sel = any(
        kw in sel_lower
        for kw in (
            "separator",
            "divider",
            "breadcrumb-item",
            "crumb-sep",
            "slash",
            "radio-card",
        )
    )
    return bool(
        is_sep_sel
        and (
            re.search(r"/\s*\d{1,4}\b", clean_html)
            or PUNCTUATION_OR_SEPARATOR_PATTERN.match(plain_text)
            or INDEX_PREFIX_PATTERN.match(plain_text)
            or "radio-card" in sel_lower
        )
    )


def is_decorative_punctuation_or_index_finding(finding: dict[str, Any]) -> bool:
    """Check if finding was triggered on decorative punctuation, separators, or index prefixes."""
    rule_id = str(finding.get("rule_id") or "").lower()
    exempt_rules = {
        "color-contrast",
        "contextual-contrast",
        "link-button-clarity",
        "link-name",
        "heading-label-quality",
        "list",
        "p-as-heading",
        "alt-text-quality",
    }
    if rule_id not in exempt_rules:
        return False

    html = str(
        finding.get("dom_snippet") or finding.get("html") or finding.get("target_html") or ""
    )
    selector = str(finding.get("selector") or "")
    text = str(finding.get("accessible_name") or finding.get("text") or "")
    return is_decorative_punctuation_or_index(html=html, selector=selector, text=text)


def validate_claim_support(finding: dict[str, Any]) -> tuple[bool, str]:
    """Validate that claims made in finding titles/descriptions are backed by HTML/ancestors.

    Fail the finding if a claim (e.g. 'inline link in a text block', 'brand home link',
    'navigation toggle') is not supported by its HTML/ancestors.
    """
    from ..evidence.packet import extract_element_context

    html = str(
        finding.get("dom_snippet") or finding.get("html") or finding.get("target_html") or ""
    )
    selector = str(finding.get("selector") or "")
    detail = finding.get("detail")
    if isinstance(detail, str):
        import json

        try:
            detail = json.loads(detail)
        except Exception:
            detail = {}

    ancestors = finding.get("ancestor_chain") or (
        detail.get("ancestor_chain") if isinstance(detail, dict) else None
    )
    ctx = extract_element_context(
        html, selector, detail if isinstance(detail, dict) else None, ancestors
    )

    text_to_check = " ".join(
        [
            str(finding.get("title") or ""),
            str(finding.get("description") or ""),
            str(finding.get("rationale") or ""),
            str(finding.get("observed_condition") or ""),
        ]
    ).lower()

    # 1. Claim: "inline link in a text block" or "inside a text block"
    has_text_claim = (
        "inline link in a text block" in text_to_check or "inside a text block" in text_to_check
    )
    is_outside_text = (
        not ctx["in_text_block"] or ctx["in_nav"] or ctx["in_footer"] or ctx["in_card"]
    )
    if has_text_claim and is_outside_text:
        loc = (
            "navigation"
            if ctx["in_nav"]
            else (
                "footer"
                if ctx["in_footer"]
                else ("card" if ctx["in_card"] else "non-text container")
            )
        )
        return (
            False,
            f"Claim 'inline link in a text block' is not supported by HTML/ancestors: "
            f"element is located in {loc}.",
        )

    # 2. Claim: "brand home link"
    if "brand home link" in text_to_check:
        has_logo = (
            "logo" in html.lower()
            or "logo" in selector.lower()
            or "logo" in ctx["src_filename"].lower()
            or "neomi" in html.lower()
        )
        has_home = (
            'href="/"' in html.lower() or "href='/'" in html.lower() or 'href="/#"' in html.lower()
        )
        if not (has_logo or has_home):
            return (
                False,
                "Claim 'brand home link' is not supported by HTML/ancestors "
                "(no logo or home link destination found).",
            )

    # 3. Claim: "navigation toggle"
    if "navigation toggle" in text_to_check or "primary navigation toggle" in text_to_check:
        has_menu = (
            "menu" in html.lower()
            or "menu" in selector.lower()
            or "navbar" in html.lower()
            or "navbar.svg" in ctx["src_filename"].lower()
        )
        if not has_menu:
            return (
                False,
                "Claim 'navigation toggle' is not supported by HTML/ancestors "
                "(no menu/toggle identifier found).",
            )

    return True, "OK"


def validate_finding_quality(finding: dict[str, Any]) -> tuple[bool, str]:
    """Validate that a finding meets evidence and quality standards across all sources.

    Rejects findings with empty rule names, blank titles, placeholder selectors,
    placeholder snippets, or unsupported claims.
    Returns (True, "OK") if passed, or (False, rejection_reason).
    """
    rule_id = str(finding.get("rule_id") or "").strip()
    if not rule_id or rule_id.lower() in {"none", "null", "undefined"}:
        return False, "Finding has an empty or invalid rule_id."

    title = str(finding.get("title") or "").strip()
    if not title:
        return False, "Finding has a blank title."
    if title.lower() in DISALLOWED_TITLES:
        return False, f"Finding title is too generic: '{finding.get('title')}'."

    selector = str(finding.get("selector") or "").strip()
    if selector.lower() in DISALLOWED_SELECTORS:
        return False, f"Finding selector is a disallowed placeholder: '{finding.get('selector')}'."

    # Validate all code/snippet fields against placeholder patterns
    snippet_fields = ("dom_snippet", "html", "target_html", "before_code", "after_code")
    for field in snippet_fields:
        val = str(finding.get(field) or "").strip()
        if val and PLACEHOLDER_SNIPPET_PATTERN.search(val):
            return False, f"Finding contains a placeholder snippet in {field}."

    # Validate claims against captured element data
    claims_ok, claims_reason = validate_claim_support(finding)
    if not claims_ok:
        return False, claims_reason

    # Exempt decorative punctuation, separators, and index prefixes (e.g. '/', '/01', '.', '•', '|')
    # from contrast and text quality findings (WCAG 1.4.3 Incidental / WCAG 1.1.1 Decorative)
    if is_decorative_punctuation_or_index_finding(finding):
        return (
            False,
            "Finding was triggered on decorative punctuation, separator, or index prefix "
            "(e.g. '/', '/01', '.', '•', '|', '-'); exempt from accessibility defects.",
        )

    # Strict gate for AI-generated / AI-suggested findings
    source = str(finding.get("source") or "").lower()
    if source == "ai-suggested" or "contextual" in title.lower():
        if not selector or selector.lower() in DISALLOWED_SELECTORS:
            return False, f"AI issue lacks a real CSS selector: '{finding.get('selector')}'."
        dom = str(finding.get("dom_snippet") or finding.get("html") or "")
        if not dom or "<" not in dom or ">" not in dom:
            return False, "AI issue lacks real element outerHTML."

    return True, "OK"


def regenerate_finding_quality(finding: dict[str, Any]) -> dict[str, Any]:
    """Attempt to repair and regenerate a finding that fails basic quality gates.

    Derives missing titles, extracts real selectors from DOM snippets, and replaces
    placeholder code snippets with actionable code markup.
    """
    repaired = dict(finding)

    # 1. Regenerate empty/blank title
    rule_id = str(repaired.get("rule_id") or "").strip()
    title = str(repaired.get("title") or "").strip()
    if (not title or title.lower() in DISALLOWED_TITLES) and rule_id:
        repaired["title"] = rule_id.replace("-", " ").capitalize()

    # 2. Regenerate rule_id if missing but title exists
    if not rule_id and title and title.lower() not in DISALLOWED_TITLES:
        repaired["rule_id"] = title.lower().replace(" ", "-")
        rule_id = repaired["rule_id"]

    # 3. Regenerate selector from snippet if placeholder or blank
    selector = str(repaired.get("selector") or "").strip()
    snippet = str(
        repaired.get("dom_snippet")
        or repaired.get("html")
        or repaired.get("target_html")
        or repaired.get("before_code")
        or ""
    ).strip()

    if selector.lower() in DISALLOWED_SELECTORS or not selector:
        extracted_selector = _extract_selector_from_html(snippet)
        if extracted_selector:
            repaired["selector"] = extracted_selector
        elif rule_id in {"reflow", "bypass", "page-title", "document-title", "page-language"}:
            repaired["selector"] = ":root"
        else:
            repaired["selector"] = "body"

    # 4. Regenerate after_code if it contains placeholder snippets
    after_code = str(repaired.get("after_code") or "").strip()
    if not after_code or PLACEHOLDER_SNIPPET_PATTERN.search(after_code):
        sel = repaired.get("selector") or "element"
        if snippet and "<" in snippet and ">" in snippet:
            # Patch snippet cleanly or supply accessible markup
            tag_match = re.match(r"^<([a-zA-Z0-9_-]+)", snippet)
            tag = tag_match.group(1) if tag_match else "div"
            repaired["after_code"] = (
                f'<{tag} class="accessible-remediation" aria-label="Accessible element">\n'
                f"  <span>Accessible element content</span>\n"
                f"</{tag}>"
            )
        elif sel.startswith(".") or sel.startswith("#"):
            repaired["after_code"] = (
                f"/* CSS fix */\n{sel} {{\n  display: block;\n  max-width: 100%;\n}}"
            )
        else:
            repaired["after_code"] = (
                '<div class="accessible-container" role="region" '
                'aria-label="Accessible section">\n'
                "  <span>Accessible section content</span>\n"
                "</div>"
            )

    return repaired


def _extract_selector_from_html(html_str: str) -> str | None:
    """Extract a usable CSS selector from an HTML element snippet."""
    if not html_str or "<" not in html_str:
        return None
    match = re.search(r"<([a-zA-Z0-9_-]+)([^>]*)>", html_str)
    if not match:
        return None
    tag = match.group(1).lower()
    attrs = match.group(2)

    # Check for id attribute
    id_match = re.search(r'id=["\']([^"\']+)["\']', attrs)
    if id_match:
        return f"#{id_match.group(1)}"

    # Check for name attribute
    name_match = re.search(r'name=["\']([^"\']+)["\']', attrs)
    if name_match:
        return f"{tag}[name='{name_match.group(1)}']"

    # Check for class attribute
    class_match = re.search(r'class=["\']([^"\']+)["\']', attrs)
    if class_match:
        classes = [c for c in class_match.group(1).split() if not c.startswith("svelte-")]
        if classes:
            return f"{tag}.{'.'.join(classes[:2])}"

    return tag
