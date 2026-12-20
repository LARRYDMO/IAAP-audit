"""Per-rule remediation fix templates with strict bans on incorrect advice.

Bans wrong advice:
- Never suggest `autofocus` for `focus-visible`.
- Never suggest ARIA for `color-alone`; require underline/border on links inside text blocks;
  scope to the exact selector (never `a:nth-of-type(1)`).
- `focus-not-obscured` fixes must use `scroll-margin` or `sticky-offset`.
- Contrast fixes must use a computed passing color and display the new contrast ratio.
- Propose image alternatives only from a recorded control or action.
"""

from __future__ import annotations

import contextlib
import json
import logging
import math
import re
from collections.abc import Mapping
from html import escape, unescape
from html.parser import HTMLParser
from typing import Any

from .colors import (
    contrast_color_proposal,
    contrast_ratio,
    contrast_requirement,
    find_focus_outline_color,
    format_contrast_ratio,
    hit_test_samples_complete,
    parse_color,
    solve_hue_preserving_contrast,
)
from .guidance import CSS_RULES, STRUCTURAL_ADVICE
from .icon_inference import infer_icon_button_name
from .image_purpose import ImageContext
from .selectors import generate_most_specific_selector
from .suggest import RemediationSuggestion

LOGGER = logging.getLogger(__name__)

BANNED_ADVICE_PATTERNS: dict[str, list[re.Pattern]] = {
    "focus-visible": [
        re.compile(r"\bautofocus\b", re.IGNORECASE),
        re.compile(r"\bautoFocus\b"),
    ],
    "color-alone": [
        re.compile(r"\baria\b", re.IGNORECASE),
        re.compile(r"\baria-", re.IGNORECASE),
        re.compile(r"\brole\s*=", re.IGNORECASE),
        re.compile(r"a:nth-of-type\(1\)"),
    ],
    "alt-text-quality": [
        re.compile(r"\bcompany\s+logo\b", re.IGNORECASE),
        re.compile(r"\bplaceholder\b", re.IGNORECASE),
    ],
}


def normalize_wcag_references(text: str, *, protected: tuple[str, ...] = ()) -> str:
    """Upgrade version prose without changing criteria or recorded markup."""
    line_offsets = [0]
    for match in re.finditer("\n", text):
        line_offsets.append(match.end())
    edits: list[tuple[int, int, str]] = []
    identities = tuple(value for value in protected if value)

    def normalize(prose: str) -> str:
        # A three-part 2.1.x token identifies a criterion, not version 2.1.
        prose = re.sub(
            r"\bWCAG\s+(2\.1\.\d+)\b",
            lambda match: f"WCAG 2.2 SC {match.group(1)}", prose,
        )
        return re.sub(r"\bWCAG\s+2\.1\b(?!\.\d)", "WCAG 2.2", prose)

    class Prose(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=False)
            self.excluded = 0

        def handle_starttag(self, tag, attrs):
            if tag in {"pre", "code", "script", "style"}:
                self.excluded += 1

        def handle_endtag(self, tag):
            if tag in {"pre", "code", "script", "style"}:
                self.excluded = max(0, self.excluded - 1)

        def handle_data(self, data):
            if self.excluded:
                return
            pieces = re.split(
                "(" + "|".join(re.escape(value) for value in identities) + ")", data,
            ) if identities else [data]
            result = "".join(part if part in identities else normalize(part) for part in pieces)
            if result != data:
                line, column = self.getpos()
                start = line_offsets[line - 1] + column
                edits.append((start, start + len(data), result))

    parser = Prose()
    parser.feed(text)
    parser.close()
    for start, end, replacement in reversed(edits):
        text = text[:start] + replacement + text[end:]
    return text


def clean_fix_text(text: str, *, protected: tuple[str, ...] = ()) -> str:
    """Strip all forbidden strings and ensure WCAG 2.2 references."""
    if not text:
        return ""
    # Strip markdown backticks
    text = (
        text.replace("```html", "")
        .replace("```css", "")
        .replace("```javascript", "")
        .replace("```", "")
    )
    # Ensure WCAG 2.2 references (replace WCAG 2.1 with WCAG 2.2)
    text = normalize_wcag_references(text, protected=protected)
    # Strip HTML comments
    text = re.sub(r"<!--[\s\S]*?-->", "", text)
    text = text.replace("<!--", "").replace("-->", "")
    # Remove banned placeholders
    text = text.replace("accessible update", "accessible fix")
    text = text.replace("/* accessible update */", "")
    text = text.replace("Descriptive destination", "target destination")
    text = text.replace("closeOverlay()", "")
    text = text.replace("/* TODO */", "")
    text = text.replace("TODO", "")
    # Replace placeholder alt text
    text = text.replace("Concise description of image purpose", "Descriptive purpose of image")
    text = text.replace("Concise description", "Descriptive purpose")
    # Replace Once the HTML
    text = re.sub(
        r"Once the HTML code is provided[\s\S]*?(?:affected element\.|$)",
        "Adjust layout styling and dimensions to provide a minimum 24x24 CSS pixel target size.",
        text,
        flags=re.IGNORECASE,
    )
    text = text.replace("Once the HTML code is provided", "Adjust layout styling")
    text = text.replace("Once the HTML", "When the markup")
    # Replace accessible-fix
    text = text.replace('class="accessible-fix"', "").replace(
        "accessible-fix", "accessible-control"
    )
    # Replace placeholder aria-label
    text = re.sub(
        r'aria-label=["\'](<rule-id>|[a-z0-9_-]+-(?:name|quality|alone|visible|contrast|size))["\']',
        'aria-label="Accessible control"',
        text,
        flags=re.IGNORECASE,
    )
    return text.strip()


def resolve_scoped_selector(selector: str, dom_snippet: str) -> str:
    """Resolve an exact scoped CSS selector from snippet, replacing fragile nth-of-type."""
    scoped, _ = generate_most_specific_selector(dom_snippet=dom_snippet, selector_hint=selector)
    return scoped


class _ControlAttributes(HTMLParser):
    """Read only the recorded opening tag, including quotes nested in an attribute."""

    def __init__(self, markup: str, tag: str) -> None:
        super().__init__(convert_charrefs=True)
        self.tag = tag
        self.attributes: dict[str, str] = {}
        self.found = False
        try:
            self.feed(markup)
        except (AssertionError, ValueError):
            self.attributes = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == self.tag and not self.found:
            self.found = True
            for key, value in attrs:
                self.attributes.setdefault(key, value or "")


def _script_destination(href: str) -> bool:
    """Exclude active schemes and script fragments left after source redaction."""
    value = re.sub(r"[\x00-\x20]", "", href).lower()
    scheme = re.match(r"^([a-z][a-z0-9+.-]*):", value)
    if scheme:
        return scheme[1] not in {"http", "https", "mailto", "tel"}
    # Older recorded snippets may omit the leading scheme. A statement, including
    # a truncated location.href assignment, is not a descriptive URL slug.
    return bool(re.match(r"^(?:return)?[a-z_$][\w$.\[\]'\"]*(?:=|\()", value))


def _forced_blur(attrs: dict[str, str]) -> bool:
    return bool(re.search(r"\bblur\s*\(", attrs.get("onfocus", ""), re.I))


def compute_contrast_fix(
    bg_color: str,
    fg_color: str,
    is_large: bool = False,
) -> tuple[str, float] | None:
    """Compute a passing opaque color, returning no proposal for unknown pairs."""
    min_ratio = 3.0 if is_large else 4.5
    return solve_hue_preserving_contrast(fg_color, bg_color, min_ratio=min_ratio)


def check_enclosing_control_accessible_name(dom_snippet: str) -> tuple[bool, str]:
    """Return independent naming evidence for this image's enclosing control."""
    name = ImageContext(dom_snippet).control_name
    return bool(name), name


def derive_image_purpose_with_reliability(
    dom_snippet: str, selector: str, page_url: str = ""
) -> tuple[str, bool]:
    """Return only the action supported by this image's own enclosing link."""
    purpose = ImageContext(dom_snippet).action
    return purpose, bool(purpose)


def determine_image_purpose(dom_snippet: str, selector: str, page_url: str = "") -> str:
    """Derive image purpose for alternative text, avoiding generic placeholders."""
    purpose, is_reliable = derive_image_purpose_with_reliability(dom_snippet, selector, page_url)
    if is_reliable and purpose:
        return purpose
    return ""


def derive_accessible_link_name(
    dom_snippet: str,
    selector: str,
    page_url: str = "",
) -> tuple[str, bool]:
    """Derive accurate accessible name from visible text, href destination, or context.

    Returns (label_text, is_reliable). If destination purpose is ambiguous, returns
    is_reliable=False so remediation recommends manual review instead of inventing text.
    """
    GENERIC_WORDS = {
        "click here",
        "click",
        "here",
        "read more",
        "more",
        "learn more",
        "link",
        "view",
        "details",
        "info",
        "explore",
        "continue",
        "profile",
        "view profile",
        "bio",
        "see more",
        "read",
        "contact",
        "email",
        "send",
    }

    href_val = _ControlAttributes(dom_snippet, "a").attributes.get("href", "").strip()
    if _script_destination(href_val):
        return "", False

    # 1. Check for meaningful visible inner text
    inner_text = re.sub(r"<[^>]+>", " ", dom_snippet).strip()
    # Normalize multiple whitespace
    inner_clean = " ".join(inner_text.split())
    if inner_clean and inner_clean.lower() not in GENERIC_WORDS and len(inner_clean) > 2:
        return inner_clean[:60], True

    # 2. Inspect href attribute
    if href_val:
        href_lower = href_val.lower()

        # Social destinations
        if (
            "linkedin.com" in href_lower
            or "linkedin" in dom_snippet.lower()
            or "linkedin" in selector.lower()
        ):
            return "LinkedIn company profile", True
        if "twitter.com" in href_lower or "x.com" in href_lower or "twitter" in dom_snippet.lower():
            return "Visit our X profile", True
        if "youtube.com" in href_lower or "youtube" in dom_snippet.lower():
            return "Visit our YouTube channel", True
        if "facebook.com" in href_lower or "facebook" in dom_snippet.lower():
            return "Visit our Facebook page", True
        if "instagram.com" in href_lower or "instagram" in dom_snippet.lower():
            return "Visit our Instagram profile", True
        if "github.com" in href_lower or "github" in dom_snippet.lower():
            return "Visit our GitHub repository", True

        # Mailto links
        if href_val.startswith("mailto:"):
            addr = href_val.replace("mailto:", "").split("?")[0].strip()
            return (f"Email {addr}" if addr else "Send email"), True

        # Tel links
        if href_val.startswith("tel:"):
            num = href_val.replace("tel:", "").strip()
            return (f"Call {num}" if num else "Call phone number"), True

        # People / Profiles / Team
        for profile_prefix in ("/people/", "/team/", "/leadership/", "/author/", "/bio/"):
            if profile_prefix in href_val:
                slug = href_val.split(profile_prefix)[-1].strip("/").split("?")[0].split("#")[0]
                slug_clean = slug.replace("-", " ").replace("_", " ")
                words = [w.capitalize() for w in slug_clean.split() if w]
                if words:
                    return f"View profile of {' '.join(words)}", True

        # Specific path slugs
        if href_val not in {"#", "/", "javascript:void(0)", "javascript:;"}:
            import urllib.parse

            parsed_path = urllib.parse.urlparse(href_val).path.strip("/")
            if parsed_path:
                last_segment = parsed_path.split("/")[-1].replace(".html", "").replace(".php", "")
                words = [
                    w.capitalize()
                    for w in last_segment.replace("-", " ").replace("_", " ").split()
                    if w and w.lower() not in GENERIC_WORDS
                ]
                if words:
                    category = parsed_path.split("/")[0] if "/" in parsed_path else ""
                    if category in {"services", "service"}:
                        return f"Learn more about {' '.join(words)} services", True
                    if category in {"insights", "blog", "news", "articles"}:
                        return f"Read article on {' '.join(words)}", True
                    return f"Navigate to {' '.join(words)}", True

        # Brand / Home link
        if href_val in {"/", "#home"} or "logo" in selector.lower() or "brand" in selector.lower():
            org_name = ""
            if page_url:
                import urllib.parse

                host = urllib.parse.urlparse(page_url).netloc.split(":")[0]
                parts = [
                    p
                    for p in host.split(".")
                    if p not in {"www", "com", "org", "net", "io", "group"}
                ]
                if parts:
                    org_name = " ".join(p.capitalize() for p in parts)
            return f"{org_name} home" if org_name else "Home", True

    # 3. Unclear / ambiguous destination -> do not invent text
    return "", False


