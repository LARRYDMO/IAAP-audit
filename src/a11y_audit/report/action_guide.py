"""Evidence-bound repair guidance shared by the application and printable report.

This is a read-only presentation: proposals never change finding lifecycle or
claim that a website source file was changed. Locations retain their own facts.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import math
import re
from collections.abc import Callable, Mapping
from typing import Any

from ..decision.occurrences import scope_occurrence_facts
from ..remediation.templates import generate_rule_fix
from ..url_utils import sanitize_url

_IMAGE_URI = re.compile(r"^data:image/(?:png|jpeg|webp);base64,[A-Za-z0-9+/=\r\n]+$")
_TEXT_CONTRAST_RULES = {"color-contrast", "contextual-contrast", "color-contrast-enhanced"}
_IMAGE_ORDER = {
    "viewport_highlight_screenshot": 0,
    "viewport_screenshot": 1,
    "element_screenshot": 2,
    "screenshot_crop": 3,
    "full_page_screenshot": 4,
}


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return {}
    return dict(value) if isinstance(value, Mapping) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _steps(value: Any) -> list[str]:
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, (list, tuple)):
        return [line for entry in value for line in _steps(entry)]
    return []


def _inline_image(record: Mapping[str, Any]) -> str:
    for key in ("data_uri", "content"):
        value = str(record.get(key) or "")
        if _IMAGE_URI.fullmatch(value):
            return value
    return ""


def _rectangle(value: Any) -> dict[str, float] | None:
    value = _mapping(value)
    result = {key: _number(value.get(key)) for key in ("x", "y", "width", "height")}
    if any(number is None for number in result.values()):
        return None
    if result["width"] <= 0 or result["height"] <= 0:
        return None
    return result


def _images(
    records: Any,
    image_url: Callable[[Mapping[str, Any]], str],
    *,
    target_capture: Mapping[str, Any],
    target_crop_b64: str,
) -> list[dict[str, Any]]:
    images: list[dict[str, Any]] = []
    seen: set[str] = set()
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, Mapping):
            continue
        kind = str(record.get("evidence_type") or "")
        if "screenshot" not in kind:
            continue
        url = image_url(record)
        if not url or url in seen:
            continue
        seen.add(url)
        caption = (
            "Captured viewport with an annotated target locator; annotation is not a measurement."
            if kind == "viewport_highlight_screenshot"
            else "Unannotated captured viewport, retained separately from the target locator."
            if kind == "viewport_screenshot"
            else (
                "Focused-state image from the keyboard check; "
                "inspect the recorded focus comparison."
            )
            if kind == "focused_state_screenshot"
            else "Captured target and its immediate context."
            if kind in {"element_screenshot", "screenshot_crop"}
            else "Captured page context; this image does not prove a specific target location."
        )
        metadata = _mapping(record.get("metadata")) or _mapping(record.get("content"))
        capture = _mapping(metadata.get("capture"))
        # Packet crops have inline bytes rather than separate image metadata.
        # Use only this occurrence's exact recorded crop, never a sibling image.
        if (not capture and kind == "screenshot_crop" and target_crop_b64
                and record.get("content") == f"data:image/png;base64,{target_crop_b64}"):
            capture = dict(target_capture)
        ancestor_context = (
            kind in {"element_screenshot", "screenshot_crop"}
            and capture.get("evidence_scope") == "ancestor_context"
        )
        if ancestor_context:
            context = str(capture.get("context_selector") or "")
            caption = (
                f"Ancestor context{f' ({context})' if context else ''} with an annotated "
                "target locator; annotation is not a measurement."
            )
        capture_state = capture.get("capture_state")
        if capture_state:
            caption += f" Recorded capture state: {capture_state}."
        images.append(
            {
                "url": url,
                "kind": kind,
                "caption": caption,
                **({"view_label": "Ancestor context"} if ancestor_context else {}),
                **({"caption_context_selector": str(capture.get("context_selector") or "")} 
                   if ancestor_context else {}),
                "evidence_id": record.get("id"),
                **({"capture": metadata} if metadata else {}),
            }
        )
    images.sort(key=lambda image: _IMAGE_ORDER.get(image["kind"], 9))
    return images


def _bound_evidence(occurrence: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], list[str]]:
    """Explicit attribution never overrides a contradictory capture identity."""
    records: list[Mapping[str, Any]] = []
    reasons: list[str] = []
    for record in occurrence.get("evidence") or []:
        if not isinstance(record, Mapping):
            continue
        if "screenshot" not in str(record.get("evidence_type") or ""):
            continue
        metadata = _mapping(record.get("metadata")) or _mapping(record.get("content"))
        mismatch = ""
        if (
            record.get("page_id") not in (None, "")
            and occurrence.get("page_id") not in (None, "")
            and str(record["page_id"]) != str(occurrence["page_id"])
        ):
            mismatch = "page identity"
        selector = str(occurrence.get("selector") or "")
        if metadata.get("selector") and selector and metadata["selector"] != selector:
            mismatch = "target selector"
        expected_key = occurrence.get("page_url_key")
        if metadata.get("page_url_key") and expected_key:
            if metadata["page_url_key"] != expected_key:
                mismatch = "page URL identity"
        elif metadata.get("page_url"):
            expected_url = str(occurrence.get("page_url") or occurrence.get("url") or "")
            if expected_url and sanitize_url(metadata["page_url"]) != sanitize_url(expected_url):
                mismatch = "page URL"
        if mismatch:
            reasons.append(
                f"A capture was withheld because its {mismatch} does not match this location."
            )
        else:
            records.append(record)
    return records, list(dict.fromkeys(reasons))


def _focused_state_image(
    occurrence: Mapping[str, Any], detail: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Publish only the scoped detector frame, with an auditable field reference."""
    selector = str(occurrence.get("selector") or "")
    if (
        not selector
        or detail.get("selector") != selector
        or occurrence.get("node_facts_available") is False
    ):
        return None
    raw = detail.get("focus_state_screenshot_b64")
    if not isinstance(raw, str) or not raw or len(raw) > 28_000_000:
        return None
    encoded = raw.removeprefix("data:image/png;base64,").replace("\r", "").replace("\n", "")
    from PIL import Image

    try:
        data = base64.b64decode(encoded, validate=True)
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        with Image.open(io.BytesIO(data)) as capture:
            if capture.format != "PNG" or capture.width * capture.height > 40_000_000:
                return None
            capture.verify()
    except (ValueError, binascii.Error, OSError, SyntaxError, Image.DecompressionBombError):
        return None
    return {
        "url": f"data:image/png;base64,{encoded}",
        "kind": "focused_state_screenshot",
        "caption": (
            "Focused-state image from the keyboard check; inspect the recorded focus comparison."
        ),
        "evidence_id": None,
        "source_reference": {
            "occurrence_id": occurrence.get("id"),
            "check_result_id": occurrence.get("check_result_id"),
            "field": "detail.focus_state_screenshot_b64",
            "sha256": hashlib.sha256(data).hexdigest(),
        },
    }


