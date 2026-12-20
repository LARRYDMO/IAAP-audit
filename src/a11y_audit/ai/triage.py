"""Triage analyzer for noisy accessibility heuristics.

Distinguishes confirmed defects from likely false positives (such as nav links
flagged under 1.4.1 or decorative images inside named buttons under 1.1.1).
Skips AI when code can decide, pre-deduplicates by component hash, and supports
concurrent batch processing.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import logging
import re
from typing import Any

from .cache_context import canonical_evidence
from .call_wrapper import AICallError, AICallWrapper
from .schemas import EvidencePacket, TriageAssessment, TriageResult
from .telemetry import blocked, failure

LOGGER = logging.getLogger(__name__)

LINK_COLOR_TRIAGE_PROMPT = """Task: evaluate WCAG 2.2 SC 1.4.1 (Use of Color) for this link.

Focus ONLY on colour and non-colour visual cues (underline, border-bottom, font-weight, icon)
and whether the link is inside a block of prose vs a navigation menu, footer, button, or card.
Do NOT look for images or alt text; this is a text-link styling check.
Confirm FAIL (CONFIRMED) if the link has no non-color cue (underline/border/bold) and <3:1
contrast against surrounding text; otherwise mark FALSE_POSITIVE.

Evidence Packet:
{packet_json}

Return ONLY JSON matching the six-verdict schema. Cite evidence_used using ONLY
these supplied field references: target_html, ancestor_chain, surrounding_text, computed."""


PAUSE_STOP_HIDE_TRIAGE_PROMPT = """Task: evaluate WCAG 2.2 SC 2.2.2 (Pause, Stop, Hide)
for this media element.

Inspect <video> attributes (autoplay, loop, muted, controls) in target_html and any nearby or
global pause/stop buttons or controls reported in surrounding_text or computed context.
Do NOT look for images or alt text.
Confirm FAIL (CONFIRMED) if auto-playing moving content can play for >5 seconds without a
visible pause, stop, or hide mechanism; mark FALSE_POSITIVE if controls or a pause/stop button
are present or autoplay is absent.

Evidence Packet:
{packet_json}

Return ONLY JSON matching the six-verdict schema. Cite evidence_used using ONLY
these supplied field references: target_html, ancestor_chain, surrounding_text, computed."""


TRIAGE_TASK_PROMPT = """Task: decide whether this automated finding is a real WCAG issue.

Rules of thumb:
- 1.4.1 (link distinguishable): applies to links INSIDE a block of text.
  Links in nav bars, menus, footers, buttons, cards, and link lists are
  normally fine if their purpose is evident from position/context.
- 1.1.1 (alt text): an image inside a link/button is fine when the parent
  already has a non-empty accessible name (text, aria-label, aria-labelledby,
  title). alt="" is correct for purely decorative images.
- Judge from the screenshot AND the DOM evidence. Do not guess hidden state.
- An informative image purpose does not establish an alt-text failure when alt is present.
  Compare the supplied alternative with visible evidence and context; confirm only an
  inadequate or mismatched alternative, and abstain when that comparison is uncertain.

Evidence Packet:
{packet_json}