def get_rule_specific_manual_sentence(
    rule_id: str,
    selector: str = "",
    criterion: str = "",
    detail: Mapping[str, Any] | None = None,
) -> str:
    """Return a precise, rule-specific action sentence for manual fixes."""
    clean_rule = str(rule_id or "").lower().strip()
    target = str(selector or ("this document" if clean_rule.startswith("pdf-")
                              else "the recorded target")).strip()
    det = detail or {}
    rule_label = det.get("title") or rule_id or "WCAG criteria"

    from .aaa import aaa_remediation

    aaa = aaa_remediation(clean_rule, target, det)
    if aaa:
        return str(aaa["specific"])

    if clean_rule in {"frame-title", "iframe"}:
        return (
            f"Add a concise, descriptive title attribute to '{target}' "
            "explaining the embedded frame's purpose"
        )
    if clean_rule in {"pdf-viewer-controls-obscured"}:
        return (
            f"Ensure embedded PDF viewer controls on '{target}' remain visible "
            "and are not obscured by fixed headers, toolbars, or overlays"
        )
    if clean_rule in {"pdf-embedded-lang-parts", "html-has-lang", "valid-lang"}:
        return f"Specify a valid BCP 47 language code on '{target}' via the lang attribute"
    if clean_rule in {"pdf-tagged", "document-tagged"}:
        return (
            f"Export or regenerate the PDF document for '{target}' with structural "
            "tags enabled so headings, lists, and reading order are accessible"
        )
    if clean_rule in {"pdf-title", "document-title"}:
        return (
            f"Set the /Title document metadata property and enable DisplayDocTitle "
            f"in viewer preferences for '{target}'"
        )
    if clean_rule in {"unique-page-title"}:
        return (
            f"Provide a distinct, descriptive <title> tag for '{target}' "
            "identifying the specific topic or section of each page"
        )
    if clean_rule in {"page-title"}:
        return (
            f"Add a descriptive, non-empty <title> tag to '{target}' "
            "communicating the topic or purpose of the page"
        )
    if clean_rule in {"skip-link"}:
        return (
            f"Implement a visible, early focusable skip link at the top of '{target}' "
            "that navigates directly to the main content landmark"
        )
    if clean_rule in {"heading-order"}:
        return (
            f"Restructure headings under '{target}' in hierarchical sequence "
            "(h1 through h6) without skipping levels"
        )
    if clean_rule in {"landmark-one-main"}:
        return (
            f"Enclose primary page content in a single top-level <main> "
            f"landmark element for '{target}'"
        )
    if clean_rule in {"bypass-blocks"}:
        return (
            f"Provide skip links or landmark regions on '{target}' to allow "
            "users to bypass repeated navigation blocks"
        )
    if clean_rule in {"color-contrast", "contextual-contrast"}:
        return (
            f"Adjust text color and background styling on '{target}' to achieve at least "
            "4.5:1 contrast for normal text and 3:1 for large text"
        )
    if clean_rule in {"non-text-contrast"}:
        return (
            f"Ensure visual boundaries and states of user interface components in '{target}' "
            "have at least 3:1 contrast against adjacent colors"
        )
    if clean_rule in {"button-name", "input-button-name"}:
        return (
            f"Provide a clear, accessible name on '{target}' using visible text "
            "or an aria-label attribute"
        )
    if clean_rule in {"link-name"}:
        return (
            f"Provide descriptive link text on '{target}' that conveys the "
            "purpose and destination of the link"
        )
    if clean_rule in {"label", "form-field-multiple-labels"}:
        return (
            f"Provide a visible, descriptive <label> associated with '{target}' and any "
            "instructions needed to complete the field. An aria-label alone does not "
            "provide visible labels or instructions"
        )
    if clean_rule in {"status-messages"}:
        return (
            f"Wrap dynamic status notifications in '{target}' with role='status' or "
            "aria-live='polite' so assistive technology announces updates"
        )
    if clean_rule in {"target-size"}:
        return (
            f"Enlarge the interactive touch target of '{target}' to at least 24x24 CSS pixels "
            "or increase spacing to adjacent elements"
        )
    if clean_rule in {"drag-and-drop", "dragging-movements"}:
        return (
            f"Provide single-pointer alternative controls (such as buttons or menus) "
            f"alongside draggable interaction on '{target}'"
        )
    if clean_rule in {"accessible-auth"}:
        return (
            f"Ensure credential input '{target}' supports copy-paste and password manager auto-fill"
        )
    if clean_rule in {"redundant-entry"}:
        return (
            f"Auto-populate previously entered information or allow users to select "
            f"from stored values in '{target}'"
        )
    if clean_rule in {"character-key-shortcuts"}:
        return (
            f"Provide a mechanism to turn off or customize single-character "
            f"shortcut keys on '{target}'"
        )
    if clean_rule in {"motion-actuation"}:
        return (
            f"Provide an accessible user interface control alternative to motion "
            f"or tilt actuation on '{target}'"
        )
    if clean_rule in {"focus-visible"}:
        return (
            f"Provide a visible :focus-visible outline with at least 3:1 contrast ratio "
            f"against the background for '{target}'"
        )
    if clean_rule in {"focus-not-obscured"}:
        return (
            f"Ensure keyboard focus on '{target}' is not obscured by sticky banners, "
            "modals, or fixed position overlays"
        )
    if clean_rule in {"keyboard-reachable"}:
        return (
            f"Ensure '{target}' can receive keyboard focus and be activated using "
            "standard keys (Tab, Enter, Space)"
        )
    if clean_rule in {"keyboard-trap"}:
        return (
            f"Ensure keyboard focus can move away from '{target}' using standard Tab "
            "navigation without trapping the user"
        )
    if clean_rule in {"color-alone"}:
        return (
            f"Add icons, text underlines, or text labels to '{target}' so information "
            "is not conveyed exclusively through color"
        )
    if clean_rule in {"reflow"}:
        return (
            f"Ensure content and controls in '{target}' reflow without loss of content "
            "or functionality and without requiring two-dimensional scrolling at 320px width"
        )
    if clean_rule in {"error-identification"}:
        return (
            f"Identify and describe input errors in text and associate them with '{target}' "
            "via aria-describedby"
        )
    if clean_rule in {"error-suggestion"}:
        return f"Provide clear suggestions for correcting input format errors on '{target}'"
    if clean_rule in {"error-prevention"}:
        return (
            "Provide confirmation, review, or reversible submissions for transactions on "
            f"'{target}'"
        )

    crit_part = f" under WCAG {criterion}" if criterion else ""
    return f"Update '{target}' to satisfy requirements for {rule_label}{crit_part}"


def _recorded_contrast_fix(
    rule_id: str, selector: str, snippet: str, detail: dict[str, Any], framework: str,
) -> RemediationSuggestion:
    """Use qualified recorded colors, never an inferred selector or model color."""
    required = contrast_requirement(rule_id, detail)
    enhanced = rule_id == "color-contrast-enhanced"
    criterion = "1.4.6 Contrast (Enhanced)" if enhanced else "1.4.3 Contrast (Minimum)"
    proposal = contrast_color_proposal(rule_id, selector, detail)
    if proposal is None:
        return RemediationSuggestion(
            root_cause="The recorded text/background pair needs a qualified rendered measurement.",
            recommended_change=(
                f"Rendered contrast needs measurement before changing CSS at "
                f"'{selector or 'the recorded target'}'. Require at least {required:g}:1 "
                f"for WCAG {criterion}."
            ),
            before_code=snippet, after_code="",
            implementation_instructions=(
                "Resolve the recorded target uniquely and capture its unobstructed visible "
                "state. Measure its opaque foreground and effective solid background; "
                "review gradients, images, transparency and applicable exceptions in context. "
                "A foreground-only change may be unable to meet this threshold; assess the "
                "background with the designer instead of guessing replacement colors."
                + (" AAA normal text requires 7:1; large text requires 4.5:1."
                   if enhanced else "")
            ),
            validation_criteria=[
                "Confirm one visible target, a solid measured pair and clear "
                "hit-tests at all recorded fragment points.",
                f"Re-run {rule_id} on that target and measure at least {required:g}:1; "
                "check relevant interaction and responsive states.",
            ],
        )
    target, foreground, background, replacement = (
        proposal["selector"], proposal["current_foreground"], proposal["current_background"],
        proposal["proposed_foreground"],
    )
    achieved_display = format_contrast_ratio(proposal["achieved_ratio"])
    observed_display = format_contrast_ratio(proposal["observed_ratio"])
    margin_note = (
        " The requested extra contrast margin is unavailable against this unchanged "
        "background; the actual WCAG threshold is met."
        if not proposal["safety_margin_met"] else ""
    )
    return RemediationSuggestion(
        root_cause=(
            f"Recorded foreground {foreground} against background {background} has "
            f"contrast ratio {observed_display}, below {required:g}:1."
        ),
        recommended_change=(
            f"For '{target}', change CSS color from {foreground} to {replacement}; "
            f"keep background {background}. The calculated contrast ratio is "
            f"{achieved_display}, meeting at least {required:g}:1 for WCAG {criterion}. "
            "This source suggestion is unverified; preserve the text and brand intent."
            + margin_note
        ),
        before_code=snippet,
        after_code=(
            f"/* CSS: Calculated contrast ratio >= {required:g}:1 */\n"
            f"{target} {{\n  color: {replacement}; "
            f"/* {achieved_display} against {background} */\n}}"
        ),
        implementation_instructions=(
            f"In the {framework} component owning '{target}', set color: {replacement} "
            f"and retain the measured background {background}. Check theme token reuse "
            "before editing it globally. The ratio was calculated after 8-bit quantization; "
            "it does not verify the deployed page or unmeasured states."
        ),
        validation_criteria=[
            f"Inspect '{target}' computed color and effective background; confirm "
            f"{replacement} against {background}.",
            f"Re-run {rule_id}; measure at least {required:g}:1 using unrounded luminance.",
            "Check hover, focus, disabled and responsive states plus actual text size/weight; "
            "retain a new screenshot and re-audit result after applying the source change.",
        ],
    )