def _contrast_values(
    rule_id: str, selector: str, detail: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str, list[str]]:
    if "contrast" not in rule_id:
        return None, [], "", []
    from ..remediation.colors import (
        contrast_color_proposal,
        contrast_ratio,
        contrast_requirement,
        contrast_threshold_basis,
        format_contrast_ratio,
        parse_color,
    )

    proposal = contrast_color_proposal(rule_id, selector, detail)
    known_rule = rule_id in _TEXT_CONTRAST_RULES or rule_id == "non-text-contrast"
    basis = contrast_threshold_basis(detail) if rule_id in _TEXT_CONTRAST_RULES else "recorded_rule"
    values = {
        "foreground": str(detail.get("fg_color") or ""),
        "background": str(detail.get("bg_color") or ""),
        "observed_ratio": _number(detail.get("contrast_ratio", detail.get("ratio"))),
        "required_ratio": (
            contrast_requirement(rule_id, detail)
            if known_rule
            else _number(detail.get("required_ratio"))
        ),
        "threshold_basis": basis,
    }
    if proposal:
        values.update(
            {
                "foreground": proposal["current_foreground"],
                "background": proposal["current_background"],
                "recommended_foreground": proposal["proposed_foreground"],
                "recommended_background": proposal["current_background"],
                "observed_ratio": proposal["observed_ratio"],
                "required_ratio": proposal["required_ratio"],
                "recommended_ratio": proposal["achieved_ratio"],
            }
        )
    if not any(value is not None and value != "" for value in values.values()):
        return (
            None,
            [],
            "",
            [
                "Colour and ratio measurements were not recorded for this target; "
                "an exact replacement cannot be calculated."
            ],
        )

    measurements = [
        {
            "label": "Text contrast" if rule_id != "non-text-contrast" else "Non-text contrast",
            "current": format_contrast_ratio(values["observed_ratio"]),
            "required": format_contrast_ratio(values["required_ratio"]),
            "recommended": (
                format_contrast_ratio(values["recommended_ratio"]) if proposal else "Not calculated"
            ),
            "provenance": "Recorded browser measurement; pass/fail uses the unrounded ratio.",
        }
    ]
    if proposal:
        values["recommended_ratio_display"] = measurements[0]["recommended"]
        measurements.append(
            {
                "label": "Foreground colour",
                "current": values["foreground"],
                "required": (
                    f"At least {values['required_ratio']:g}:1 against {values['background']}"
                ),
                "recommended": values["recommended_foreground"],
                "provenance": (
                    "Calculated from the recorded opaque solid colour pair; recheck all states."
                ),
            }
        )
        source = f"{proposal['selector']} {{ color: {proposal['proposed_foreground']}; }}"
        limitations = []
        if basis == "conservative_normal_text_unknown_size":
            limitations.append(
                "Font size and weight are not sufficiently recorded to establish large text; "
                "the conservative normal-text threshold is used."
            )
        if proposal.get("safety_margin_met") is False:
            limitations.append(
                "The proposed colour meets the threshold, but not the requested safety margin."
            )
        return values, measurements, source, limitations
    reason = str(
        detail.get("measurement_limitation")
        or detail.get("capture_failure_reason")
        or (
            "An exact non-text repair requires the measured property (border, fill or icon) "
            "and its adjacent colours; a text colour change cannot be assumed."
            if rule_id == "non-text-contrast"
            else ""
        )
        or "An exact colour proposal requires a visible unique target, a solid opaque colour pair "
        "and unobstructed measurement. These qualifications are not all recorded."
    )
    background = parse_color(detail.get("bg_color"))
    if (
        rule_id in _TEXT_CONTRAST_RULES
        and background is not None
        and detail.get("background_kind") == "SOLID"
        and max(contrast_ratio((0, 0, 0), background), contrast_ratio((255, 255, 255), background))
        < values["required_ratio"]
    ):
        reason = (
            f"No foreground colour can reach {values['required_ratio']:g}:1 against the recorded "
            "background. Change the responsible background layer as well; its source selector "
            "must be established before proposing exact background CSS."
        )
    limitations = [reason]
    if basis == "conservative_normal_text_unknown_size":
        limitations.append(
            "Font size and weight are not sufficiently recorded to establish large text; "
            "the conservative normal-text threshold is used."
        )
    return values, measurements, "", limitations


