"""Decorative vs Content classifier for low-contrast text elements.

Under WCAG 2.2 SC 1.4.3, text that is purely decorative or part of an inactive
user interface component has no minimum contrast requirement. Purely decorative
text must be hidden from assistive technology and should not be a semantic heading.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_lib
import json
import logging
import re
import sqlite3
from typing import Any

from ..evidence.image import is_sufficient_image_crop
from ..evidence.packet import compute_image_cache_key, compute_image_context_hash
from .cache_context import canonical_evidence
from .call_wrapper import AICallBudgetExceeded, AICallWrapper
from .schemas import (
    DecorativeVsContentDecision,
    ImageAnalysisVerdict,
    ImagePurposeDecision,
)
from .telemetry import blocked, failure

LOGGER = logging.getLogger(__name__)


def _compute_image_bytes_sha256(crop_b64: str) -> str:
    """Return SHA-256 hex digest of decoded image bytes for exact pixel deduplication."""
    clean = re.sub(r"^data:image/[^;]+;base64,", "", (crop_b64 or "").strip())
    try:
        raw = base64.b64decode(clean, validate=False)
        if raw:
            return hashlib.sha256(raw).hexdigest()
    except Exception:
        pass
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()

IMAGE_TRIAGE_PROMPT_VERSION = "image-triage-v4.0"

DECORATIVE_PROMPT_TEMPLATE = """Failing contrast element:
- HTML: {html}
- Computed Foreground: {fg_color}
- Computed Background: {bg_color}
- Context/Role: {context}

Decide: is this text (a) real content users must read, (b) purely decorative
(e.g. watermark/background lettering, aria-hidden, no information), or
(c) unclear. Purely decorative text is exempt from 1.4.3 but should be
hidden from assistive tech (aria-hidden) and not be a heading.

Return ONLY JSON matching the schema."""

IMAGE_PURPOSE_PROMPT_TEMPLATE = """Rule: {rule_id}
Evidence metadata:
{evidence_metadata}

Element Markup:
{html}

Layout Context:
{context}

Analyze the supplied image pixels together with its markup and surrounding context. Classify:
- "decorative": purely ornamental graphic adding no information or function.
- "informative": conveys information, is a brand logo (exempt from 1.4.5), or includes text.
- "functional": image/icon inside a link or button (e.g. LinkedIn icon) acting as its label.
- "text": visible non-logo text is embedded in the image pixels.
- "needs_human": purpose is unclear from the supplied evidence.
Do not infer purpose from dimensions, filenames, CSS classes, or generic visual description alone.