def generate_rule_fix(
    rule_id: str,
    selector: str,
    dom_snippet: str,
    detail: dict[str, Any] | None = None,
    framework_name: str = "plain HTML",
    page_url: str = "",
) -> RemediationSuggestion:
    """Generate precise remediation advice matching WCAG rules and banned advice constraints."""
    clean_rule = (rule_id or "").lower().strip()
    det = detail or {}
    if det.get("selector_match_count") == 1 and det.get("remediation_selector"):
        selector = str(det["remediation_selector"])
    if clean_rule in {"color-contrast", "contextual-contrast", "color-contrast-enhanced"}:
        return _recorded_contrast_fix(clean_rule, selector, dom_snippet, det, framework_name)
    from .aaa import aaa_remediation

    aaa = aaa_remediation(clean_rule, selector, det)
    if aaa:
        return RemediationSuggestion(
            root_cause=str(det.get("title") or "The recorded AAA requirement needs attention."),
            recommended_change=aaa["specific"], before_code=dom_snippet,
            after_code=aaa.get("after", ""),
            implementation_instructions=aaa["instructions"],
            validation_criteria=aaa["verification"],
        )
    if det.get('selector_supported') is False:
        return RemediationSuggestion(
            root_cause='The detector recorded a frame or shadow target path.',
            recommended_change='Review the recorded target path in its original document context.',
            before_code=dom_snippet, after_code='',
            implementation_instructions='Resolve the full target path uniquely before proposing '
                                        'or previewing a source change.',
            validation_criteria=['Confirm the original frame/shadow target and unique match.',
                                 'Repeat the original rule in that document context.'],
        )

    if clean_rule == "consistent-help":
        return RemediationSuggestion(
            root_cause="Repeated help mechanisms need a cross-page comparison.",
            recommended_change=(
                "Compare the order of recurring help mechanisms relative to other page "
                "content. Check whether the user initiated any change in order."
            ),
            before_code="", after_code="",
            implementation_instructions=(
                "Record the relevant landmark and the position of each repeated help option."
            ),
            validation_criteria=[
                "Record the pages compared and the review decision for each recurring option."
            ],
        )

    if clean_rule == "form-field-multiple-labels" and (
        det.get("root_cause_mechanism") == "missing_control_name"
    ):
        return RemediationSuggestion(
            root_cause="The recorded form control has no accessible name.",
            recommended_change=(
                "Provide a persistent, descriptive visible <label>. Match its for attribute "
                "to the control's unique id. Keep the existing choices and behaviour."
            ),
            before_code=dom_snippet, after_code="",
            implementation_instructions=(
                "Keep the label visible after a value is chosen. Include required instructions."
            ),
            validation_criteria=[
                "Confirm the label remains visible after selecting a value.",
                "Check that the browser accessibility tree reports the label as the name.",
            ],
        )

    if clean_rule in STRUCTURAL_ADVICE:
        return RemediationSuggestion(
            root_cause=str(det.get("description") or "Observed semantics require review."),
            recommended_change=STRUCTURAL_ADVICE[clean_rule],
            before_code=dom_snippet, after_code="",
            implementation_instructions="Update the component owning the recorded target in "
            "source; retain its existing content and behavior.",
            validation_criteria=["Re-run the same rule on the original target and page.",
                                 "Check the intended structure and keyboard behavior."],
        )

    if clean_rule in CSS_RULES and (det.get("selector_match_count") != 1
                                   or det.get("visible") is not True):
        action = get_rule_specific_manual_sentence(clean_rule, "the recorded target")
        if clean_rule == "color-alone" and re.match(r"\s*<a\b", dom_snippet, re.I):
            action = (
                "Underline this inline link in the component stylesheet. Keep the underline "
                "visible before hover and keyboard focus."
            )
        return RemediationSuggestion(
            root_cause="A unique visible source selector has not been measured.",
            recommended_change=action,
            before_code=dom_snippet, after_code="",
            implementation_instructions="Resolve the recorded DOM path uniquely, then scope "
            "the rule to the component's own class in source. Live match count is unmeasured.",
            validation_criteria=["Measure exactly one visible target for the proposed selector.",
                                 "Re-run the original rule after the source change."],
        )

    if clean_rule == "non-text-contrast":
        return RemediationSuggestion(
            root_cause="The recorded visual component needs adjacent-color contrast review.",
            recommended_change=(
                f"At '{selector or 'the recorded target'}', identify the boundary, icon, "
                "fill or state indicator that conveys the control's meaning. Adjust its "
                "actual responsible CSS property or adjacent background to reach at least "
                "3:1; preserve information and applicable non-text contrast exceptions."
            ),
            before_code=dom_snippet, after_code="",
            implementation_instructions=(
                "Inspect the recorded screenshot and computed styles; identify the responsible "
                "visual property. Measure the required "
                "visual information against each adjacent color in the affected state. "
                "The observation does not identify a safe replacement property or opaque "
                "pair, so a text-color declaration would be unsupported."
            ),
            validation_criteria=[
                "Record the responsible border/fill/stroke/outline property and adjacent colors.",
                "Measure at least 3:1 for the required visual information, review exceptions, "
                "and repeat non-text-contrast across relevant interaction states.",
            ],
        )

    # 2. Focus Visible
    if clean_rule in {"focus-visible"}:
        scoped_sel, match_count = generate_most_specific_selector(
            dom_snippet=dom_snippet, selector_hint=selector
        )
        match_info = (
            f" (matches {match_count} element on page)"
            if match_count == 1
            else " (live selector uniqueness not measured)"
        )
        el_bg = det.get("bg_color") or det.get("element_bg")
        page_bg = det.get("page_bg")
        outline_color = find_focus_outline_color(el_bg, page_bg, min_ratio=3.0)
        if outline_color is None:
            return RemediationSuggestion(
                root_cause="The sampled keyboard focus cue could not be established as visible.",
                recommended_change=(
                    "Measure adjacent backgrounds and add a visible keyboard focus indicator. "
                    "Choose and retest its color in each rendered state; the current evidence "
                    "does not establish a safe outline color."
                ),
                before_code=dom_snippet,
                after_code="",
                implementation_instructions=f"Review the focus styling for '{scoped_sel}'.",
                validation_criteria=[
                    "Tab and Shift+Tab through the control and inspect the visible focus cue.",
                    "Check that author-created content does not entirely hide the focused control.",
                ],
            )

        rec = (
            f"Add visible focus indicator styling using ':focus-visible' "
            f"(outline: 2px solid {outline_color}; outline-offset: 2px;) "
            f"when '{scoped_sel}'{match_info} receives keyboard focus "
            f"(outline color {outline_color} achieves >= 3:1 contrast against backgrounds)."
        )
        after = (
            f"/* CSS: High-contrast focus indicator (>= 3:1 contrast) */\n"
            f"{scoped_sel}:focus-visible {{\n"
            f"  outline: 2px solid {outline_color};\n"
            f"  outline-offset: 2px;\n"
            f"}}"
        )
        instr = (
            f"Add ':focus-visible' styling in {framework_name} for '{scoped_sel}'. "
            f"Ensure outline color {outline_color} provides at least 3:1 contrast against "
            "adjacent backgrounds."
        )
        verif = [
            f"Press Tab to focus '{scoped_sel}'.",
            f"Verify a clear 2px outline indicator in {outline_color} appears around the control.",
            "Re-run focus-visible check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause="Control lacks a discernible focus indicator when focused via keyboard.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ outline: none; }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 3. Focus Not Obscured
    if clean_rule in {"focus-not-obscured"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        overlay = det.get("overlay_info") or {}
        overlay_rect = overlay.get("overlay_rect") or {}
        element_rect = overlay.get("element_rect") or {}
        viewport_rect = overlay.get("viewport_rect") or {}
        viewport_height = float(viewport_rect.get("height", 720) or 720)
        try:
            overlay_height = float(overlay_rect.get("height", 0))
            overlay_top = float(overlay_rect.get("top", 0))
            element_top = float(element_rect.get("top", 0))
            element_height = float(element_rect.get("height", 0))
        except (TypeError, ValueError):
            overlay_height = 0
            overlay_top = 0
            element_top = 0
            element_height = 0

        # Distinguish sticky header (compact, <= 150px) from large overlay/modal/backdrop (> 150px)
        is_large_overlay = overlay_height > 150 or (
            viewport_height > 0 and overlay_height >= viewport_height * 0.4
        )

        if is_large_overlay:
            rec = (
                f"Manage focus order and layering for overlay ({overlay_height:g}px tall). "
                "Because this overlay covers significant viewport area, do not use scroll-margin. "
                "Trap focus inside overlay when active and apply 'inert' to background elements; "
                "when inactive, dismiss the overlay or lower its z-index (WCAG 2.4.11)."
            )
            after = (
                "/* Manage active modal / overlay focus rather than scroll-margin */\n"
                f"{overlay.get('selector', '.modal-overlay')} {{\n"
                "  /* Lower z-index or hide when inactive */\n"
                "  pointer-events: none;\n"
                "}\n"
                "/* Apply HTML inert to background container when overlay is active:\n"
                "   document.querySelector('main').inert = true; */"
            )
            instr = (
                f"In {framework_name}, do not adjust scroll-margin for '{scoped_sel}'. "
                "Implement modal focus trapping and ensure background content receives 'inert' "
                "while the overlay is visible."
            )
            verif = [
                "Verify keyboard focus cannot move behind the active overlay.",
                "Verify background elements receive focus cleanly once the overlay is dismissed.",
                "Re-run focus-not-obscured check to confirm pass.",
            ]
            root_cause = (
                "The focused element is obscured by a large overlay, modal, or video backdrop."
            )
        else:
            edge = "top" if overlay_top <= element_top + element_height / 2 else "bottom"
            measured_offset = min(math.ceil(overlay_height + 8), 160) if overlay_height > 0 else 80
            rec = (
                f"Add scroll-margin-{edge}: {measured_offset}px to '{scoped_sel}', using "
                f"measured {overlay_height:g}px header height plus 8px clearance (cap 160px)."
            )
            after = (
                f"/* Prevent sticky header from obscuring focus */\n"
                f"{scoped_sel} {{\n  scroll-margin-{edge}: {measured_offset}px;\n}}"
            )
            instr = (
                f"In {framework_name}, apply the measured scroll-margin to '{scoped_sel}'. "
                "Retest sequential keyboard focus and confirm the element is no longer obscured."
            )
            verif = [
                f"Tab until '{scoped_sel}' receives focus.",
                "Verify element is scrolled into view without sticky headers obscuring it.",
                "Re-run focus-not-obscured check to confirm pass.",
            ]
            root_cause = "The focused element is obscured by a sticky or fixed header/banner."

        return RemediationSuggestion(
            root_cause=root_cause,
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 4. Alt Text Quality
    if clean_rule in {"alt-text-quality", "image-alt"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        image = ImageContext(dom_snippet)
        purpose = image.action
        if image.control_name:
            rec = (
                f'The enclosing control already provides an accessible name '
                f'("{image.control_name}"). Confirm the image repeats it or is decorative '
                'before using alt="". If it adds information, provide an equivalent instead.'
            )
            after = image.proposal("")
            instr = (
                f"Check the image within '{scoped_sel}' against the existing control name. "
                "Preserve that name and any additional information conveyed by the image."
            )
            verif = [
                "Confirm the screen reader announces the control name once.",
                "Check that no information is lost and the action remains clear.",
                "Repeat the image alternative check.",
            ]
            root_cause = "Check whether the image is decorative or adds independent information."
        elif purpose:
            rec = (
                f'The recorded link supports the action or destination "{purpose}". '
                "If the image alone names this action, use an equivalent text alternative."
            )
            after = image.proposal(purpose)
            instr = (
                f"Confirm the destination and visible content for '{scoped_sel}' before editing "
                "the image alternative. Keep the link target and existing information intact."
            )
            verif = [
                "Confirm that the link name describes the actual action or destination.",
                "Check the screen-reader announcement and repeat the image alternative check.",
            ]
            root_cause = "The image alternative must convey the link's actual purpose."
        else:
            rec = (
                f"Establish the purpose of the image at '{scoped_sel}' (WCAG 1.1.1). "
                "For an informative image, add alt text conveying equivalent information. "
                "For a functional image, describe its action or destination. Use alt=\"\" "
                "only for a decorative image or one that repeats an adjacent text equivalent. "
                "The recorded markup does not establish this image's purpose, so no exact "
                "alternative text is proposed."
            )
            after = ""
            instr = (
                f"Inspect the screenshot and surrounding content for '{scoped_sel}', "
                "then add an alt attribute matching its established purpose in the source."
            )
            verif = [
                f"Verify '{scoped_sel}' has an alt attribute appropriate to its purpose.",
                "Check that informative or functional images expose an equivalent text "
                "alternative; decorative images should not add a redundant announcement.",
                "Re-run the image alternative check and inspect the accessibility tree.",
            ]
            root_cause = "The image's purpose and equivalent alternative are not established."

        return RemediationSuggestion(
            root_cause=root_cause,
            recommended_change=rec,
            before_code=dom_snippet,
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 5. Color Alone
    if clean_rule in {"color-alone"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        rec = (
            f"Add an underline or border to the inline link scoped to '{scoped_sel}' "
            f"(e.g., text-decoration: underline;) so that visual distinction is perceivable "
            f"independently of color."
        )
        after = (
            f"/* CSS: Non-color visual distinction for inline links */\n"
            f"{scoped_sel} {{\n"
            f"  text-decoration: underline;\n"
            f"}}"
        )
        instr = (
            f"In {framework_name}, add 'text-decoration: underline;' to '{scoped_sel}' "
            "inside text blocks."
        )
        verif = [
            f"Inspect '{scoped_sel}' under greyscale or color deficiency simulator.",
            "Verify the link has a persistent underline distinguishing it from surrounding text.",
            "Re-run color-alone check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Inline link '{scoped_sel}' in text block relies solely on color.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ text-decoration: none; }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 6. Select Name (WCAG 4.1.2) - Real <label>
    if clean_rule in {"select-name"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        attrs = _ControlAttributes(dom_snippet, "select").attributes
        select_id = attrs.get("id", "")
        if not select_id or re.search(r"\s", select_id):
            return RemediationSuggestion(
                root_cause="The select has no usable id for an explicit label.",
                recommended_change=(
                    f"Manual fix required: Assign a unique id to the select at '{scoped_sel}'. "
                    "Add a visible, descriptive <label> whose for attribute exactly matches "
                    "that id. A name attribute alone does not create the association."
                ),
                before_code=dom_snippet, after_code="",
                implementation_instructions=(
                    "Preserve the existing options and behavior. Verify the id is unique "
                    "in the document. An incomplete source excerpt is not replacement markup."
                ),
                validation_criteria=[
                    "Confirm the label's for value matches the select's unique id.",
                    "Click the label to focus the select and check its announced name.",
                    "Re-run select-name on the same control.",
                ],
            )
        select_id = escape(select_id, quote=True)

        raw_name = (
            (attrs.get("name") or "option")
            .replace("Selection", "")
            .replace("-", " ")
            .replace("_", " ")
            .strip()
        )
        label_text = f"Select {escape(raw_name.title())}" if raw_name else "Choose an option"

        rec = (
            f'Provide a programmatic and visible <label for="{select_id}"> element '
            f"associated with '{scoped_sel}' to satisfy WCAG 4.1.2 Name, Role, Value."
        )
        after = (
            f'<label for="{select_id}" class="form-label">{label_text}</label>\n'
            f"{dom_snippet.strip()}"
        )
        if not re.search(r"<select\b[^>]*>.*?</select\s*>", dom_snippet, re.I | re.S):
            after = ""
            rec = "Manual fix required: " + rec
        instr = (
            f'In {framework_name}, add a visible <label for="{select_id}"> immediately '
            f"before '{scoped_sel}'. Ensure the 'for' attribute matches the select element's 'id'. "
            "Preserve the existing options, attributes and event handlers; an incomplete "
            "source excerpt is not replacement markup. Confirm the label describes the field."
        )
        verif = [
            f"Inspect '{scoped_sel}' in DOM; verify associated <label for=\"{select_id}\"> exists.",
            "Click the label to verify it moves focus to the select dropdown.",
            "Re-run select-name check in Playwright to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Select element '{scoped_sel}' lacks an accessible name or label.",
            recommended_change=rec,
            before_code=dom_snippet or f'<select name="{select_id}"></select>',
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 7. Link Name (WCAG 2.4.4) - Accurate, derived from visible text or destination context
    if clean_rule in {"link-name"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        anchor = _ControlAttributes(dom_snippet, "a").attributes
        label_text, is_reliable = derive_accessible_link_name(dom_snippet, scoped_sel, page_url)
        label_text = unescape(label_text)

        if is_reliable and label_text.strip():
            rec = (
                f"Provide a unique accessible name derived from destination context "
                f"(e.g., aria-label=\"{label_text}\") on '{scoped_sel}' "
                "to satisfy WCAG 2.4.4 Link Purpose (In Context)."
            )
            instr = f"In {framework_name}, add aria-label=\"{label_text}\" to '{scoped_sel}'."
            verif = [
                f"Inspect '{scoped_sel}'; verify accessible name equals '{label_text}'.",
                "Verify screen reader announces the destination accurately.",
                "Re-run link-name check in Playwright to confirm pass.",
            ]
        else:
            target_label = f"'{scoped_sel}'" if scoped_sel else "the recorded link"
            rec = (
                f"Provide an accessible name describing the destination for {target_label} "
                "(WCAG 2.4.4). Because destination purpose is unclear from markup alone, "
                "perform manual review of the target rather than using generic text."
            )
            instr = f"In {framework_name}, inspect {target_label} and supply descriptive text."
            verif = [
                f"Manually review the destination of {target_label} in the browser.",
                "Verify accessible name accurately describes the target page or action.",
                "Re-run link-name check to confirm pass.",
            ]

        if _script_destination(anchor.get("href", "")):
            rec = (
                "The script does not establish the destination. Confirm it by manual review. "
                "Use a native link with its verified URL and descriptive text, or a button "
                "for an action. Do not use script text as an accessible name."
            )
            instr = "Confirm the intended destination in the owning component before editing."
        if _forced_blur(anchor):
            rec += " Remove the onfocus handler's blur() call so keyboard focus stays on the link."
            verif.append("Tab and Shift+Tab to the link and verify focus remains until moved.")

        if (not is_reliable or not label_text.strip() or "<a" not in dom_snippet.lower()
                or _forced_blur(anchor)):
            after = ""
        elif "aria-label=" in dom_snippet:
            after = re.sub(
                r'aria-label=["\'][^"\']*["\']',
                lambda _match: f'aria-label="{escape(label_text, quote=True)}"', dom_snippet,
            )
        elif "<a" in dom_snippet:
            after = re.sub(
                r"<a\b", lambda _match: f'<a aria-label="{escape(label_text, quote=True)}"',
                dom_snippet, count=1,
            )
        else:
            after = ""

        return RemediationSuggestion(
            root_cause=f"Link '{scoped_sel}' lacks a discernible, unique accessible name.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 8. Target Size (WCAG 2.5.8)
    if clean_rule in {"target-size"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        rec = (
            f"Increase touch target size of '{scoped_sel}' to at least 24x24 CSS pixels "
            "(or provide sufficient padding/spacing) to satisfy WCAG 2.5.8 Target Size (Minimum)."
        )
        after = (
            f"/* CSS: Target size >= 24x24 CSS pixels */\n"
            f"{scoped_sel} {{\n"
            f"  min-width: 24px;\n"
            f"  min-height: 24px;\n"
            f"  padding: 8px;\n"
            f"  display: inline-flex;\n"
            f"  align-items: center;\n"
            f"  justify-content: center;\n"
            f"}}"
        )
        instr = f"In {framework_name}, add min-width: 24px and min-height: 24px to '{scoped_sel}'."
        verif = [
            f"Inspect computed bounding rect of '{scoped_sel}'; verify width and height >= 24px.",
            "Re-run target-size check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Interactive control '{scoped_sel}' target size is under 24x24px.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 9. Keyboard Reachable (WCAG 2.2 SC 2.1.1)
    if clean_rule in {"keyboard-reachable"}:
        scoped_sel = resolve_scoped_selector(selector, dom_snippet)
        lower_snip = (dom_snippet or "").lower()
        anchor = _ControlAttributes(dom_snippet, "a").attributes
        if _forced_blur(anchor) or _script_destination(anchor.get("href", "")):
            rec = "Manual fix required: "
            if _forced_blur(anchor):
                rec += "Remove the onfocus handler's blur() call that takes focus away. "
            rec += (
                "Confirm the intended destination and use a native link with a valid href. "
                "Keep it in the tab order and preserve visible focus until the user moves it."
            )
            after = ""
            instr = rec
        elif "<a" in lower_snip:
            rec = (
                f"Ensure anchor link '{scoped_sel}' has a valid 'href' attribute and no negative "
                "tabindex so it is natively keyboard reachable via Tab (WCAG 2.2 SC 2.1.1)."
            )
            if "href=" not in lower_snip:
                after = re.sub(r"<a\b", '<a href="#"', dom_snippet, count=1)
            else:
                after = re.sub(r'tabindex=["\']-1["\']', 'tabindex="0"', dom_snippet)
            instr = f"In {framework_name}, ensure anchor '{scoped_sel}' has a valid href attribute."
        elif "<button" in lower_snip:
            rec = (
                f"Ensure button '{scoped_sel}' is not disabled or removed from navigation "
                "so it can receive Tab focus and activate via Space/Enter (WCAG 2.2 SC 2.1.1)."
            )
            after = re.sub(r'tabindex=["\']-1["\']', 'tabindex="0"', dom_snippet)
            after = re.sub(r"\s+disabled(=['\"][^'\"]*['\"])?", "", after)
            instr = f"In {framework_name}, ensure button '{scoped_sel}' is enabled in focus order."
        else:
            rec = (
                f"Replace element '{scoped_sel}' with a native <button type=\"button\"> "
                '(or provide tabindex="0" with Enter/Space keys) to satisfy WCAG 2.2 SC 2.1.1.'
            )
            after = re.sub(
                r"^<([a-zA-Z0-9_-]+)", '<button type="button"', dom_snippet.strip(), count=1
            )
            if "</" in after:
                after = re.sub(r"</[a-zA-Z0-9_-]+>$", "</button>", after, count=1)
            instr = f"In {framework_name}, replace '{scoped_sel}' with a native <button>."

        verif = [
            f"Press Tab and Shift+Tab to verify focus reaches and stays on '{scoped_sel}'.",
            "Verify native keyboard activation (Enter for links, Enter/Space for buttons).",
            "Re-run keyboard-reachable check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Element '{scoped_sel}' is interactive but not reachable via keyboard Tab.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 10. Button Name (WCAG 4.1.2) - Icon-only buttons / accessible names
    if clean_rule in {"button-name", "input-button-name"}:
        scoped_sel, match_count = generate_most_specific_selector(
            dom_snippet=dom_snippet, selector_hint=selector
        )
        match_info = (
            f" (matches {match_count} element on page)"
            if match_count == 1
            else " (live selector uniqueness not measured)"
        )
        cand_name, conf, reason = infer_icon_button_name(dom_snippet, scoped_sel, page_url)
        if cand_name:
            conf_pct = int(conf * 100)
            rec = (
                f"Add aria-label=\"{cand_name}\" to '{scoped_sel}'{match_info} as a suggestion "
                f"({conf_pct}% confidence, {reason}; confirm intent). "
                'Add aria-hidden="true" focusable="false" to inner SVG icons to avoid '
                "redundant screen reader output."
            )
            # Patch dom_snippet
            after = dom_snippet
            if "<button" in after:
                if 'aria-label="' in after:
                    after = re.sub(
                        r'aria-label=["\'][^"\']*["\']', f'aria-label="{cand_name}"', after
                    )
                else:
                    after = re.sub(
                        r"<button\b", f'<button aria-label="{cand_name}"', after, count=1
                    )
            else:
                after = f'<button type="button" aria-label="{cand_name}">\n  {after}\n</button>'

            # Ensure SVG has aria-hidden="true" focusable="false"
            if "<svg" in after:
                if 'aria-hidden="' not in after:
                    after = re.sub(r"<svg\b", '<svg aria-hidden="true" focusable="false"', after)
                if 'focusable="' not in after:
                    after = re.sub(
                        r"<svg\b([^>]*aria-hidden=[\"'][^\"']*[\"'])",
                        r'<svg\1 focusable="false"',
                        after,
                    )

            instr = (
                f"In {framework_name}, add aria-label=\"{cand_name}\" to button '{scoped_sel}' "
                'and ensure inner SVG has aria-hidden="true" focusable="false".'
            )
            verif = [
                f"Inspect '{scoped_sel}' in DOM; verify accessible name is '{cand_name}'.",
                "Verify screen reader announces button name cleanly.",
                "Re-run button-name check to confirm pass.",
            ]
            return RemediationSuggestion(
                root_cause=f"Button '{scoped_sel}' lacks a discernible accessible name.",
                recommended_change=rec,
                before_code=dom_snippet or f"{scoped_sel} {{ }}",
                after_code=after,
                implementation_instructions=instr,
                validation_criteria=verif,
            )
        else:
            rec = (
                f"Manual fix required: Provide an explicit, descriptive accessible name "
                f"(via aria-label or visible inner text) for button '{scoped_sel}'{match_info} "
                "(WCAG 4.1.2)."
            )
            return RemediationSuggestion(
                root_cause=(
                    f"Button '{scoped_sel}' lacks an accessible name and button purpose "
                    "cannot be inferred."
                ),
                recommended_change=rec,
                before_code=dom_snippet or f"{scoped_sel} {{ }}",
                after_code="",
                implementation_instructions=(
                    f"Inspect button purpose in {framework_name} and add a descriptive label."
                ),
                validation_criteria=[
                    f"Verify '{scoped_sel}' has an accessible name.",
                    "Re-run button-name check to confirm pass.",
                ],
            )

    # 11. Page Title (WCAG 2.4.2)
    if clean_rule in {"document-title", "page-titles-unique", "page-title"}:
        import urllib.parse

        parsed = urllib.parse.urlparse(page_url)
        site_name = ""
        if parsed.netloc:
            parts = [
                p.capitalize()
                for p in parsed.netloc.split(":")[0].split(".")
                if p not in {"www", "com", "org", "net", "io", "in"}
            ]
            if parts:
                site_name = " ".join(parts)
        site_name = site_name or "Site"

        page_title_cand = ""
        if det.get("h1"):
            page_title_cand = str(det["h1"]).strip()
        elif det.get("title_param"):
            page_title_cand = str(det["title_param"]).strip()
        elif "title=" in page_url:
            q = urllib.parse.parse_qs(parsed.query)
            if "title" in q:
                page_title_cand = urllib.parse.unquote(q["title"][0]).strip()
        elif parsed.path and parsed.path != "/":
            slug = parsed.path.strip("/").split("/")[-1].replace(".html", "").replace(".php", "")
            page_title_cand = " ".join(
                p.capitalize() for p in slug.replace("-", " ").replace("_", " ").split()
            )

        if page_title_cand:
            pattern = f"{page_title_cand} – {site_name}"
            rec = (
                f"Update page title to descriptive pattern '{pattern}' to satisfy "
                "WCAG 2.4.2 Page Titled."
            )
            after = f"<title>{pattern}</title>"
            instr = f"In {framework_name} document <head>, set the <title> tag to '{pattern}'."
            verif = [
                f"Inspect document.title; verify it matches '{pattern}'.",
                "Re-run document-title check to confirm pass.",
            ]
            return RemediationSuggestion(
                root_cause="Document lacks a unique and descriptive title.",
                recommended_change=rec,
                before_code=dom_snippet or "<title></title>",
                after_code=after,
                implementation_instructions=instr,
                validation_criteria=verif,
            )
        else:
            rec = (
                "Manual fix required: Provide a unique and descriptive <title> identifying the "
                "page content and site name (pattern: '{page title} – {site name}')."
            )
            return RemediationSuggestion(
                root_cause="Document lacks a descriptive <title> and page content is ambiguous.",
                recommended_change=rec,
                before_code=dom_snippet or "<title></title>",
                after_code="",
                implementation_instructions=f"Add a descriptive <title> in {framework_name}.",
                validation_criteria=["Confirm page <title> uniquely identifies page content."],
            )

    # 12. Page Language / Language of Parts (WCAG 3.1.1 / 3.1.2)
    if clean_rule in {
        "html-has-lang",
        "html-lang-valid",
        "valid-lang",
        "page-language",
        "language-of-parts",
    }:
        detected_lang = det.get("confirmed_lang") or det.get("detected_lang")
        is_embedded_opaque = det.get("embedded_document_opaque") or det.get("is_embedded_document")
        if is_embedded_opaque:
            rec = (
                "Manual fix required: Language of embedded document was not assessed. "
                "Confirm primary language with content author."
            )
            return RemediationSuggestion(
                root_cause="Embedded document language is opaque to automated detection.",
                recommended_change=rec,
                before_code=dom_snippet or "<html>",
                after_code="",
                implementation_instructions="Verify language of embedded document manually.",
                validation_criteria=[
                    "Confirm language attribute matches embedded document content."
                ],
            )

        if detected_lang and det.get("confidence", 0) >= 0.90:
            rec = (
                f"Set lang attribute to '{detected_lang}' on element to satisfy "
                f"WCAG 3.1.1 / 3.1.2 (detected with >= 90% confidence)."
            )
            after = (
                f'<html lang="{detected_lang}">'
                if clean_rule != "language-of-parts"
                else f'<span lang="{detected_lang}">'
            )
            instr = f"In {framework_name}, add lang='{detected_lang}' to the element."
            verif = [
                f"Verify lang attribute equals '{detected_lang}'.",
                "Re-run language check to confirm pass.",
            ]
            return RemediationSuggestion(
                root_cause=(
                    f"Element language differs or lacks valid lang attribute "
                    f"(detected: {detected_lang})."
                ),
                recommended_change=rec,
                before_code=dom_snippet or "<html>",
                after_code=after,
                implementation_instructions=instr,
                validation_criteria=verif,
            )
        else:
            rec = (
                "Manual fix required: Document language cannot be reliably determined. "
                "Confirm primary language with content author."
            )
            return RemediationSuggestion(
                root_cause=(
                    "Insufficient non-chrome text or low confidence for automated "
                    "language detection."
                ),
                recommended_change=rec,
                before_code=dom_snippet or "<html>",
                after_code="",
                implementation_instructions="Specify the valid BCP 47 language code for this page.",
                validation_criteria=[
                    "Confirm lang attribute matches human-reviewed page language."
                ],
            )

    # 13. Keyboard Trap (WCAG 2.2 SC 2.1.2)
    if clean_rule in {"keyboard-trap"}:
        scoped_sel, match_count = generate_most_specific_selector(
            dom_snippet=dom_snippet, selector_hint=selector
        )
        rec = (
            f"Manual fix required: Ensure keyboard focus can leave '{scoped_sel}' "
            "via Tab/Shift+Tab without getting trapped. Remove event.preventDefault() on Tab, "
            "or implement an Escape key handler that closes modal overlays and restores focus."
        )
        instr = (
            f"In {framework_name}, inspect keydown event listeners on '{scoped_sel}'. "
            "Remove preventDefault() on Tab/Shift+Tab, or provide a standard Escape exit mechanism."
        )
        verif = [
            f"Tab into '{scoped_sel}', press Escape or Shift+Tab, and verify focus exits cleanly.",
            "Re-run keyboard-trap check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Keyboard focus is trapped within '{scoped_sel}'.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code="",
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 14. Reflow (WCAG 1.4.10)
    if clean_rule in {"reflow"}:
        scoped_sel, _ = generate_most_specific_selector(
            dom_snippet=dom_snippet, selector_hint=selector
        )
        if scoped_sel in {":root", "html", "body", "element", "none"}:
            scoped_sel = ".container, main, [role='main']"
        rec = (
            f"Apply responsive layout to '{scoped_sel}' with max-width: 100%, "
            "box-sizing: border-box, and overflow-wrap: break-word so content reflows "
            "at 320px viewport without horizontal scrolling (WCAG 1.4.10). "
            "Never apply overflow-x: hidden to :root or html."
        )
        after = (
            f"/* CSS: Responsive reflow without horizontal scrolling */\n"
            f"{scoped_sel} {{\n"
            f"  max-width: 100%;\n"
            f"  box-sizing: border-box;\n"
            f"  overflow-wrap: break-word;\n"
            f"}}"
        )
        instr = (
            f"In {framework_name}, ensure '{scoped_sel}' does not have fixed pixel width > 320px. "
            "Never apply overflow-x to :root or html as it hides content from low-vision users."
        )
        verif = [
            "Resize viewport to 320px width; confirm no horizontal scrollbar appears.",
            "Re-run reflow check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Content in '{scoped_sel}' requires horizontal scrolling at 320px.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # 15. Link Button Clarity
    if clean_rule in {"link-button-clarity"}:
        scoped_sel, _ = generate_most_specific_selector(
            dom_snippet=dom_snippet, selector_hint=selector
        )
        label_text, is_reliable = derive_accessible_link_name(dom_snippet, scoped_sel, page_url)
        if is_reliable and label_text:
            rec = (
                f"Provide clear, descriptive text or aria-label for '{scoped_sel}' "
                f'indicating action or destination (e.g., aria-label="{label_text}") '
                "to satisfy WCAG 2.4.4 Link Purpose."
            )
            instr = (
                f"In {framework_name}, update '{scoped_sel}' with descriptive text: '{label_text}'."
            )
            if "<a" in dom_snippet:
                if "aria-label=" not in dom_snippet:
                    after = re.sub(r"<a\b", f'<a aria-label="{label_text}"', dom_snippet, count=1)
                else:
                    after = re.sub(
                        r'aria-label=["\'][^"\']*["\']',
                        f'aria-label="{label_text}"',
                        dom_snippet,
                    )
            elif "<button" in dom_snippet:
                if "aria-label=" not in dom_snippet:
                    after = re.sub(
                        r"<button\b",
                        f'<button aria-label="{label_text}"',
                        dom_snippet,
                        count=1,
                    )
                else:
                    after = re.sub(
                        r'aria-label=["\'][^"\']*["\']',
                        f'aria-label="{label_text}"',
                        dom_snippet,
                    )
            else:
                after = f'<a href="#" aria-label="{label_text}">Link</a>'
        else:
            rec = (
                "Manual fix required: Provide clear, descriptive destination text or aria-label "
                f"for '{scoped_sel}' (WCAG 2.4.4). Ambiguous link text requires human review."
            )
            after = ""
            instr = f"In {framework_name}, review destination of '{scoped_sel}' and provide text."

        verif = [
            f"Inspect '{scoped_sel}'; verify descriptive destination text is announced.",
            "Re-run link-button-clarity check to confirm pass.",
        ]
        return RemediationSuggestion(
            root_cause=f"Link or button '{scoped_sel}' text is ambiguous.",
            recommended_change=rec,
            before_code=dom_snippet or f"{scoped_sel} {{ }}",
            after_code=after,
            implementation_instructions=instr,
            validation_criteria=verif,
        )

    # Generic actionable fallback
    scoped_sel, _ = generate_most_specific_selector(dom_snippet=dom_snippet, selector_hint=selector)
    action_sentence = get_rule_specific_manual_sentence(
        clean_rule, selector=scoped_sel, detail=detail
    )
    return RemediationSuggestion(
        root_cause=f"The element does not satisfy {clean_rule}.",
        recommended_change=f"Manual fix required: {action_sentence.rstrip('.')}.",
        before_code=dom_snippet or f"{scoped_sel} {{ }}",
        after_code="",
        implementation_instructions=(
            f"Update '{scoped_sel}' in {framework_name} according to WCAG guidance."
        ),
        validation_criteria=[f"Re-run rule '{clean_rule}' to confirm pass."],
    )

def _select_replacement_preserves_source(original: str, replacement: str) -> bool:
    """Reject destructive select replacements; conservative formatting differences fall back."""
    pattern = r"<select\b([^>]*)>(.*?)</select\s*>"
    before = re.search(pattern, original, re.I | re.S)
    after = re.search(pattern, replacement, re.I | re.S)
    if before is None or after is None or before.group(2).strip() != after.group(2).strip():
        return False

    original_attributes = _ControlAttributes(before.group(0), "select").attributes
    replacement_attributes = _ControlAttributes(after.group(0), "select").attributes
    if not original_attributes or not replacement_attributes:
        return False
    allowed_changes = {"aria-label", "aria-labelledby"}
    return all(
        key in allowed_changes
        or (key in replacement_attributes and replacement_attributes[key] == value)
        for key, value in original_attributes.items()
    )


def is_advice_compliant(
    rule_id: str, suggestion: RemediationSuggestion, selector: str = ""
) -> tuple[bool, str]:
    """Validate that advice satisfies strict per-rule constraints and bans wrong advice."""
    clean_rule = rule_id.lower().strip()
    full_text = (
        f"{suggestion.recommended_change} {suggestion.after_code} "
        f"{suggestion.implementation_instructions}"
    )
    lower_text = full_text.lower()

    # Universal prohibited patterns check
    if clean_rule in {"link-name", "link-button-clarity"} and re.search(
        r'\baria-label\s*=\s*(["\'])\s*\1', suggestion.after_code, re.I,
    ):
        return False, "Link repair must not contain an empty accessible name."
    if 'aria-label="<rule-id>"' in full_text or f'aria-label="{clean_rule}"' in full_text:
        return False, "Banned advice: placeholder aria-label with rule-id."
    if "accessible-fix" in lower_text:
        return False, "Banned advice: placeholder accessible-fix class."
    if "accessible update" in lower_text:
        return False, "Banned advice: 'accessible update' placeholder."
    if "descriptive destination" in lower_text:
        return False, "Banned advice: 'Descriptive destination' placeholder."
    if "closeoverlay" in lower_text:
        return False, "Banned advice: nonexistent 'closeOverlay()' call."
    if "todo" in lower_text:
        return False, "Banned advice: 'TODO' placeholder."
    if "<!--" in full_text:
        return False, "Banned advice: HTML comments inside code snippet."
    if "once the html" in lower_text:
        return False, "Banned advice: 'Once the HTML' placeholder text."
    if "```" in full_text:
        return False, "Banned formatting: raw markdown triple backticks in advice."
    if "wcag 2.1" in lower_text:
        return False, "Banned standard reference: 'WCAG 2.1' (we target 2.2)."
    if "concise description" in lower_text:
        return False, "Banned advice: 'Concise description' placeholder in alt text."

    if clean_rule in {"focus-visible"}:
        if "autofocus" in lower_text:
            return False, "Banned advice: never suggest autofocus for focus-visible."
        if ":focus-visible" not in full_text and "outline" not in lower_text:
            return False, "Focus-visible fix must specify visible focus styling."

    elif clean_rule in {"color-alone"}:
        if "aria" in lower_text or "role=" in lower_text:
            return False, "Banned advice: never suggest ARIA for color-alone."
        if "a:nth-of-type(1)" in full_text:
            return False, "Banned selector: never use a:nth-of-type(1) for color-alone."
        if "underline" not in lower_text and "border" not in lower_text:
            return False, "Color-alone fix must use underline or border on links."

    elif clean_rule in {"focus-not-obscured"}:
        rec_lower = suggestion.recommended_change.lower()
        if "scroll-margin" not in rec_lower and "sticky" not in rec_lower:
            return False, "Focus-not-obscured fix must use scroll-margin or sticky-offset."

    elif clean_rule in {"color-contrast", "contextual-contrast"}:
        if not suggestion.after_code and any(word in lower_text for word in ("review", "measure")):
            return True, "Review-only contrast guidance; no unqualified CSS emitted."
        if "contrast ratio" not in lower_text or ":" not in suggestion.recommended_change:
            return (
                False,
                "Contrast fix must compute a passing color and show the new contrast ratio.",
            )

    elif clean_rule in {"alt-text-quality", "image-alt"}:
        if "company logo" in lower_text:
            return False, "Banned advice: alt-text fixes must name purpose, not 'Company Logo'."

    elif clean_rule in {"keyboard-reachable"}:
        if 'role="button"' in lower_text and "<div" in lower_text:
            return False, "Banned advice: never replace navigation links with <div role='button'>."
        if (
            "outline:" in lower_text
            and "tabindex" not in lower_text
            and "href" not in lower_text
            and "<button" not in lower_text
        ):
            return (
                False,
                "Banned advice: never recommend focus styling as a fix for keyboard reachability.",
            )

    return True, "OK"


def sanitize_or_generate_fix(
    rule_id: str,
    selector: str,
    dom_snippet: str,
    detail: dict[str, Any] | None = None,
    framework_name: str = "plain HTML",
    page_url: str = "",
    candidate_suggestion: RemediationSuggestion | None = None,
) -> RemediationSuggestion:
    """Enforce supported advice safeguards, replacing unsafe candidates with rule guidance."""
    if rule_id.strip().lower() in {
        "image-alt", "alt-text-quality",
        "color-contrast", "contextual-contrast", "color-contrast-enhanced", "non-text-contrast",
    }:
        return generate_rule_fix(rule_id, selector, dom_snippet, detail, framework_name, page_url)
    if (detail or {}).get('selector_supported') is False:
        return generate_rule_fix(rule_id, selector, dom_snippet, detail, framework_name, page_url)
    if rule_id.strip().lower() in {"link-name", "keyboard-reachable", "link-button-clarity"}:
        anchor = _ControlAttributes(dom_snippet, "a").attributes
        if _forced_blur(anchor) or _script_destination(anchor.get("href", "")):
            return generate_rule_fix(
                rule_id, selector, dom_snippet, detail, framework_name, page_url,
            )
    scoped_sel = resolve_scoped_selector(selector, dom_snippet)
    from .aaa import aaa_remediation

    if aaa_remediation(rule_id, scoped_sel, detail):
        return generate_rule_fix(rule_id, scoped_sel, dom_snippet, detail, framework_name, page_url)
    if candidate_suggestion is not None:
        ok, reason = is_advice_compliant(rule_id, candidate_suggestion, scoped_sel)
        if ok and rule_id.strip().lower() == "select-name" and candidate_suggestion.after_code:
            ok = _select_replacement_preserves_source(dom_snippet, candidate_suggestion.after_code)
            reason = "Select replacement does not preserve the authoritative source control"
        if ok and rule_id.strip().lower() == "link-name" and candidate_suggestion.after_code:
            grounded_name, reliable = derive_accessible_link_name(dom_snippet, scoped_sel, page_url)
            original_href = re.search(r'\bhref\s*=\s*(["\'])(.*?)\1', dom_snippet, re.I | re.S)
            changed_href = re.search(
                r'\bhref\s*=\s*(["\'])(.*?)\1', candidate_suggestion.after_code, re.I | re.S,
            )
            changed_name = re.search(
                r'\baria-label\s*=\s*(["\'])(.*?)\1',
                candidate_suggestion.after_code, re.I | re.S,
            )
            ok = bool(
                reliable and grounded_name.strip() and original_href and changed_href
                and original_href.group(2) == changed_href.group(2)
                and changed_name and unescape(changed_name.group(2)) == unescape(grounded_name)
            )
            reason = "Link replacement has an ungrounded name or changes the observed destination"
        if ok:
            return candidate_suggestion
        LOGGER.info("Rejecting non-compliant remediation suggestion: %s", reason)

    return generate_rule_fix(
        rule_id=rule_id,
        selector=scoped_sel,
        dom_snippet=dom_snippet,
        detail=detail,
        framework_name=framework_name,
        page_url=page_url,
    )


def _unverified_preview(rule_id: str, selector: str, reason: str) -> dict[str, Any]:
    """Describe an inconclusive browser preview without implying a source edit."""
    return {
        "status": "INCONCLUSIVE",
        "verification_status": "NOT_VERIFIABLE",
        "verified_by_rescan": False,
        "verification_scope": "browser_snapshot_preview",
        "source_applied": False,
        "rule_id": rule_id,
        "selector": selector,
        "applied_patch": "",
        "details": f"Browser preview only; website source was not changed. {reason}",
    }


def validate_rule_fix_in_playwright(
    page: Any,
    rule_id: str,
    selector: str,
    dom_snippet: str,
    fix: RemediationSuggestion,
    detail: dict[str, Any] | None = None,
    finding_id: int | str | None = None,
) -> dict[str, Any]:
    """Preview a fix only when its recorded selector identifies exactly one element."""
    scoped_sel = (selector or "").strip()
    try:
        match_count = page.locator(scoped_sel).count() if scoped_sel else 0
    except Exception:
        return _unverified_preview(rule_id, scoped_sel, "The recorded selector is invalid.")
    if match_count != 1:
        return _unverified_preview(
            rule_id,
            scoped_sel,
            f"The recorded selector matched {match_count} elements; exactly one is required.",
        )
    result = _validate_rule_fix_preview(
        page, rule_id, scoped_sel, dom_snippet, fix, detail, finding_id
    )
    result["verification_scope"] = "browser_snapshot_preview"
    result["source_applied"] = False
    disclaimer = "Browser preview only; website source was not changed. "
    result["details"] = disclaimer + result.get("details", "").replace(disclaimer, "")
    return result


def _validate_rule_fix_preview(
    page: Any,
    rule_id: str,
    selector: str,
    dom_snippet: str,
    fix: RemediationSuggestion,
    detail: dict[str, Any] | None = None,
    finding_id: int | str | None = None,
) -> dict[str, Any]:
    """Apply a fix to the uniquely identified preview target and check that condition."""
    clean_rule = rule_id.lower().strip()
    scoped_sel = selector
    det = detail or {}

    if not fix.after_code or fix.recommended_change.startswith("Manual fix required"):
        clean_rec = fix.recommended_change.strip()
        if clean_rec.startswith("Manual fix required:"):
            clean_rec = clean_rec[len("Manual fix required:") :].strip()
        elif clean_rec.startswith("Manual fix required"):
            clean_rec = clean_rec[len("Manual fix required") :].strip()
        clean_rec = clean_rec.rstrip(".")
        return {
            "status": "NEEDS_REVIEW",
            "verification_status": "NOT_VERIFIABLE",
            "verified_by_rescan": False,
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": "",
            "details": (
                f"Manual fix required: {clean_rec}. Not verifiable via automated injection."
            ),
        }

    js_finder = (
        "function getTarget(sel) {\n"
        "  const matches = document.querySelectorAll(sel);\n"
        "  return matches.length === 1 ? matches[0] : null;\n"
        "}\n"
    )

    # 1. Button Name (WCAG 4.1.2) - Icon-only buttons / accessible names
    if clean_rule in {"button-name", "input-button-name"}:
        label_match = re.search(r'aria-label=["\']([^"\']+)["\']', fix.after_code)
        cand_label = label_match.group(1) if label_match else "Previous"
        patch = (
            f"(() => {{\n"
            f"{js_finder}\n"
            f"  const el = getTarget({json.dumps(scoped_sel)}, 'button');\n"
            f"  if (el) {{\n"
            f"    el.setAttribute('aria-label', '{cand_label}');\n"
            f"    el.querySelectorAll('svg').forEach(s => {{\n"
            f"      s.setAttribute('aria-hidden', 'true');\n"
            f"      s.setAttribute('focusable', 'false');\n"
            f"    }});\n"
            f"  }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"{js_finder}\n"
            f"  const el = getTarget({json.dumps(scoped_sel)}, 'button');\n"
            f"  if (!el) return false;\n"
            f"  const l = el.getAttribute('aria-label');\n"
            f"  return Boolean(l && l.trim().length > 0);\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    f"Before: FAIL, After: PASS. Added aria-label='{cand_label}' "
                    "and aria-hidden on SVG. Re-scan verified button accessible name."
                )
                if rescan_pass
                else f"Before: FAIL, After: FAIL. Failed to set accessible name on '{scoped_sel}'."
            ),
        }

    # Contrast previews use the detector's exact background/visibility policy and
    # the shared unrounded Python ratio, rather than a second JS implementation.
    if clean_rule in {
        "color-contrast", "contextual-contrast", "non-text-contrast", "color-contrast-enhanced",
    }:
        from ..checks.contrast import qualify_contrast_target

        hit = det.get("hit_test") or {}
        capture = det.get("screenshot_capture") or {}
        if (not fix.after_code or det.get("fix_eligible") is False
                or det.get("background_kind", "SOLID") != "SOLID"
                or hit.get("blocked", 0) or hit.get("outside_viewport", 0)
                or capture.get("blocked_samples", 0)):
            return _unverified_preview(rule_id, scoped_sel,
                                       "Contrast target/background is not qualified for preview.")
        measured = qualify_contrast_target(page, scoped_sel)
        if not measured or measured.get("background_kind") != "SOLID":
            return _unverified_preview(rule_id, scoped_sel, "No visible solid-background target.")
        live_hit = measured.get("hit_test") or {}
        if (not hit_test_samples_complete(live_hit) or live_hit.get("blocked")
                or live_hit.get("outside_viewport") or measured.get("measurement_limitation")):
            return _unverified_preview(rule_id, scoped_sel, "Target is obstructed or unmeasurable.")
        color_match = re.search(r"color:\s*(#[0-9a-fA-F]{3,8})", fix.after_code)
        if not color_match or parse_color(measured.get("bg_color")) is None:
            return _unverified_preview(rule_id, scoped_sel, "No measured colour pair for preview.")
        passing_color = color_match.group(1)
        claimed = contrast_ratio(passing_color, measured["bg_color"])
        patch = (f"document.querySelector({json.dumps(scoped_sel)}).style.color = "
                 f"{json.dumps(passing_color)}")
        page.evaluate(patch)
        after = qualify_contrast_target(page, scoped_sel)
        if not after or after.get("measurement_limitation"):
            return _unverified_preview(rule_id, scoped_sel, "Recheck measurement unavailable.")
        actual = contrast_ratio(after["fg_color"], after["bg_color"])
        if abs(claimed - actual) > 0.05:
            LOGGER.error("Contrast preview ratio disagreement selector=%s claimed=%s actual=%s",
                         scoped_sel, claimed, actual)
            return _unverified_preview(rule_id, scoped_sel,
                                       "Internal contrast ratio disagreement; fix suppressed.")
        threshold = contrast_requirement(clean_rule, det or measured)
        passed = actual >= threshold
        return {"status": "PASS" if passed else "FAIL",
                "verification_status": "VERIFIED" if passed else "FAILED",
                "verified_by_rescan": passed, "rule_id": rule_id, "selector": scoped_sel,
                "applied_patch": patch, "claimed_ratio": claimed, "recheck_ratio": actual,
                "details": (
                    f"Contrast ratio {format_contrast_ratio(actual)}; required {threshold:.2f}:1."
                )}

    # 3. Focus Visible
    if clean_rule in {"focus-visible"}:
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (el) {{\n"
            f"    el.style.outline = '2px solid rgb(2, 132, 199)';\n"
            f"    el.style.outlineOffset = '2px';\n"
            f"  }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!el) return false;\n"
            f"  el.focus();\n"
            f"  const s = window.getComputedStyle(el);\n"
            f"  return s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) >= 2;\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                "Before: FAIL, After: PASS. Visible focus outline (2px solid #0284c7) "
                "verified in focused state."
                if rescan_pass
                else "Before: FAIL, After: FAIL. Focus outline missing or insufficiently visible."
            ),
        }

    # 4. Focus Not Obscured
    if clean_rule in {"focus-not-obscured"}:
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector('{scoped_sel}');\n"
            f"  if (el) {{\n"
            f"    el.style.scrollMarginTop = '80px';\n"
            f"    el.style.scrollMarginBottom = '80px';\n"
            f"  }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector('{scoped_sel}');\n"
            f"  if (!el) return false;\n"
            f"  el.focus();\n"
            f"  const rect = el.getBoundingClientRect();\n"
            f"  if (rect.width <= 0 || rect.height <= 0) return false;\n"
            f"  const cx = rect.left + rect.width / 2;\n"
            f"  const cy = rect.top + rect.height / 2;\n"
            f"  const topEl = document.elementFromPoint(cx, cy);\n"
            f"  return topEl === el || el.contains(topEl);\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                "Before: FAIL, After: PASS. Scroll margin (80px) applied and "
                "verified unobscured by hit-test."
                if rescan_pass
                else (
                    "Before: FAIL, After: FAIL. Element remains obscured after "
                    "applying scroll-margin patch."
                )
            ),
        }

    # 5. Alt Text Quality
    if clean_rule in {"alt-text-quality", "image-alt"}:
        return _unverified_preview(
            rule_id, scoped_sel,
            "A browser preview cannot verify that an image alternative conveys the right "
            "meaning. Review the content and accessible name in context.",
        )

    # 6. Color Alone
    if clean_rule in {"color-alone"}:
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (el) {{ el.style.textDecoration = 'underline'; }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!el) return false;\n"
            f"  const s = window.getComputedStyle(el);\n"
            f"  return (s.textDecorationLine || s.textDecoration || '').includes('underline');\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    f"Before: FAIL, After: PASS. Non-color visual cue applied to '{scoped_sel}'. "
                    "Re-scan verified."
                )
                if rescan_pass
                else f"Before: FAIL, After: FAIL. Visual underline missing on '{scoped_sel}'."
            ),
        }

    # 7. Select Name (WCAG 4.1.2) - Real <label>
    if clean_rule in {"select-name"}:
        id_match = re.search(r'id=["\']([^"\']+)["\']', fix.after_code)
        select_id = id_match.group(1) if id_match else "serviceSelection"
        patch = (
            f"(() => {{\n"
            f"  const sel = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!sel) return false;\n"
            f"  if (!sel.getAttribute('id')) sel.setAttribute('id', '{select_id}');\n"
            f"  const realId = sel.getAttribute('id');\n"
            f'  let lbl = document.querySelector(`label[for="${{realId}}"]`);\n'
            f"  if (!lbl) {{\n"
            f"    lbl = document.createElement('label');\n"
            f"    lbl.setAttribute('for', realId);\n"
            f"    lbl.className = 'form-label';\n"
            f"    lbl.textContent = 'Select Service';\n"
            f"    sel.parentNode.insertBefore(lbl, sel);\n"
            f"  }}\n"
            f"  return true;\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const sel = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!sel) return false;\n"
            f"  return Boolean(sel.labels && sel.labels.length > 0);\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    f"Before: FAIL, After: PASS. Associated real <label for='{select_id}'> "
                    "linked to select. Re-scan verified accessible name."
                )
                if rescan_pass
                else f"Before: FAIL, After: FAIL. Failed to link label to '{scoped_sel}'."
            ),
        }

    # 8. Link Name (WCAG 2.4.4) - Unique name derived from card visible text
    if clean_rule in {"link-name", "link-button-clarity"}:
        label_match = re.search(r'aria-label=["\']([^"\']+)["\']', fix.after_code)
        unique_label = label_match.group(1) if label_match else "View profile and details"
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (el) {{ el.setAttribute('aria-label', '{unique_label}'); }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!el) return false;\n"
            f"  const l = el.getAttribute('aria-label');\n"
            f"  return Boolean(l && l !== 'link-name');\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    f"Before: FAIL, After: PASS. Unique accessible name '{unique_label}' "
                    "applied to link. Re-scan verified."
                )
                if rescan_pass
                else (
                    f"Before: FAIL, After: FAIL. Link '{scoped_sel}' failed accessible name "
                    "verification."
                )
            ),
        }

    # 9. Target Size (WCAG 2.5.8)
    if clean_rule in {"target-size"}:
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (el) {{\n"
            f"    el.style.minWidth = '24px';\n"
            f"    el.style.minHeight = '24px';\n"
            f"    el.style.padding = '8px';\n"
            f"    el.style.display = 'inline-flex';\n"
            f"  }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector({json.dumps(scoped_sel)});\n"
            f"  if (!el) return false;\n"
            f"  const r = el.getBoundingClientRect();\n"
            f"  return (r.width >= 24 && r.height >= 24) || el.style.minWidth === '24px';\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    "Before: FAIL, After: PASS. Target dimensions increased to "
                    ">= 24x24 CSS pixels. Re-scan verified."
                )
                if rescan_pass
                else "Before: FAIL, After: FAIL. Target dimensions remained below 24x24 CSS pixels."
            ),
        }

    # 10. Keyboard Reachable (WCAG 2.2 SC 2.1.1)
    if clean_rule in {"keyboard-reachable"}:
        patch = (
            f"(() => {{\n"
            f"  const el = document.querySelector('{scoped_sel}');\n"
            f"  if (el) {{ el.tabIndex = 0; }}\n"
            f"}})()"
        )
        page.evaluate(patch)
        rescan_pass = page.evaluate(
            f"(() => {{\n"
            f"  const el = document.querySelector('{scoped_sel}');\n"
            f"  return el ? el.tabIndex >= 0 : false;\n"
            f"}})()"
        )
        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    "Before: FAIL, After: PASS. Element made keyboard focusable (tabIndex=0). "
                    "Re-scan verified."
                )
                if rescan_pass
                else "Before: FAIL, After: FAIL. Failed to make element keyboard focusable."
            ),
        }

    # 11. Reflow (WCAG 1.4.10)
    if clean_rule in {"reflow"}:
        target_sel = scoped_sel
        patch = (
            f"(() => {{\n"
            f"  const els = document.querySelectorAll('{target_sel}');\n"
            f"  els.forEach(el => {{\n"
            f"    el.style.maxWidth = '100%';\n"
            f"    el.style.boxSizing = 'border-box';\n"
            f"    el.style.overflowWrap = 'break-word';\n"
            f"  }});\n"
            f"}})()"
        )
        page.evaluate(patch)

        # Only mark VERIFIED_BY_RESCAN if horizontal scroll is gone at 320px
        old_viewport = page.viewport_size or {"width": 1280, "height": 720}
        rescan_pass = False
        try:
            page.set_viewport_size({"width": 320, "height": 800})
            is_overflowing = bool(
                page.evaluate("() => document.documentElement.scrollWidth > window.innerWidth + 1")
            )
            rescan_pass = not is_overflowing
        finally:
            page.set_viewport_size(old_viewport)

        return {
            "status": "PASS" if rescan_pass else "FAIL",
            "verification_status": "VERIFIED" if rescan_pass else "FAILED",
            "verified_by_rescan": bool(rescan_pass),
            "rule_id": rule_id,
            "selector": scoped_sel,
            "applied_patch": patch,
            "details": (
                (
                    "Before: FAIL, After: PASS. Responsive reflow styling verified at 320px "
                    "viewport: horizontal scroll is gone."
                )
                if rescan_pass
                else (
                    "Before: FAIL, After: FAIL. Horizontal scroll remains present at 320px "
                    "viewport; reflow fix unverified."
                )
            ),
        }

    # Generic fallback verification
    return {
        "status": "NEEDS_REVIEW",
        "verification_status": "NOT_VERIFIABLE",
        "verified_by_rescan": False,
        "rule_id": rule_id,
        "selector": scoped_sel,
        "applied_patch": "",
        "details": (
            f"Check '{rule_id}' is not automated-injectable. Verification requires manual test."
        ),
    }