def _location(
    finding: Mapping[str, Any],
    occurrence: Mapping[str, Any],
    image_url: Callable[[Mapping[str, Any]], str],
    *,
    standalone: bool,
) -> dict[str, Any]:
    occurrence = scope_occurrence_facts(occurrence)
    detail = _mapping(occurrence.get("detail") or occurrence.get("finding_detail"))
    unsupported_context = "unsupported_target_path" in _mapping(occurrence.get("frame_context"))
    if unsupported_context:
        detail["selector_supported"] = False
    rule_id = str(occurrence.get("rule_id") or finding.get("rule_id") or "")
    selector = str(occurrence.get("selector") or detail.get("selector") or "")
    url = str(occurrence.get("page_url") or occurrence.get("url") or "")
    snippet = str(occurrence.get("html") or occurrence.get("dom_snippet") or "")
    fix = generate_rule_fix(rule_id, selector, snippet, detail, page_url=url)
    evidence, binding_limits = _bound_evidence(occurrence)
    capture = _mapping(detail.get("screenshot_capture"))
    target_crop_b64 = str(detail.get("screenshot_crop_b64") or
                          _mapping(detail.get("evidence_packet")).get("screenshot_crop_b64") or "")
    images = _images(
        evidence, image_url, target_capture=capture, target_crop_b64=target_crop_b64,
    )
    focused_image = _focused_state_image(occurrence, detail)
    if focused_image and all(image["url"] != focused_image["url"] for image in images):
        images.append(focused_image)
    contrast, measurements, color_source, limitations = _contrast_values(rule_id, selector, detail)
    limitations.extend(binding_limits)
    limitations.extend(_steps(occurrence.get("location_fact_limitations")))
    if unsupported_context:
        limitations.append(
            "An exact source change requires resolving the recorded frame or shadow target path."
        )
    target = _mapping(detail.get("target_measurements"))
    for dimension in ("width", "height"):
        current, required = (
            _number(target.get(dimension)),
            _number(target.get(f"required_{dimension}")),
        )
        if current is not None and required is not None:
            measurements.append(
                {
                    "label": f"Clickable {dimension}",
                    "current": f"{current:g}",
                    "required": f"At least {required:g}, unless a criterion exception applies",
                    "recommended": f"At least {required:g}",
                    "unit": "CSS px",
                    "provenance": (
                        "Recorded clickable target dimensions; exceptions require verification."
                    ),
                }
            )
    unavailable = str(detail.get("capture_failure_reason") or capture.get("reason") or "")
    if not images and binding_limits:
        unavailable = " ".join(binding_limits)
    if not images and not unavailable:
        unavailable = (
            "This is a document or page-level check; no element screenshot was recorded."
            if rule_id.startswith("pdf-") or selector in {"", ":root", "html", "body"}
            else "No screenshot is associated with this recorded occurrence."
        )
    source = color_source if "contrast" in rule_id else fix.after_code
    if source and source.strip() == snippet.strip():
        source = ""
        limitations.append(
            "No changed source is proposed; the recorded HTML is unchanged."
        )
    if occurrence.get("node_facts_available") is False or unsupported_context:
        source = ""
    if occurrence.get("node_facts_available") is False:
        snippet = ""
    observed = str(
        occurrence.get("observed_condition")
        or detail.get("observed_condition")
        or detail.get("description")
        or (finding.get("observed_condition") if standalone else "")
        or "See the recorded target and rule evidence."
    )
    if rule_id in {"image-alt", "alt-text-quality"} and snippet:
        from ..remediation.image_purpose import ImageContext

        observed = ImageContext(snippet).observation
    location = {
        "url": url,
        "selector": selector,
        "observation": observed,
        "source_html": snippet,
        "images": images,
        "screenshot_url": images[0]["url"] if images else "",
        "screenshot_kind": images[0]["kind"] if images else "",
        "unavailable_reason": unavailable,
        "measurements": measurements,
        "contrast": contrast,
        "source_change": source,
        "repair_steps": _steps(fix.recommended_change),
        "verification_steps": _steps(fix.validation_criteria),
        "limitations": limitations,
        "source_applied": False,
        "verification_status": "UNVERIFIED",
    }
    # Coordinates are only exposed when explicitly recorded. Never turn target
    # dimensions into an invented page position or draw new client overlays.
    image_capture = next((image["capture"] for image in images if image.get("capture")), {})
    coordinates = image_capture or capture
    bounds = _rectangle(coordinates.get("target_bounds") or coordinates.get("target_box"))
    viewport = _mapping(coordinates.get("viewport"))
    if bounds:
        location["bounds"] = bounds
    if (_number(viewport.get("width")) or 0) > 0 and (_number(viewport.get("height")) or 0) > 0:
        location["viewport"] = viewport
    if coordinates.get("coordinate_space"):
        location["coordinate_space"] = str(coordinates["coordinate_space"])
    for key in ("scroll", "device_pixel_ratio"):
        if coordinates.get(key) is not None:
            location[key] = coordinates[key]
    return location