Return ONLY JSON matching the six-verdict schema. Cite evidence_used using ONLY
these supplied field references: target_html, ancestor_chain, surrounding_text, computed,
screenshot_crop_b64 (only if pixels were supplied). Missing evidence requires
INSUFFICIENT_EVIDENCE or NEEDS_MANUAL_REVIEW. These are advisory judgments, never
a conformance statement or proof that a repair was applied."""


def compute_triage_dedup_hash(packet: EvidencePacket) -> str:
    """Hash complete evidence so differing elements or page states never share triage."""
    p_dict = canonical_evidence(packet.model_dump())
    if p_dict.get("selector"):
        p_dict["selector"] = re.sub(
            r"\[data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]\]", "", str(p_dict["selector"])
        )
    if p_dict.get("target_html"):
        p_dict["target_html"] = re.sub(
            r"\s+data-a11y-[a-z0-9_-]+=['\"][^'\"]*['\"]", "", str(p_dict["target_html"])
        )
    evidence_json = json.dumps(
        p_dict,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(evidence_json.encode("utf-8")).hexdigest()


def can_code_triage(packet: EvidencePacket) -> TriageResult | None:
    """Pre-filter heuristics purely in code without calling the LLM."""
    rule = packet.rule.lower()
    comp = packet.computed
    ancestors = [a.lower() for a in packet.ancestor_chain]
    ancestor_str = " ".join(ancestors)

    # Static naming/markup cannot contradict a measured keyboard or focus failure.
    if "keyboard" in rule or rule in {"focus-visible", "focus-not-obscured", "skip-link"}:
        return None

    # 1. 1.4.1 (color-alone): links in nav, footer, header, buttons, cards are fine
    if "color-alone" in rule or packet.wcag == "1.4.1":
        is_text = comp.in_text_block or comp.is_inside_text_block
        in_nav_footer = (
            comp.in_nav
            or comp.in_footer
            or comp.in_card
            or comp.is_inside_nav_or_footer
            or not is_text
            or any(
                x in ancestor_str
                for x in (
                    "nav",
                    "footer",
                    "header",
                    "menu",
                    "toolbar",
                    "button",
                    "card",
                    "flip-container",
                )
            )
        )
        if in_nav_footer:
            loc = (
                "navigation"
                if comp.in_nav
                else (
                    "footer"
                    if comp.in_footer
                    else ("card" if comp.in_card else "nav/footer/card layout")
                )
            )
            return TriageResult(
                verdict="likely_false_positive",
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=(
                    f"Skipped color-alone: link is positioned inside {loc}; "
                    "WCAG 1.4.1 non-color cues only apply to links inside blocks of text."
                ),
                missing_evidence=None,
                suggested_severity="low",
            )
        if comp.contrast_ratio is not None and comp.contrast_ratio >= 3.0:
            return TriageResult(
                verdict="likely_false_positive",
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=(
                    f"Link text achieves {comp.contrast_ratio:.2f}:1 contrast against surrounding "
                    "text (meets WCAG G183 3:1 threshold)."
                ),
                missing_evidence=None,
                suggested_severity="low",
            )

    # 2. 1.1.1 (alt text) and 1.4.5 (images of text): only explicit presentational semantics
    if "alt" in rule or packet.wcag in {"1.1.1", "1.4.5"} or "image" in rule:
        from .decorative import is_auto_decorative_image, is_unnamed_image_control

        functional_control = is_unnamed_image_control(
            packet.target_html,
            role=comp.role,
            parent_accessible_name=comp.parent_link_button_name or comp.accessible_name,
            ancestor_chain=packet.ancestor_chain,
        )
        if functional_control:
            verdict = "confirmed" if packet.rule == "alt-text-quality" else "needs_human"
            return TriageResult(
                verdict=verdict,
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=(
                    "The empty-alt image is the only content of an unnamed link or button. "
                    "Keep the finding open and provide an accessible name for this control."
                ),
                missing_evidence=None,
                suggested_severity="high",
            )

        is_auto, auto_reason = is_auto_decorative_image(
            html=packet.target_html,
            computed_styles=comp.model_dump(),
            packet=packet,
        )
        if is_auto:
            return TriageResult(
                verdict="likely_false_positive",
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=auto_reason,
                missing_evidence=None,
                suggested_severity="low",
            )

        acc_name = comp.accessible_name.strip()
        # Image whose parent already has accessible name
        if comp.role in {"link", "button"} and len(acc_name) > 1:
            return TriageResult(
                verdict="likely_false_positive",
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=f"Interactive parent container has non-empty accessible name: '{acc_name}'.",
                missing_evidence=None,
                suggested_severity="low",
            )

    return None


def triage_finding(
    caller: AICallWrapper,
    packet: EvidencePacket,
) -> TriageResult:
    """Triage an automated finding with evidence preflight, code pre-filter, and LLM inference."""
    # Evidence preflight: require complete evidence before processing or calling AI
    is_image_dependent = "alt" in packet.rule.lower() or "image" in packet.rule.lower()
    if is_image_dependent:
        from .decorative import is_unnamed_image_control

        if is_unnamed_image_control(
            packet.target_html,
            role=packet.computed.role,
            parent_accessible_name=(
                packet.computed.parent_link_button_name or packet.computed.accessible_name
            ),
            ancestor_chain=packet.ancestor_chain,
        ):
            verdict = "confirmed" if packet.rule == "alt-text-quality" else "needs_human"
            return TriageResult(
                verdict=verdict,
                confidence=None,
                source="code-rule",
                model_name=None,
                reason=(
                    "The empty-alt image is the only content of an unnamed link or button. "
                    "Keep the finding open and provide an accessible name for the control."
                ),
                suggested_severity="high",
            )
    has_hosted_vision = bool(
        caller.config
        and getattr(caller.config, "use_hosted_vision", False)
        and getattr(caller.config, "hosted_vision_model", None)
    )
    is_vision = is_image_dependent and (
        bool(caller.config and getattr(caller.config, "vision_model", None)) or has_hosted_vision
    )
    from ..evidence.packet import validate_evidence_preflight

    valid, missing = validate_evidence_preflight(packet, is_vision_capable=is_vision)
    if not valid:
        missing_str = ", ".join(missing)
        reason = f"evidence_incomplete: missing {missing_str}"
        if is_image_dependent and "screenshot_crop_b64" in missing:
            reason = (
                "Visual assessment unavailable: no usable pixels captured. Manually inspect "
                "the image in context or recapture a sufficient screenshot. " + reason
            )
        LOGGER.warning("evidence_incomplete for %s: missing %s", packet.finding_id, missing_str)
        return TriageResult(
            verdict="needs_human",
            confidence=None,
            reason=reason,
            missing_evidence=missing_str,
            suggested_severity=None,
            **blocked(caller, "missing_evidence", "triage_finding"),
        )

    if is_image_dependent and not packet.screenshot_crop_b64:
        return TriageResult(
            verdict="needs_human",
            confidence=None,
            source="evidence-preflight",
            model_name=None,
            reason=(
                "Visual assessment unavailable: no pixels captured. Manually inspect image context."
            ),
            missing_evidence="screenshot_crop_b64",
            suggested_severity=None,
            **blocked(caller, "missing_pixels", "triage_finding"),
        )
    if is_image_dependent and not is_vision:
        return TriageResult(
            verdict="needs_human",
            confidence=None,
            source="evidence-preflight",
            reason=(
                "Visual assessment requires manual verification of image content "
                "and surrounding context. Manually inspect the image and its surrounding context."
            ),
            suggested_severity=None,
            **blocked(caller, "vision_model_not_configured", "triage_finding"),
        )

    code_result = can_code_triage(packet)
    if code_result is not None:
        return code_result

    if not getattr(caller, "rule_enabled", lambda rule: True)(packet.rule):
        return TriageResult(
            verdict="needs_human", confidence=None, source="evidence-preflight",
            reason="AI is not enabled for this rule; retain deterministic review.",
            **blocked(caller, "rule_not_enabled", "triage_finding"),
        )

    if is_image_dependent and packet.screenshot_crop_b64:
        from .decorative import (
            classify_image_purpose,
            configured_vision_model,
            is_unnamed_image_control,
        )

        try:
            contextual_evidence = [
                packet.surrounding_text.strip(),
                packet.computed.parent_link_button_name.strip(),
            ]
            landmark = packet.computed.landmark_context.strip()
            if landmark.lower() not in {"", "none", "main", "document", "body"}:
                contextual_evidence.append(f"Landmark: {landmark}")
            purpose = classify_image_purpose(
                caller=caller,
                html=packet.target_html,
                crop_b64=packet.screenshot_crop_b64,
                rule_id=packet.rule,
                context="; ".join(value for value in contextual_evidence if value),
                evidence_metadata={
                    "page_url": packet.page_url,
                    "wcag_criterion": packet.wcag,
                    "rule_id": packet.rule,
                    "ancestor_chain": packet.ancestor_chain,
                    "computed": {
                        **packet.computed.model_dump(),
                        "parent_link_button_name": (
                            packet.computed.parent_link_button_name
                            or packet.computed.accessible_name
                        ),
                    },
                },
            )
            v_model = configured_vision_model(caller) or getattr(caller, "model", None)
            if is_unnamed_image_control(
                packet.target_html,
                role=packet.computed.role,
                parent_accessible_name=(
                    packet.computed.parent_link_button_name or packet.computed.accessible_name
                ),
                ancestor_chain=packet.ancestor_chain,
            ):
                return TriageResult(
                    verdict="needs_human",
                    confidence=None,
                    source="code-rule",
                    model_name=None,
                    reason=(
                        "The empty-alt image is the only content of an unnamed link or button. "
                        "An AI decorative suggestion cannot dismiss this finding; add an "
                        "accessible name to the control."
                    ),
                    suggested_severity="high",
                )
            conf_val = purpose.confidence
            if purpose.classification == "needs_human" or conf_val is None or conf_val < 0.85:
                confidence_note = (
                    f"{conf_val:.2f}" if conf_val is not None else "unavailable or uncalibrated"
                )
                return TriageResult(
                    verdict="needs_human",
                    confidence=conf_val,
                    model_reported_confidence=purpose.model_reported_confidence,
                    source="AI-suggested",
                    model_name=v_model,
                    ai_status=purpose.ai_status, ai_error=purpose.ai_error,
                    reason=(
                        f"Image purpose remains uncertain at confidence {confidence_note} "
                        f"(support: {purpose.support_level}). "
                        "Manually verify the image purpose and appropriate text alternative."
                    ),
                    suggested_severity=None,
                )
            if purpose.classification == "decorative":
                return TriageResult(
                    verdict="needs_human",
                    confidence=conf_val,
                    model_reported_confidence=purpose.model_reported_confidence,
                    source="AI-suggested",
                    model_name=v_model,
                    ai_status=purpose.ai_status, ai_error=purpose.ai_error,
                    reason=(
                        f"AI suggests decorative based on supplied pixels and context: "
                        f"{purpose.reason} Manually verify before dismissing the finding."
                    ),
                    suggested_severity=None,
                )
            if purpose.classification in ("text", "image_of_text") and packet.wcag == "1.4.5":
                return TriageResult(
                    verdict="needs_human",
                    confidence=conf_val,
                    model_reported_confidence=purpose.model_reported_confidence,
                    source="AI-suggested",
                    model_name=v_model,
                    ai_status=purpose.ai_status, ai_error=purpose.ai_error,
                    reason=(
                        f"AI identified text embedded in the image: {purpose.reason} "
                        "Manually determine whether a WCAG exception applies and verify the "
                        "equivalent text alternative."
                    ),
                    suggested_severity=None,
                )
            if purpose.classification in {"informative", "functional", "text", "image_of_text"}:
                alt_match = re.search(
                    r"\balt\s*=\s*(['\"])(.*?)\1", packet.target_html, re.S | re.I
                )
                has_existing_alt = bool(alt_match and alt_match.group(2).strip())
                if packet.rule != "alt-text-quality" or not has_existing_alt:
                    return TriageResult(
                        verdict="confirmed",
                        confidence=conf_val,
                        model_reported_confidence=purpose.model_reported_confidence,
                        source="AI-suggested",
                        model_name=v_model,
                    ai_status=purpose.ai_status, ai_error=purpose.ai_error,
                        reason=f"AI-suggested {purpose.classification}: {purpose.reason}",
                        suggested_severity="medium",
                    )
                # Existing alternative text requires its own adequacy assessment below.
                # Image purpose alone cannot establish that this detector finding is valid.
            else:
                return TriageResult(
                    verdict="needs_human",
                    confidence=0.0,
                    source="AI-suggested",
                    model_name=v_model,
                    ai_status=purpose.ai_status, ai_error=purpose.ai_error,
                    reason=f"AI-suggested needs_human: {purpose.reason}",
                    suggested_severity=None,
                )
        except Exception as exc:
            LOGGER.warning("Vision purpose classification error for %s: %s", packet.finding_id, exc)

    packet_dict = canonical_evidence(packet.model_dump(exclude={"screenshot_crop_b64"}))
    is_link_color = (
        packet.wcag == "1.4.1"
        or "color-alone" in packet.rule.lower()
        or "link-in-text-block" in packet.rule.lower()
    )
    is_pause_stop = (
        packet.wcag == "2.2.2"
        or "pause-stop-hide" in packet.rule.lower()
    )
    if is_link_color:
        user_prompt = LINK_COLOR_TRIAGE_PROMPT.format(packet_json=json.dumps(packet_dict, indent=2))
        system_instruction = (
            "You are an accessibility triage specialist evaluating WCAG 2.2 SC 1.4.1 "
            "(Use of Color) for a text link. Inspect computed color, background-color, "
            "text-decoration, border-bottom, font-weight, and surrounding text context. "
            "Never mention images or alt text."
        )
    elif is_pause_stop:
        user_prompt = PAUSE_STOP_HIDE_TRIAGE_PROMPT.format(
            packet_json=json.dumps(packet_dict, indent=2)
        )
        system_instruction = (
            "You are an accessibility triage specialist evaluating WCAG 2.2 SC 2.2.2 "
            "(Pause, Stop, Hide). Inspect <video> attributes (autoplay, loop, muted, controls) "
            "and nearby/global pause or stop controls. Never mention images or alt text."
        )
    else:
        user_prompt = TRIAGE_TASK_PROMPT.format(packet_json=json.dumps(packet_dict, indent=2))
        system_instruction = (
            "You are an accessibility triage specialist. Distinguish actual accessibility "
            "barriers from tool false positives. Use ONLY the provided evidence. "
            "Cite specific evidence in your reason."
        )

    semantic_cache_key = f"triage:{packet.rule.lower()}:{compute_triage_dedup_hash(packet)}"
    image_model = None
    if is_image_dependent:
        from .decorative import configured_vision_model

        image_model = configured_vision_model(caller)
        if not image_model or has_hosted_vision:
            return TriageResult(
                verdict="needs_human", confidence=None, source="evidence-preflight",
                model_name=None,
                reason="Existing alternative text requires a supported visual adequacy "
                       "assessment; image-purpose classification alone is insufficient.",
            )

    try:
        call_res = caller.ask(
            system=system_instruction,
            user_text=user_prompt,
            image_b64=packet.screenshot_crop_b64 if image_model else None,
            model_override=image_model,
            schema_cls=TriageAssessment,
            prompt_version="triage-v4",
            task_name="triage_finding",
            cache_key_override=semantic_cache_key,
        )
        allowed = {"target_html", "ancestor_chain", "surrounding_text", "computed"}
        if image_model and packet.screenshot_crop_b64:
            allowed.add("screenshot_crop_b64")
        res = call_res.data.to_legacy(allowed)
        res.source = "ai-triage"
        res.ai_status = "CACHED" if call_res.cached else "COMPLETED"
        res.model_name = (
            getattr(call_res, "model", None) or getattr(caller, "model", None) or "qwen2.5:7b"
        )
        if res.verdict == "needs_human":
            res.confidence = None
        LOGGER.debug(
            "Heuristic triage %s (%s): verdict=%s confidence=%s reason=%s",
            packet.finding_id,
            packet.rule,
            res.verdict,
            res.confidence,
            res.reason,
        )
        return res
    except (AICallError, Exception) as exc:
        LOGGER.warning("Triage call error for %s: %s", packet.finding_id, exc)
        return TriageResult(
            verdict="needs_human",
            confidence=None,
            source="ai-triage",
            model_name=getattr(caller, "model", None),
            reason=f"ai_error: {exc}",
            missing_evidence="ai_error",
            suggested_severity=None,
            **failure(caller, exc),
        )


def batch_triage_packets(
    caller: AICallWrapper,
    packets: list[EvidencePacket],
    max_concurrency: int = 8,
) -> dict[str, TriageResult]:
    """Deduplicate packets by hash and run triage concurrently, fanning out results."""
    if not packets:
        return {}

    # Group packet IDs by dedup hash
    hash_to_packet: dict[str, EvidencePacket] = {}
    hash_to_ids: dict[str, list[str]] = {}

    for p in packets:
        h = compute_triage_dedup_hash(p)
        if h not in hash_to_packet:
            hash_to_packet[h] = p
        hash_to_ids.setdefault(h, []).append(p.finding_id)

    unique_hashes = list(hash_to_packet.keys())
    results_by_hash: dict[str, TriageResult] = {}

    # Fast path: check code triage first
    hashes_needing_ai: list[str] = []
    for h in unique_hashes:
        code_triage = can_code_triage(hash_to_packet[h])
        if code_triage is not None:
            results_by_hash[h] = code_triage
        else:
            hashes_needing_ai.append(h)

    # Run remaining through ThreadPoolExecutor with concurrency limit
    if hashes_needing_ai:
        if max_concurrency <= 1:
            for h in hashes_needing_ai:
                try:
                    results_by_hash[h] = triage_finding(caller, hash_to_packet[h])
                except Exception as exc:
                    results_by_hash[h] = TriageResult(
                        verdict="needs_human",
                        confidence=0.0,
                        reason=f"ai_error: {exc}",
                        missing_evidence="ai_error",
                    )
        else:
            workers = min(max_concurrency, len(hashes_needing_ai))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as executor:
                future_to_hash = {
                    executor.submit(triage_finding, caller, hash_to_packet[h]): h
                    for h in hashes_needing_ai
                }
                for fut in concurrent.futures.as_completed(future_to_hash):
                    h = future_to_hash[fut]
                    try:
                        res = fut.result()
                        results_by_hash[h] = res
                    except Exception as exc:
                        results_by_hash[h] = TriageResult(
                            verdict="needs_human",
                            confidence=0.0,
                            reason=f"ai_error: {exc}",
                            missing_evidence="ai_error",
                        )

    # Fan out result from unique hashes to all finding IDs
    final_results: dict[str, TriageResult] = {}
    for h, finding_ids in hash_to_ids.items():
        triage = results_by_hash.get(h) or TriageResult(
            verdict="needs_human",
            confidence=0.0,
            reason="Unresolved triage",
        )
        for fid in finding_ids:
            final_results[fid] = triage

    return final_results


def route_triaged_findings(
    findings: list[dict[str, Any]],
    triage_results: dict[str, TriageResult],
    confidence_threshold: float = 0.85,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    """Partition findings into active findings, collapsed likely false positives, and ai_errors.

    Findings marked likely_false_positive with confidence >= confidence_threshold
    are routed to the likely false positives section. They are NEVER deleted.
    AI errors are counted separately while retaining detector findings and their status.
    """
    active_findings: list[dict[str, Any]] = []
    likely_false_positives: list[dict[str, Any]] = []
    ai_errors_count = 0

    for item in findings:
        f_id = str(item.get("public_id") or item.get("id") or item.get("finding_id") or "")
        triage = triage_results.get(f_id)
        if triage is not None:
            item["triage_source"] = triage.source or "ai-triage"
            item["triage_model"] = triage.model_name
            item["source"] = item["triage_source"]
            item["model_name"] = triage.model_name
            item["model_reported_confidence"] = triage.model_reported_confidence

        is_ai_error = triage is not None and (
            "ai_error" in (triage.reason or "")
            or "ai_error" in (triage.missing_evidence or "")
            or (triage.verdict != "needs_human" and triage.confidence == 0.0)
        )
        if is_ai_error:
            ai_errors_count += 1
            item["triage_verdict"] = "needs_human"
            item["triage_confidence"] = 0.0
            item["triage_reason"] = triage.reason
            active_findings.append(item)
            continue

        is_code_fp = (
            triage is not None
            and triage.verdict == "likely_false_positive"
            and triage.source == "code-rule"
        )
        is_model_fp = (
            triage is not None
            and triage.verdict == "likely_false_positive"
            and triage.confidence is not None
            and confidence_threshold <= triage.confidence < 1
        )
        is_fp = is_code_fp or is_model_fp

        if is_fp and triage is not None:
            item_copy = dict(item)
            item_copy["status"] = "LIKELY_FALSE_POSITIVE"
            item_copy["triage_verdict"] = triage.verdict
            item_copy["triage_confidence"] = triage.confidence
            item_copy["source"] = item["triage_source"]
            item_copy["triage_model"] = triage.model_name
            item_copy["triage_reason"] = triage.reason
            likely_false_positives.append(item_copy)
        else:
            if triage:
                item["triage_verdict"] = triage.verdict
                item["triage_confidence"] = triage.confidence
                item["triage_reason"] = triage.reason
                if triage.suggested_severity and not item.get("severity"):
                    item["severity"] = triage.suggested_severity.upper()
                if (
                    triage.source == "code-rule"
                    and "only content of an unnamed link or button" in triage.reason.lower()
                ):
                    item["status"] = "OPEN"
                    item["severity"] = "HIGH"
                    item["priority"] = "P2"
            active_findings.append(item)

    return active_findings, likely_false_positives, ai_errors_count


def retriage_color_alone_items(
    conn: Any,
    scan_id: int | None = 93,
) -> dict[str, Any]:
    """Re-triage all color-alone items against captured context fields and claim support.

    Skips color-alone for nav/footer/card links per WCAG 1.4.1 scope.
    Populates context fields: in_nav, in_footer, in_text_block, in_card,
    parent_link_button_name, src_filename.
    """
    from ..decision.lifecycle import get_finding_lifecycle
    from ..evidence.packet import extract_element_context

    if scan_id is not None:
        query = """
            SELECT cr.id, cr.result, cr.detail, cr.criterion, p.url, p.id as page_id
            FROM check_results cr
            JOIN pages p ON cr.page_id = p.id
            WHERE cr.rule_id = 'color-alone' AND p.scan_id = ?
            ORDER BY cr.id
        """
        rows = conn.execute(query, (scan_id,)).fetchall()
    else:
        query = """
            SELECT cr.id, cr.result, cr.detail, cr.criterion, p.url, p.id as page_id
            FROM check_results cr
            JOIN pages p ON cr.page_id = p.id
            WHERE cr.rule_id = 'color-alone'
            ORDER BY cr.id
        """
        rows = conn.execute(query).fetchall()

    total_count = len(rows)
    nav_count = 0
    footer_count = 0
    card_count = 0
    text_block_count = 0
    skipped_count = 0
    confirmed_count = 0
    findings_updated = 0

    fail_459_total = 0
    fail_459_nav = 0
    fail_459_footer = 0
    fail_459_card = 0
    fail_459_text = 0
    fail_459_skipped = 0

    for r in rows:
        r_dict = dict(r)
        cr_id = r_dict["id"]
        detail_raw = r_dict["detail"]
        det: dict[str, Any] = {}
        if detail_raw:
            try:
                det = json.loads(detail_raw) if isinstance(detail_raw, str) else dict(detail_raw)
            except Exception:
                det = {}

        html = det.get("html") or ""
        selector = det.get("selector") or ""
        ancestors = det.get("ancestor_chain") or []

        ctx = extract_element_context(html, selector, det, ancestors)

        # Merge context fields into detail JSON
        det["in_nav"] = ctx["in_nav"]
        det["in_footer"] = ctx["in_footer"]
        det["in_card"] = ctx["in_card"]
        det["in_text_block"] = ctx["in_text_block"]
        det["parent_link_button_name"] = ctx["parent_link_button_name"]
        det["src_filename"] = ctx["src_filename"]

        obs = det.get("observed_condition", "")
        title = det.get("title", "")
        was_fail = not ("3:1 contrast without underline" in title or "default state" in obs)
        if was_fail:
            fail_459_total += 1

        if ctx["in_nav"]:
            nav_count += 1
            if was_fail:
                fail_459_nav += 1
        elif ctx["in_footer"]:
            footer_count += 1
            if was_fail:
                fail_459_footer += 1
        elif ctx["in_card"]:
            card_count += 1
            if was_fail:
                fail_459_card += 1
        else:
            text_block_count += 1
            if was_fail:
                fail_459_text += 1

        is_skip = ctx["in_nav"] or ctx["in_footer"] or ctx["in_card"] or not ctx["in_text_block"]

        if is_skip:
            skipped_count += 1
            if was_fail:
                fail_459_skipped += 1
            loc = (
                "navigation"
                if ctx["in_nav"]
                else (
                    "footer"
                    if ctx["in_footer"]
                    else ("card" if ctx["in_card"] else "isolated layout container")
                )
            )
            reason = (
                f"Contextual review suggested: link is located within {loc}. "
                "Inspect its non-color cues and function; location alone cannot dismiss "
                "the recorded detector observation."
            )
            det["triage_verdict"] = "likely_false_positive"
            det["source"] = "code-rule"
            det["triage_source"] = "code-rule"
            det["triage_confidence"] = None
            det["triage_model"] = None
            det["triage_reason"] = reason

            # Preserve the recorded detector outcome; contextual disposition is separate.
            conn.execute(
                "UPDATE check_results SET detail = ? WHERE id = ?",
                (json.dumps(det), cr_id),
            )

            # Update any linked finding
            finding_rows = conn.execute(
                "SELECT * FROM findings WHERE check_result_id = ?",
                (cr_id,),
            ).fetchall()
            for f_row in finding_rows:
                if get_finding_lifecycle(f_row)["finding_status"] not in {"OPEN", "NEEDS_REVIEW"}:
                    continue
                # Context hints remain advisory. Location in a navigation or
                # card alone is not an independently reviewed dismissal.
                conn.execute(
                    """
                    UPDATE findings
                    SET triage_verdict = 'likely_false_positive',
                        triage_confidence = NULL,
                        triage_reason = ?, source = 'code-rule', model_name = NULL
                    WHERE id = ?
                    """,
                    (reason, f_row["id"]),
                )
                findings_updated += 1
        else:
            confirmed_count += 1
            det["triage_verdict"] = "confirmed"
            det["triage_confidence"] = None
            det["triage_source"] = "code-rule"
            det["triage_model"] = None
            det["triage_reason"] = (
                "Inline link inside text block lacks underline or non-color distinction."
            )
            conn.execute(
                "UPDATE check_results SET detail = ? WHERE id = ?",
                (json.dumps(det), cr_id),
            )

    conn.commit()

    return {
        "scan_id": scan_id,
        "total_evaluated": total_count,
        "in_nav": nav_count,
        "in_footer": footer_count,
        "in_card": card_count,
        "in_text_block": text_block_count,
        "skipped_nav_footer_card": skipped_count,
        "confirmed_true_positives": confirmed_count,
        "findings_updated": findings_updated,
        "fail_459_total": fail_459_total,
        "fail_459_in_nav": fail_459_nav,
        "fail_459_in_footer": fail_459_footer,
        "fail_459_in_card": fail_459_card,
        "fail_459_in_text_block": fail_459_text,
        "fail_459_skipped": fail_459_skipped,
    }