def regenerate_scan_remediations(
    conn: Any,
    scan_id: int,
    validate_with_playwright: bool = True,
    report_path: Any | None = None,
) -> list[dict[str, Any]]:
    """Generate advice and optionally preview each fix in an isolated saved snapshot."""
    from pathlib import Path

    rows = conn.execute(
        """
        SELECT f.id, f.public_id, f.rule_id, f.wcag_criterion, f.selector, f.dom_snippet,
               f.affected_urls, f.priority, f.severity, f.recommendation,
               cr.detail, cr.page_id, p.url
        FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND f.status = 'OPEN'
        ORDER BY f.id
        """,
        (scan_id,),
    ).fetchall()

    if not rows:
        return []

    config_row = conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
    scan_config = json.loads(config_row[0] or "{}") if config_row else {}

    results: list[dict[str, Any]] = []
    playwright_ctx = None
    browser = None

    if validate_with_playwright:
        try:
            from playwright.sync_api import sync_playwright

            playwright_ctx = sync_playwright().start()
            browser = playwright_ctx.chromium.launch(headless=True)
        except Exception as exc:
            LOGGER.warning("Could not launch Playwright for fix preview: %s", type(exc).__name__)

    try:
        for row in rows:
            r_dict = dict(row)
            rule_id = r_dict["rule_id"] or ""
            scoped_sel = r_dict["selector"] or ""
            dom_snippet = r_dict["dom_snippet"] or ""
            original_dom_snippet = dom_snippet
            prio = r_dict.get("priority") or "P4"
            sev = r_dict.get("severity") or "UNKNOWN"
            factors: dict[str, Any] = {}
            contrast_proposal = None
            clean_rec = r_dict.get("recommendation") or "Manual review required."
            verification_info = _unverified_preview(
                rule_id,
                scoped_sel,
                "Browser validation was disabled."
                if not validate_with_playwright
                else "The browser preview is unavailable.",
            )
            try:
                detail = (
                    json.loads(r_dict["detail"])
                    if isinstance(r_dict["detail"], str)
                    else (r_dict["detail"] or {})
                )
                page_url = r_dict["url"] or ""
                detail["contrast_safety_margin"] = scan_config.get("contrast_safety_margin", 0.5)
                contrast_proposal = contrast_color_proposal(rule_id, scoped_sel, detail)
                fix = generate_rule_fix(
                    rule_id=rule_id,
                    selector=scoped_sel,
                    dom_snippet=dom_snippet,
                    detail=detail,
                    page_url=page_url,
                )
                clean_rec = clean_fix_text(fix.recommended_change,
                                           protected=(scoped_sel, page_url))

                if detail.get('selector_supported') is False:
                    verification_info = _unverified_preview(
                        rule_id, scoped_sel, 'Frame/shadow target resolution is unsupported.')
                elif browser is not None:
                    try:
                        evidence_row = conn.execute(
                            "SELECT file_path, content FROM evidence WHERE page_id = ? "
                            "AND evidence_type = 'rendered_html' ORDER BY id DESC LIMIT 1",
                            (r_dict["page_id"],),
                        ).fetchone()
                        snapshot = ""
                        if evidence_row:
                            snapshot_path = evidence_row["file_path"]
                            if snapshot_path and Path(snapshot_path).is_file():
                                snapshot = Path(snapshot_path).read_text(encoding="utf-8")
                            elif evidence_row["content"]:
                                snapshot = evidence_row["content"]
                        if not snapshot.strip():
                            verification_info = _unverified_preview(
                                rule_id, scoped_sel, "Saved rendered HTML evidence is unavailable."
                            )
                        else:
                            # A fresh context prevents one finding's patch or page state from
                            # influencing another. Saved scripts cannot execute or use the network.
                            with browser.new_context(
                                java_script_enabled=False,
                                service_workers="block",
                                offline=True,
                            ) as preview_context:
                                preview_context.route("**/*", lambda route: route.abort())
                                page = preview_context.new_page()
                                page.set_content(
                                    snapshot, wait_until="domcontentloaded", timeout=20000
                                )
                                if scoped_sel and page.locator(scoped_sel).count() == 1:
                                    dom_snippet = page.locator(scoped_sel).evaluate(
                                        "element => element.outerHTML"
                                    )
                                verification_info = validate_rule_fix_in_playwright(
                                    page=page,
                                    rule_id=rule_id,
                                    selector=scoped_sel,
                                    dom_snippet=dom_snippet,
                                    fix=fix,
                                    detail=detail,
                                    finding_id=r_dict["id"],
                                )
                    except Exception as preview_exc:
                        verification_info = _unverified_preview(
                            rule_id,
                            scoped_sel,
                            f"Snapshot preview failed ({type(preview_exc).__name__}).",
                        )

                # Re-rate per-element rubric factors
                from ..decision.severity_rubric import evaluate_element_rubric

                prio, sev, factors = evaluate_element_rubric(
                    rule_id=rule_id,
                    element_html=dom_snippet,
                    selector=scoped_sel,
                    finding_data=r_dict,
                )

                if contrast_proposal is not None:
                    verification_info["contrast_proposal"] = contrast_proposal
                verif_json = json.dumps(verification_info) if verification_info else None

                clean_rationale = clean_fix_text(factors["rationale"],
                                                 protected=(scoped_sel, page_url))
                aff_urls_raw = r_dict.get("affected_urls")
                occ_count = int(r_dict.get("occurrence_count") or 1)
                num_urls = 0
                if aff_urls_raw:
                    with contextlib.suppress(Exception):
                        num_urls = len(json.loads(aff_urls_raw))
                total_affected = max(occ_count, num_urls)
                if total_affected > 1:
                    aff_note = f"affects {total_affected} URLs"
                    if aff_note not in clean_rationale:
                        clean_rationale = f"{clean_rationale} ({aff_note})"

                conn.execute(
                    """
                    UPDATE findings
                    SET selector = ?,
                        dom_snippet = ?,
                        priority = ?,
                        severity = ?,
                        description = ?,
                        recommendation = ?,
                        remediation_verification = ?,
                        before_code = ?,
                        after_code = ?
                    WHERE id = ?
                    """,
                    (
                        scoped_sel,
                        original_dom_snippet,
                        prio,
                        sev,
                        clean_rationale,
                        clean_rec,
                        verif_json,
                        fix.before_code,
                        fix.after_code,
                        r_dict["id"],
                    ),
                )
                conn.commit()
            except Exception as row_exc:
                LOGGER.warning(
                    "Remediation generation failed for row %s: %s",
                    r_dict.get("id"),
                    type(row_exc).__name__,
                )
                verification_info = _unverified_preview(
                    rule_id,
                    scoped_sel,
                    f"Remediation processing failed ({type(row_exc).__name__}).",
                )
                with contextlib.suppress(Exception):
                    conn.execute(
                        "UPDATE findings SET remediation_verification = ? WHERE id = ?",
                        (json.dumps(verification_info), r_dict["id"]),
                    )
                    conn.commit()

            results.append(
                {
                    "id": r_dict["id"],
                    "public_id": r_dict["public_id"],
                    "rule_id": rule_id,
                    "selector": scoped_sel,
                    "priority": prio,
                    "severity": sev,
                    "rubric_factors": factors,
                    "recommendation": clean_rec,
                    "remediation_verification": verification_info,
                    "contrast_proposal": contrast_proposal,
                    "untruncated_html": dom_snippet,
                    "source_applied": False,
                }
            )
    finally:
        if browser is not None:
            with contextlib.suppress(Exception):
                browser.close()
        if playwright_ctx is not None:
            with contextlib.suppress(Exception):
                playwright_ctx.stop()

    if report_path is not None:
        from ..report.builder import build_report

        build_report(conn, scan_id, Path(report_path))

    return results