Return ONLY JSON matching the schema."""


def is_unnamed_image_control(
    html: str,
    *,
    role: str = "",
    parent_accessible_name: str = "",
    ancestor_chain: list[str] | tuple[str, ...] = (),
) -> bool:
    """Return whether an empty-alt image is inside an unnamed link or button.

    The parent name and ancestor chain come from the captured DOM evidence. If the
    parent markup is present, its labels and visible text are checked directly too.
    """
    image_match = re.search(r"<img\b([^>]*)>", html, re.IGNORECASE | re.DOTALL)
    if image_match is None:
        return False
    image_attrs = _parse_html_attributes(image_match.group(1))
    if image_attrs.get("alt", "").strip():
        return False

    controls = re.findall(r"<(a|button)\b([^>]*)>(.*?)</\1\s*>", html, re.IGNORECASE | re.DOTALL)
    control_from_chain = any(
        re.match(r"^\s*(?:a|button)(?:\b|[#.\[:])", str(item), re.IGNORECASE)
        for item in ancestor_chain
    )
    if role.lower() not in {"link", "button"} and not controls and not control_from_chain:
        return False

    if parent_accessible_name.strip():
        return False

    for _tag, raw_attrs, inner_html in controls:
        attrs = _parse_html_attributes(raw_attrs)
        if any(attrs.get(name, "").strip() for name in ("aria-label", "aria-labelledby", "title")):
            return False
        visible_text = re.sub(r"<[^>]+>", " ", inner_html)
        visible_text = html_lib.unescape(visible_text).strip()
        if visible_text:
            return False

    # The computed parent name includes text and native title/ARIA labels. The
    # chain identifies its interactive ancestor when only img.outerHTML was saved.
    return bool(controls or control_from_chain or role.lower() in {"link", "button"})


def _parse_html_attributes(raw_attrs: str) -> dict[str, str]:
    """Parse simple quoted or unquoted attributes from a captured element snippet."""
    return {
        match.group(1).lower(): html_lib.unescape(
            match.group(2) or match.group(3) or match.group(4) or ""
        )
        for match in re.finditer(r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", raw_attrs)
    }


def is_auto_decorative_image(
    html: str = "",
    width: float | int | None = None,
    height: float | int | None = None,
    is_hidden: bool = False,
    computed_styles: dict[str, Any] | None = None,
    packet: Any | None = None,
) -> tuple[bool, str]:
    """Deterministically check if an image is explicitly marked decorative or hidden.

    Under WCAG 2.2 SC 1.1.1, do NOT infer decorative status from dimensions,
    CSS classes, filename alone, or abstract appearance. Only elements with
    explicit presentation semantics (role='presentation'/'none', aria-hidden='true')
    or objectively hidden elements are auto-classified.
    """
    if packet is not None:
        html = html or getattr(packet, "target_html", "")
        comp = getattr(packet, "computed", None)
        if comp is not None and isinstance(comp, dict):
            computed_styles = computed_styles or comp
        elif comp is not None:
            computed_styles = computed_styles or getattr(comp, "__dict__", {})

        parent_name = str(
            getattr(comp, "parent_link_button_name", "")
            or getattr(comp, "accessible_name", "")
            or ""
        )
        if is_unnamed_image_control(
            html,
            role=str(getattr(comp, "role", "")),
            parent_accessible_name=parent_name,
            ancestor_chain=getattr(packet, "ancestor_chain", ()),
        ):
            return False, (
                "Image is the only content of an unnamed link or button; keep the finding open "
                "for an accessible functional name."
            )

    # Dimensions alone do not establish an image's purpose.

    if is_hidden:
        return True, "Auto-marked decorative: element is hidden from display."

    # Check HTML attributes and inline styles for explicit presentational/hidden semantics
    if html:
        lower_html = html.lower()
        if re.search(r"aria-hidden=['\"]true['\"]", lower_html):
            return True, "Auto-marked decorative: element has aria-hidden='true'."
        if re.search(r"role=['\"](?:presentation|none)['\"]", lower_html):
            return True, "Auto-marked decorative: element has role='presentation' or 'none'."
        if " hidden" in lower_html or "hidden=" in lower_html:
            return True, "Auto-marked decorative: element has hidden attribute."

        # Check inline display: none / visibility: hidden / opacity: 0
        if re.search(r"display\s*:\s*none", lower_html):
            return True, "Auto-marked decorative: display is none."
        if re.search(r"visibility\s*:\s*hidden", lower_html):
            return True, "Auto-marked decorative: visibility is hidden."
        if re.search(r"opacity\s*:\s*0(?:\.0+)?(?:;|\"|')", lower_html):
            return True, "Auto-marked decorative: opacity is 0."

    # Check computed styles dictionary if available
    if computed_styles:
        disp = str(computed_styles.get("display", "")).lower()
        vis = str(computed_styles.get("visibility", "")).lower()
        op = str(computed_styles.get("opacity", "")).strip()
        if disp == "none" or vis == "hidden" or op == "0":
            return True, "Auto-marked decorative: computed styles hide element."

    return False, ""


def configured_vision_model(caller: AICallWrapper | None) -> str | None:
    """Return a configured image-capable model, if the caller can route image input."""
    config = getattr(caller, "config", None) if caller is not None else None
    if not config:
        return None
    if getattr(config, "use_hosted_vision", False) and getattr(config, "hosted_vision_model", None):
        return str(config.hosted_vision_model)
    model = getattr(config, "vision_model", None)
    return str(model) if model else None


def classify_image_purpose(
    caller: AICallWrapper,
    html: str,
    crop_b64: str | None = None,
    rule_id: str = "alt-text-quality",
    context: str = "",
    evidence_metadata: dict[str, Any] | None = None,
) -> ImagePurposeDecision:
    """Classify an image crop and element HTML as decorative, informative, or needs_human."""
    if not getattr(caller, "rule_enabled", lambda rule: True)(rule_id):
        return ImagePurposeDecision(
            classification="needs_human", confidence=None, support_level="NONE",
            reason="AI is not enabled for this rule; retain deterministic review.",
            **blocked(caller, "rule_not_enabled", "classify_image_purpose"),
        )
    if not is_sufficient_image_crop(crop_b64):
        return ImagePurposeDecision(
            classification="needs_human",
            confidence=None,
            support_level="NONE",
            reason=(
                "Visual assessment was unavailable: no pixels captured. "
                "No sufficient image crop (visual classification requires captured image "
                "pixels at or above 16x16 pixels)."
            ),
            suggested_alt=None,
            **blocked(caller, "missing_pixels", "classify_image_purpose"),
        )

    metadata = evidence_metadata or {}
    computed = metadata.get("computed") or {}
    parent_name = str(
        metadata.get("parent_accessible_name") or computed.get("parent_link_button_name")
        or computed.get("accessible_name") or ""
    )
    functional_control = is_unnamed_image_control(
        html,
        role=str(computed.get("role") or ""),
        parent_accessible_name=parent_name,
        ancestor_chain=metadata.get("ancestor_chain") or (),
    )
    if functional_control:
        return ImagePurposeDecision(
            classification="functional",
            confidence=None,
            support_level="MEDIUM",
            reason=(
                "DOM evidence shows an empty-alt image is the only content of an unnamed "
                "link or button; its functional accessible name is unresolved."
            ),
            suggested_alt=None,
        )

    target_vision_model = configured_vision_model(caller)
    if not target_vision_model:
        return ImagePurposeDecision(
            classification="needs_human",
            confidence=None,
            support_level="NONE",
            reason=(
                "Visual assessment unavailable: requires manual verification of image content "
                "and surrounding context."
            ),
            suggested_alt=None,
            **blocked(caller, "vision_model_not_configured", "classify_image_purpose"),
        )

    context_values = (
        metadata.get("surrounding_text"),
        metadata.get("parent_text"),
        metadata.get("parent_accessible_name"),
        metadata.get("heading_text"),
        metadata.get("alt"),
        computed.get("aria_label"),
        metadata.get("page_url"),
        context,
    )
    if not any(str(v or "").strip() for v in context_values):
        return ImagePurposeDecision(
            classification="needs_human",
            confidence=None,
            support_level="NONE",
            reason=(
                "Visual assessment unavailable: surrounding text, link, heading, or component "
                "context was not captured. Manually verify image purpose in context."
            ),
            suggested_alt=None,
            **blocked(caller, "missing_context", "classify_image_purpose"),
        )

    # Compute SHA-256 pixel hash and context hash for cross-scan SQLite cache
    img_sha = _compute_image_bytes_sha256(crop_b64)
    alt_text = str(metadata.get("alt") or "")
    aria_label = str(metadata.get("aria_label") or computed.get("aria_label") or "")
    nearest_heading = str(metadata.get("heading_text") or computed.get("nearest_heading") or "")
    role_context = (
        "presentation"
        if re.search(r"\brole\s*=\s*['\"](?:presentation|none)['\"]", html, re.I)
        else "content"
    )
    link_parent = f"{parent_name or computed.get('link_parent') or ''}|{role_context}"
    surrounding_text = str(metadata.get("surrounding_text") or context or "")
    if not surrounding_text.strip():
        parts = []
        if nearest_heading:
            parts.append(f"Heading: {nearest_heading}")
        if link_parent:
            parts.append(f"Link: {link_parent}")
        surrounding_text = " | ".join(parts)[:200]

    inside_ctrl_flag = bool(
        metadata.get("isInsideControl")
        or any(tag in ("a", "button") for tag in (metadata.get("ancestorChain") or []))
    )
    ctx_hash = compute_image_context_hash(
        alt_text=alt_text,
        aria_label=aria_label,
        nearest_heading=nearest_heading,
        link_parent=f"{link_parent}|ctrl={inside_ctrl_flag}",
        surrounding_text=surrounding_text,
    )
    cache_key = compute_image_cache_key(
        model=target_vision_model,
        prompt_version=IMAGE_TRIAGE_PROMPT_VERSION,
        phash=img_sha,
        context_hash=f"semantic-context-v2:{ctx_hash}",
        task_type="image-text" if rule_id == "images-of-text" else "image-purpose",
    )

    clean_html = re.sub(r"\s+data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]", "", html)
    # N9(a): do not leak current alt text into the vision prompt.
    prompt_html = re.sub(
        r"\s+alt=(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", "", clean_html, flags=re.IGNORECASE
    )
    prompt_evidence = canonical_evidence(evidence_metadata or {})
    if isinstance(prompt_evidence, dict):
        prompt_evidence.pop("alt", None)
        prompt_evidence.pop("alt_text", None)
        # Keep only compact scalar metadata so prompt never exceeds ai_max_input_characters
        compact_ev = {
            k: (v[:160] if isinstance(v, str) else v)
            for k, v in prompt_evidence.items()
            if k in {
                "wcag_criterion", "rule_id", "isInsideControl", "ancestorChain", "computed",
                "heading_text", "parent_accessible_name", "component_purpose",
            }
        }
    else:
        compact_ev = {}
    ev_json = json.dumps(compact_ev, sort_keys=True)[:800]
    user_text = IMAGE_PURPOSE_PROMPT_TEMPLATE.format(
        rule_id=rule_id,
        evidence_metadata=ev_json,
        html=prompt_html[:400],
        context=(surrounding_text[:250] if surrounding_text else "Context was not captured"),
    )

    system_instruction = (
        "You are an accessibility auditor evaluating web images under WCAG 2.2 SC 1.1.1 "
        "(Non-text Content) and SC 1.4.5 (Images of Text). "
        "Analyze the provided image crop and element markup. "
        "Classify as decorative, informative, functional, contains_text, or unknown. "
        "Use image pixels to identify embedded text, and markup/context for functional purpose. "
        "Do not infer purpose from dimensions, filename, or generic visual description alone. "
        "Use unknown when context is insufficient. State concrete visual and contextual evidence. "
        "Never overstate confidence."
    )

    try:
        call_res = caller.ask(
            system=system_instruction,
            user_text=user_text,
            image_b64=crop_b64,
            schema_cls=ImageAnalysisVerdict,
            prompt_version=IMAGE_TRIAGE_PROMPT_VERSION,
            task_name="classify_image_purpose",
            cache_key_override=cache_key,
        )
        verdict_data: ImageAnalysisVerdict = call_res.data
    except AICallBudgetExceeded:
        raise
    except Exception as exc:
        LOGGER.warning(
            "Image classification failed after retry: %s; falling back to needs_human", exc
        )
        failure_info = failure(caller, exc)
        error_detail = failure_info["ai_error"]
        return ImagePurposeDecision(
            classification="needs_human",
            confidence=None,
            support_level="NONE",
            reason=(f"AI visual assessment unavailable after retry: {error_detail['type']}: "
                    f"{error_detail['reason']}. Retain for review."),
            suggested_alt=None,
            uses_visible_evidence=False,
            **failure_info,
        )
    v_raw = getattr(verdict_data, "verdict", None) or getattr(
        verdict_data, "classification", "unknown"
    )
    if v_raw == "decorative":
        classification = "decorative"
    elif v_raw == "informative":
        classification = "informative"
    elif v_raw == "functional":
        classification = "functional"
    elif v_raw in ("contains_text", "text", "image_of_text"):
        classification = "contains_text"
    else:
        classification = "needs_human"

    # N9(b): deterministic override — image inside link/button is always functional.
    inside_control = bool(
        metadata.get("isInsideControl")
        or any(tag in ("a", "button") for tag in (metadata.get("ancestorChain") or []))
    )
    if inside_control and classification in ("decorative", "informative"):
        classification = "functional"

    # Record evidence support without inventing a statistical confidence value.
    deterministic_decorative, _ = is_auto_decorative_image(html=html, packet=None)
    agrees = (classification == "decorative" and deterministic_decorative) or (
        classification == "functional" and (parent_name or metadata.get("isInsideControl"))
    )

    explicit_model_conf = getattr(call_res.data, "confidence", None)

    if classification == "needs_human":
        support_level = "NONE"
        effective_conf = None
    else:
        effective_conf = (
            float(explicit_model_conf)
            if explicit_model_conf is not None and explicit_model_conf < 1 else None
        )
        support_level = "MEDIUM" if (
            agrees or (effective_conf is not None and effective_conf >= 0.85)
        ) else "LOW"

    # Defense in depth: never let an image-purpose response erase a functional control.
    functional_after_call = is_unnamed_image_control(
        html,
        role=str(computed.get("role") or ""),
        parent_accessible_name=parent_name,
        ancestor_chain=metadata.get("ancestor_chain") or (),
    )
    if functional_after_call and classification == "decorative":
        return ImagePurposeDecision(
            classification="functional",
            confidence=None,
            support_level="MEDIUM",
            reason=(
                "AI suggested decorative, but DOM evidence shows this empty-alt image is the "
                "only content of an unnamed link or button. Keep the finding open."
            ),
            suggested_alt=None,
        )

    return ImagePurposeDecision(
        classification=classification,
        confidence=effective_conf,
        model_reported_confidence=explicit_model_conf,
        support_level=support_level,
        reason=verdict_data.reason or "Visual assessment completed",
        suggested_alt=verdict_data.suggested_alt,
        uses_visible_evidence=verdict_data.uses_visible_evidence,
        ai_status="CACHED" if call_res.cached else "COMPLETED",
    )


def classify_review_queue_images(
    conn: sqlite3.Connection,
    scan_id: int,
    caller: AICallWrapper | None = None,
) -> dict[str, int]:
    """Scan the manual review queue in check_results for empty-alt and images-of-text items.

    1. Auto-marks only explicitly hidden or presentational images without LLM calls.
    2. Uses the vision model to classify remaining items from crops into
       decorative / informative / needs_human.
    3. Distinguishes deterministic classifications from model-generated advisories.
    """
    rows = conn.execute(
        """
        SELECT cr.id, cr.rule_id, cr.criterion, cr.detail, cr.result, cr.confidence, p.url
        FROM check_results cr
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ?
          AND cr.result IN ('NEEDS_REVIEW', 'INCONCLUSIVE')
          AND cr.rule_id IN ('alt-text-quality', 'images-of-text', 'image-alt')
        """,
        (scan_id,),
    ).fetchall()

    queued_images_count = len(rows)
    auto_decorative_count = 0
    vision_classified_count = 0
    needs_human_count = 0
    budget_reached_count = 0

    # Group 1: Items to evaluate with vision model grouped by semantic signature
    vision_groups: dict[str, list[tuple[int, str, dict[str, Any], str, str]]] = {}
    visual_hashes: set[str] = set()

    for row in rows:
        cr_id = row[0]
        rule_id = row[1]
        detail_raw = row[3]

        detail: dict[str, Any] = {}
        if detail_raw:
            try:
                detail = json.loads(detail_raw)
            except Exception:
                detail = {}

        detail.setdefault("page_url", row[6] if len(row) > 6 else "")

        html = str(detail.get("html") or detail.get("dom_snippet") or "")
        crop_b64 = detail.get("screenshot_crop_b64")

        # Preserve actual alt, src, parent name, and context
        if "alt" not in detail:
            alt_match = re.search(r'alt=["\']([^"\']*)["\']', html)
            if alt_match:
                detail["alt"] = alt_match.group(1)
        if "src" not in detail:
            src_match = re.search(r'src=["\']([^"\']*)["\']', html)
            if src_match:
                detail["src"] = src_match.group(1)
        detail.setdefault("image_url", detail.get("src") or "")
        detail.setdefault(
            "dimensions",
            {"width": detail.get("width"), "height": detail.get("height")},
        )
        if not detail.get("stable_locator"):
            locator_match = re.search(r'data-a11y-findex=["\']([^"\']+)["\']', html)
            id_match = re.search(r'id=["\']([^"\']+)["\']', html)
            detail["stable_locator"] = (
                str(detail.get("selector") or detail.get("locator") or "")
                or (f"#{id_match.group(1)}" if id_match else "")
                or (
                    f'[data-a11y-findex="{locator_match.group(1)}"]'
                    if locator_match
                    else "unavailable"
                )
            )
        if "parent_accessible_name" not in detail and detail.get("parent_text"):
            detail["parent_accessible_name"] = detail["parent_text"]

        # Ensure surrounding_text has fallback context if empty
        if not str(detail.get("surrounding_text") or "").strip():
            ctx_candidates = []
            if detail.get("alt"):
                ctx_candidates.append(f"alt='{detail['alt']}'")
            if detail.get("heading_text"):
                ctx_candidates.append(f"Heading: {detail['heading_text']}")
            if detail.get("parent_accessible_name"):
                ctx_candidates.append(f"Parent: {detail['parent_accessible_name']}")
            if detail.get("component_purpose"):
                ctx_candidates.append(f"Container: {detail['component_purpose']}")
            if detail.get("page_url"):
                ctx_candidates.append(f"Page: {detail['page_url']}")
            if ctx_candidates:
                detail["surrounding_text"] = " | ".join(ctx_candidates)[:200]

        context_values = (
            detail.get("parent_accessible_name"),
            detail.get("alt"),
            detail.get("aria_label"),
            detail.get("surrounding_text"),
            detail.get("heading_text"),
            detail.get("title"),
        )
        context_available = any(str(value or "").strip() for value in context_values)

        functional_control = is_unnamed_image_control(
            html,
            role=str(detail.get("role") or ""),
            parent_accessible_name=str(detail.get("parent_accessible_name") or ""),
            ancestor_chain=detail.get("ancestor_chain") or (),
        )
        if functional_control:
            needs_human_count += 1
            detail["is_ai_draft"] = False
            detail["label"] = "code-rule"
            detail["source"] = "code-rule"
            detail["ai_status"] = "NOT_ATTEMPTED"
            detail["ai_classification"] = "functional"
            detail["ai_reason"] = (
                "Empty-alt image is the only content of an unnamed link or button; keep the "
                "finding open and provide an accessible name for the control."
            )
            detail["human_check"] = (
                "Give this exact link or button an accessible name that describes its action."
            )
            conn.execute(
                "UPDATE check_results SET result = 'NEEDS_REVIEW', detail = ? WHERE id = ?",
                (json.dumps(detail), cr_id),
            )
            continue

        # 1. Deterministic check for explicitly hidden or presentational images
        is_auto, reason = is_auto_decorative_image(
            html=html,
            width=detail.get("width"),
            height=detail.get("height"),
            is_hidden=detail.get("isHidden", False),
        )

        # Skip images-of-text on decorative SVGs, tiny icons (< 24px), aria-hidden, or alt=""
        w_val = float(detail.get("width") or 0)
        h_val = float(detail.get("height") or 0)
        if rule_id == "images-of-text":
            is_tiny = (0 < w_val < 24) or (0 < h_val < 24)
            is_svg_dec = "<svg" in html.lower() and (
                'aria-hidden="true"' in html.lower()
                or "aria-hidden='true'" in html.lower()
                or 'role="presentation"' in html.lower()
                or 'role="none"' in html.lower()
            )
            has_empty_alt = bool(re.search(r'\balt\s*=\s*(?:""|\'\')', html, re.I))
            if is_tiny or is_svg_dec or has_empty_alt:
                conn.execute(
                    "UPDATE check_results SET result = 'NOT_APPLICABLE', detail = ? WHERE id = ?",
                    (json.dumps(detail), cr_id),
                )
                continue
        elif not is_auto and (
            detail.get("isAutoDecorative")
            or detail.get("capture_method")
            in {"hidden_element", "tiny_or_hidden_element", "blank_placeholder"}
        ):
            is_auto = True
            reason = (
                "Auto-marked decorative: spacer/divider (<=2px), blank placeholder, "
                "or hidden element."
            )

        if is_auto:
            auto_decorative_count += 1
            detail["is_auto_decorative"] = True
            detail["source"] = "code-rule"
            detail["ai_status"] = "NOT_ATTEMPTED"
            detail["ai_classification"] = "decorative"
            detail["ai_reason"] = reason
            detail["is_ai_draft"] = False
            detail["label"] = "code-rule"
            detail["support_level"] = "MEDIUM"

            conn.execute(
                """
                UPDATE check_results
                SET result = 'NEEDS_REVIEW', confidence = NULL, detail = ?
                WHERE id = ?
                """,
                (json.dumps(detail), cr_id),
            )
            continue

        if (
            caller is not None
            and is_sufficient_image_crop(crop_b64)
            and configured_vision_model(caller)
            and context_available
            and getattr(caller, "rule_enabled", lambda rule: True)(rule_id)
        ):
            img_sha = _compute_image_bytes_sha256(crop_b64)
            visual_hashes.add(img_sha)
            # Reuse only equivalent pixels with the same alt text, task, and semantic context.
            semantic_variant = (
                "presentation"
                if re.search(r"\brole\s*=\s*['\"](?:presentation|none)['\"]", html, re.I)
                else "content"
            )
            task_type = (
                "image-text"
                if rule_id in {"images-of-text", "image-of-text"}
                else "image-purpose"
            )
            norm_alt = " ".join(str(detail.get("alt") or "").strip().lower().split())
            context_hash = compute_image_context_hash(
                alt_text=norm_alt,
                aria_label=str(detail.get("aria_label") or ""),
                nearest_heading=str(detail.get("heading_text") or ""),
                link_parent=str(detail.get("parent_accessible_name") or ""),
                surrounding_text=str(detail.get("surrounding_text") or ""),
            )
            role = str(detail.get("role") or "")
            role_or_context = f"{semantic_variant}|{role}|{task_type}|{context_hash}"
            # Group only the same page's equivalent source evidence. Distinct
            # pages keep their own classifier invocation and evidence association;
            # the provider cache may still reuse identical submitted inputs.
            semantic_evidence = canonical_evidence({
                "html": html,
                **{key: detail.get(key) for key in (
                    "page_url", "image_url", "alt", "dimensions", "stable_locator",
                    "component_purpose", "heading_text", "surrounding_text",
                    "parent_accessible_name", "parent_text", "aria_label", "role",
                    "isInsideControl", "ancestorChain", "computed",
                )},
            })
            semantic_hash = hashlib.sha256(json.dumps(
                semantic_evidence, sort_keys=True, ensure_ascii=False,
            ).encode()).hexdigest()
            sig = f"{img_sha}|{norm_alt}|{role_or_context}|{rule_id}|{semantic_hash}"
            vision_groups.setdefault(sig, []).append((cr_id, rule_id, detail, html, crop_b64))
        else:
            # Explicit report when vision model or crop is unavailable
            needs_human_count += 1
            has_pixels = bool(is_sufficient_image_crop(crop_b64))
            detail["pixels_captured"] = has_pixels
            if not has_pixels:
                unavailable_reason = (
                    detail.get("capture_failure_reason")
                    or "No valid image crop: no pixels captured."
                )
                detail["capture_failure_reason"] = unavailable_reason
            else:
                unavailable_reason = (
                    "Visual assessment requires manual verification of image content "
                    "and surrounding context."
                )
            detail["ai_classification"] = "needs_human"
            detail["support_level"] = "NONE"
            detail["visual_assessment"] = (
                f"Visual assessment was unavailable: {unavailable_reason}"
            )
            detail["ai_reason"] = unavailable_reason
            detail["is_ai_draft"] = False
            detail["label"] = "Evidence preflight"
            detail["ai_status"] = "BLOCKED" if caller is not None else "NOT_ATTEMPTED"
            detail["ai_error"] = None
            if caller is not None:
                reason = ("missing_pixels" if not has_pixels else
                          "rule_not_enabled" if not caller.rule_enabled(rule_id) else
                          "vision_model_not_configured" if not configured_vision_model(caller) else
                          "missing_context")
                blocked(caller, reason, "classify_review_queue_images")
            if not has_pixels:
                detail["reason_undecided"] = (
                    f"Visual assessment unavailable: {unavailable_reason}. "
                    "Verify image purpose manually."
                )
            else:
                detail["reason_undecided"] = (
                    "Image lacks an accessible name or decorative role; "
                    "verify whether it conveys information or is purely decorative."
                )
            detail["human_check"] = (
                "Inspect image in browser context to determine if decorative or informative."
            )
            conn.execute(
                """
                UPDATE check_results
                SET result = 'NEEDS_REVIEW', confidence = NULL, detail = ?
                WHERE id = ?
                """,
                (json.dumps(detail), cr_id),
            )
            continue

    # 2. Vision model classification for grouped components (most repeated first; stop on budget)
    sorted_groups = sorted(vision_groups.items(), key=lambda kv: -len(kv[1]))

    def _mark_remaining_budget_reached(
        remaining_groups: list[tuple[str, list[tuple[int, str, dict[str, Any], str, str | None]]]],
        reason_text: str,
    ) -> None:
        nonlocal needs_human_count, budget_reached_count
        total_marked = 0
        for _rem_sig, rem_items in remaining_groups:
            for cr_id, _r_id, det, _h, _crop in rem_items:
                needs_human_count += 1
                budget_reached_count += 1
                total_marked += 1
                det["is_ai_draft"] = False
                det["label"] = "AI unavailable"
                det["ai_classification"] = "needs_human"
                det["support_level"] = "NONE"
                det["ai_status"] = "BLOCKED"
                det["ai_block_reason"] = "budget_reached"
                det["ai_error"] = reason_text
                det["ai_reason"] = f"needs_human (budget_reached): {reason_text}"
                det["visual_assessment"] = reason_text
                det["human_check"] = (
                    "Inspect image in browser to determine if decorative or informative."
                )
                conn.execute(
                    "UPDATE check_results SET result = 'NEEDS_REVIEW', detail = ? WHERE id = ?",
                    (json.dumps(det), cr_id),
                )
        LOGGER.info(
            "Image triage budget reached (%s); marked %d remaining image(s) as needs_human.",
            reason_text,
            total_marked,
        )

    for idx, (_sig, items) in enumerate(sorted_groups):
        sample_cr_id, sample_rule_id, _sample_detail, sample_html, sample_crop_b64 = items[0]
        try:
            # AICallWrapper checks persistent cache before enforcing inference
            # limits. A queue-level precheck would discard valid cached evidence.
            sample_detail = items[0][2]
            context = " ".join(
                str(sample_detail.get(key) or "")
                for key in (
                    "surrounding_text",
                    "parent_text",
                    "parent_accessible_name",
                    "heading_text",
                )
            )
            decision = classify_image_purpose(
                caller=caller,
                html=sample_html,
                crop_b64=sample_crop_b64,
                rule_id=sample_rule_id,
                context=context,
                evidence_metadata={
                    key: sample_detail.get(key)
                    for key in (
                        "page_url",
                        "image_url",
                        "alt",
                        "dimensions",
                        "stable_locator",
                        "component_purpose",
                        "heading_text",
                        "surrounding_text",
                        "parent_accessible_name",
                        "aria_label",
                        "computed",
                        "isInsideControl",
                        "ancestorChain",
                    )
                    if sample_detail.get(key) is not None
                },
            )
            supported = (
                decision.classification != "needs_human" and decision.uses_visible_evidence
                and decision.confidence != 0
            )
            if len(items) > 1 and caller is not None and supported:
                caller.grouped_reuse_count = (
                    getattr(caller, "grouped_reuse_count", 0) + len(items) - 1
                )
            conf_val = decision.confidence
            for cr_id, _r_id, det, _h, _crop in items:
                if supported:
                    vision_classified_count += 1
                else:
                    needs_human_count += 1
                functional_control = is_unnamed_image_control(
                    _h,
                    role=str(det.get("role") or ""),
                    parent_accessible_name=str(det.get("parent_accessible_name") or ""),
                    ancestor_chain=det.get("ancestor_chain") or (),
                )
                raw_cls = decision.classification
                if raw_cls in ("text", "image_of_text"):
                    raw_cls = "contains_text"
                classification = (
                    "functional" if functional_control else raw_cls if supported else "needs_human"
                )
                det["is_ai_draft"] = supported
                det["label"] = "AI-suggested" if supported else "AI unavailable"
                det["ai_classification"] = classification
                det["support_level"] = decision.support_level
                det["pixels_captured"] = True
                det["capture_method"] = det.get("capture_method") or "element_capture"
                det["capture_failure_reason"] = ""
                det["requires_human_accept"] = True
                det["visual_assessment"] = (
                    f"Visual assessment conducted by "
                    f"{configured_vision_model(caller) or 'vision model'}: {classification} "
                    f"(support: {decision.support_level})."
                    if supported
                    else decision.reason
                )
                det["ai_reason"] = (
                    (
                        "AI suggested decorative, but this empty-alt image is the only content "
                        "of an unnamed link or button. Keep the finding open."
                    )
                    if functional_control and decision.classification == "decorative"
                    else decision.reason
                    if supported
                    else "Visual assessment inconclusive: needs human review."
                )
                det["confidence"] = conf_val
                det["ai_status"] = decision.ai_status or "COMPLETED"
                det["ai_error"] = decision.ai_error
                det["model_reported_confidence"] = decision.model_reported_confidence
                det["model_name"] = configured_vision_model(caller)
                det["prompt_version"] = IMAGE_TRIAGE_PROMPT_VERSION
                det["suggested_alt"] = decision.suggested_alt
                det["requires_human_accept"] = True
                det["human_check"] = (
                    "Manually inspect the image and surrounding context to determine whether it "
                    "is decorative, informative, functional, or contains text."
                )
                det["observations"] = [
                    f"AI classification: {classification} (support: {decision.support_level})"
                ]
                conn.execute(
                    """
                    UPDATE check_results
                    SET result = 'NEEDS_REVIEW', confidence = ?, detail = ?
                    WHERE id = ?
                    """,
                    (conf_val, json.dumps(det), cr_id),
                )
        except AICallBudgetExceeded as exc:
            err_msg = str(exc)
            if "input character" in err_msg.lower():
                for cr_id, _r_id, det, _h, _crop in items:
                    needs_human_count += 1
                    det["is_ai_draft"] = False
                    det["label"] = "AI unavailable"
                    det["ai_classification"] = "needs_human"
                    det["ai_status"] = "BLOCKED"
                    det["ai_block_reason"] = "input_size"
                    det["ai_reason"] = f"needs_human (input_size): {err_msg}"
                    det.update(failure(caller, exc))
                    conn.execute(
                        "UPDATE check_results SET result = 'NEEDS_REVIEW', detail = ? WHERE id = ?",
                        (json.dumps(det), cr_id),
                    )
                continue
            _mark_remaining_budget_reached(sorted_groups[idx:], err_msg)
            break
        except Exception as exc:
            LOGGER.warning("Vision classification failed for component %s: %s", sample_cr_id, exc)
            for cr_id, _r_id, det, _h, _crop in items:
                needs_human_count += 1
                det["is_ai_draft"] = False
                det["label"] = "AI unavailable"
                det["ai_classification"] = "needs_human"
                det["ai_reason"] = f"Vision classification error: {exc}"
                det.update(failure(caller, exc))
                det["human_check"] = (
                    "Inspect image in browser to determine if decorative or informative."
                )
                conn.execute(
                    """
                    UPDATE check_results
                    SET result = 'NEEDS_REVIEW', detail = ?
                    WHERE id = ?
                    """,
                    (json.dumps(det), cr_id),
                )

    if caller is not None:
        caller.persist_recorded_calls(conn, scan_id)

    conn.commit()
    return {
        "queued_images": queued_images_count,
        "unique_visuals": len(visual_hashes),
        "semantic_contexts": len(sorted_groups),
        "auto_decorative": auto_decorative_count,
        "vision_classified": vision_classified_count,
        "needs_human": needs_human_count,
        "budget_reached": budget_reached_count,
        "vision_advisories_generated": vision_classified_count,
        "vision_advisories_displayed": vision_classified_count,
        "suggestions_generated": 0,
        "suggestions_displayed": 0,
    }


def classify_decorative_vs_content(
    caller: AICallWrapper,
    html: str,
    fg_color: str,
    bg_color: str,
    context: str = "",
    crop_b64: str | None = None,
) -> DecorativeVsContentDecision:
    """Classify whether low-contrast text is informational content or purely decorative."""
    user_text = DECORATIVE_PROMPT_TEMPLATE.format(
        html=html[:400],
        fg_color=fg_color,
        bg_color=bg_color,
        context=context[:200],
    )

    system_instruction = (
        "You analyze visual and semantic accessibility context. Distinguish essential readable "
        "content from decorative text (watermarks, background text motifs, ambient patterns). "
        "Purely decorative text is exempt from 1.4.3 contrast requirements."
    )

    call_res = caller.ask(
        system=system_instruction,
        user_text=user_text,
        image_b64=crop_b64,
        schema_cls=DecorativeVsContentDecision,
        prompt_version="decorative-v1",
        task_name="classify_decorative",
    )
    return call_res.data