def build_action_guide(
    finding: Mapping[str, Any],
    requirement: str = "",
    *,
    image_url: Callable[[Mapping[str, Any]], str] | None = None,
) -> dict[str, Any]:
    """Build location-specific evidence and deterministic unverified proposals.

    ``image_url`` is owned by the caller's security boundary: report callers
    provide embedded verified evidence; API callers provide protected scan URLs.
    Canonical/root images are never borrowed for another occurrence.
    """
    resolver = image_url or _inline_image
    occurrences = [
        entry for entry in finding.get("occurrences") or [] if isinstance(entry, Mapping)
    ]
    standalone = not occurrences
    locations = [
        _location(finding, occurrence, resolver, standalone=standalone)
        for occurrence in (occurrences or [finding])
    ]
    primary = locations[0]
    limitations = list(
        dict.fromkeys(reason for location in locations for reason in location["limitations"])
    )
    if len(locations) > 1:
        limitations.append(
            "Each location has its own evidence and proposed change; inspect every occurrence."
        )
    return {
        "requirement": requirement or str(finding.get("wcag_requirement") or ""),
        "observed": (
            primary["observation"]
            if len(locations) == 1
            else f"{len(locations)} recorded locations. Inspect each location separately."
        ),
        "repair_steps": primary["repair_steps"] if len(locations) == 1 else [],
        "verification_steps": primary["verification_steps"] if len(locations) == 1 else [],
        "source_change": primary["source_change"] if len(locations) == 1 else "",
        "measurements": primary["measurements"] if len(locations) == 1 else [],
        "contrast": primary["contrast"] if len(locations) == 1 else None,
        "locations": locations,
        "limitations": limitations,
        "source_applied": False,
        "verification_status": "UNVERIFIED",
    }
