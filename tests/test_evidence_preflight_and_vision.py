"""Tests verifying evidence preflight, contrast ratio/landmark computation,
hosted vision model configuration, and 0.50 confidence removal.
"""

from unittest.mock import MagicMock

import pytest

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket, TriageAssessment
from a11y_audit.ai.triage import route_triaged_findings, triage_finding
from a11y_audit.config import AppConfig, load_config
from a11y_audit.evidence.packet import (
    calculate_contrast_ratio,
    finding_to_evidence_packet,
    validate_evidence_preflight,
)


def test_evidence_preflight_requires_all_fields_and_skips_call(caplog):
    """Preflight must require target_html, ancestors, styles, accessible name."""
    # Incomplete packet missing ancestor_chain and computed styles
    incomplete = EvidencePacket(
        finding_id="F-TEST-1",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.test",
        target_html="<a href='#'>Click here</a>",
        ancestor_chain=[],  # Missing!
        surrounding_text="",
        computed=ComputedProperties(
            accessible_name="",  # Missing!
            role="",  # Missing!
            color="",  # Missing!
        ),
    )

    valid, missing = validate_evidence_preflight(incomplete, is_vision_capable=False)
    assert not valid
    assert "ancestor_chain" in missing
    assert "computed.color" in missing
    assert "computed.role" in missing

    # Ensure triage skips AI call when preflight fails
    caller = MagicMock(spec=AICallWrapper)
    caller.model = "qwen2.5:7b"
    caller.config = AppConfig()

    result = triage_finding(caller, incomplete)
    # Model must NOT be called
    assert caller.ask.call_count == 0
    # Must return needs_human at 0.0 (never 0.50)
    assert result.verdict == "needs_human"
    assert result.confidence is None
    assert result.ai_status == "BLOCKED"
    assert "evidence_incomplete" in result.reason


def test_evidence_preflight_requires_crop_for_vision():
    """Vision-capable models must require screenshot_crop_b64."""
    complete_text_packet = EvidencePacket(
        finding_id="F-TEST-2",
        wcag="1.1.1",
        rule="alt-text-quality",
        page_url="https://example.test",
        target_html="<img src='test.png' alt='logo'>",
        ancestor_chain=["header", "nav", "div"],
        surrounding_text="Welcome to the portal",
        computed=ComputedProperties(
            accessible_name="Site Logo",
            role="img",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(255, 255, 255)",
            landmark_context="banner",
            is_inside_text_block=False,
            is_inside_nav_or_footer=True,
            contrast_ratio=21.0,
        ),
        screenshot_crop_b64=None,  # Missing for vision!
    )

    # Valid for text-only model
    valid_text, missing_text = validate_evidence_preflight(
        complete_text_packet, is_vision_capable=False
    )
    assert valid_text
    assert len(missing_text) == 0

    # Invalid for vision-capable model
    valid_vision, missing_vision = validate_evidence_preflight(
        complete_text_packet, is_vision_capable=True
    )
    assert not valid_vision
    assert "screenshot_crop_b64" in missing_vision


def test_image_triage_never_calls_ai_without_pixel_evidence():
    """Image purpose triage stops before AI when no screenshot pixels were supplied."""
    packet = EvidencePacket(
        finding_id="F-IMG-NO-PIXELS",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://example.test/catalog",
        target_html='<img src="/media/item.svg" alt="">',
        ancestor_chain=["main", "article", "figure"],
        surrounding_text="Product details",
        computed=ComputedProperties(
            accessible_name="",
            role="img",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(255, 255, 255)",
            landmark_context="main",
            is_inside_text_block=True,
            is_inside_nav_or_footer=False,
        ),
    )
    caller = MagicMock(spec=AICallWrapper)
    caller.model = "text-model"
    caller.config = AppConfig()

    result = triage_finding(caller, packet)

    assert caller.ask.call_count == 0
    assert result.verdict == "needs_human"
    assert result.confidence is None
    assert result.ai_status == "BLOCKED"
    assert "Visual assessment unavailable" in result.reason
    assert "Manually inspect" in result.reason


def test_missing_image_pixels_preserve_all_other_preflight_disclosures():
    """Specific recapture guidance must retain the full incomplete-evidence list."""
    packet = EvidencePacket(
        finding_id="F-IMG-INCOMPLETE",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://example.test/catalog",
        target_html='<img src="/media/item.svg" alt="">',
        ancestor_chain=[],
        surrounding_text="Product details",
        computed=ComputedProperties(),
    )
    caller = MagicMock(spec=AICallWrapper)
    caller.model = "text-model"
    caller.config = AppConfig()

    valid, missing = validate_evidence_preflight(packet, is_vision_capable=True)
    assert not valid
    assert "ancestor_chain" in missing and "screenshot_crop_b64" in missing
    result = triage_finding(caller, packet)

    assert caller.ask.call_count == 0
    assert result.verdict == "needs_human"
    assert result.confidence is None
    assert result.ai_status == "BLOCKED"
    assert result.missing_evidence == ", ".join(missing)
    assert "evidence_incomplete" in result.reason
    assert "Visual assessment unavailable" in result.reason
    assert "Manually inspect" in result.reason
    assert "recapture" in result.reason


def test_missing_image_confidence_remains_unavailable():
    """Missing model confidence cannot inherit a fabricated high default."""
    from pydantic import ValidationError

    from a11y_audit.ai.schemas import ImagePurposeDecision

    decision = ImagePurposeDecision(classification="informative", reason="A chart")
    assert decision.confidence is None
    assert decision.model_reported_confidence is None
    with pytest.raises(ValidationError):
        ImagePurposeDecision(classification="informative", reason="A chart", confidence=100)


def test_contrast_ratio_and_landmark_computed_in_code():
    """Contrast ratios and landmark context must be calculated in code."""
    # Black text on white background -> 21.0
    ratio_high = calculate_contrast_ratio("#000000", "#ffffff")
    assert ratio_high == 21.0

    # Same color -> 1.0
    ratio_same = calculate_contrast_ratio("#ff0000", "#ff0000")
    assert ratio_same == 1.0

    # finding_to_evidence_packet computes contrast and landmark
    finding_data = {
        "public_id": "A11Y-2026-000099",
        "wcag_criterion": "1.4.1",
        "rule_id": "color-alone",
        "selector": "nav > a.active",
        "dom_snippet": "<a class='active' href='/home'>Home</a>",
        "detail": {
            "ancestor_chain": ["body", "header", "nav"],
            "fg_color": "#000000",
            "bg_color": "#ffffff",
            "name": "Home",
            "tag": "a",
        },
    }
    packet = finding_to_evidence_packet(finding_data)
    assert packet.computed.contrast_ratio == 21.0
    assert packet.computed.landmark_context in {"navigation", "banner"}
    assert packet.computed.is_inside_nav_or_footer is True


def test_hosted_vision_model_config():
    """Config must support hosted vision models for image-dependent checks."""
    cfg = load_config()
    assert hasattr(cfg, "hosted_vision_model")
    assert hasattr(cfg, "hosted_vision_api_url")
    assert hasattr(cfg, "hosted_vision_api_key")
    assert hasattr(cfg, "use_hosted_vision")

    custom_cfg = AppConfig(
        hosted_vision_model="claude-3-5-sonnet-20241022",
        hosted_vision_api_url="https://api.anthropic.com/v1/messages",
        hosted_vision_api_key="sk-test-key",
        use_hosted_vision=True,
    )
    assert custom_cfg.hosted_vision_model == "claude-3-5-sonnet-20241022"
    assert custom_cfg.use_hosted_vision is True


def test_no_needs_human_at_0_50_confidence():
    """Manual review has no effective score while retaining the model's reported value."""
    caller = MagicMock(spec=AICallWrapper)
    caller.model = "qwen2.5:7b"
    caller.config = AppConfig()

    # Supply the requested schema so this exercises the actual evidence-grounded adapter.
    mock_res = MagicMock()
    mock_res.data = TriageAssessment(
        verdict="NEEDS_MANUAL_REVIEW", confidence=0.50, reasoning="Unclear context",
        evidence_used=["surrounding_text"], manual_review_required=True,
        wcag_relevance="1.4.1",
    )
    mock_res.model = caller.model
    caller.ask.return_value = mock_res

    complete_packet = EvidencePacket(
        finding_id="F-TEST-3",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.test",
        target_html="<p>Read the <a href='#'>guide</a> here.</p>",
        ancestor_chain=["body", "main", "p"],
        surrounding_text="Read the guide here.",
        computed=ComputedProperties(
            accessible_name="guide",
            role="a",
            text_decoration="none",
            color="rgb(0, 0, 255)",
            parent_text_color="rgb(0, 0, 0)",
            landmark_context="main",
            is_inside_text_block=True,
            is_inside_nav_or_footer=False,
            contrast_ratio=2.2,
        ),
    )

    result = triage_finding(caller, complete_packet)
    assert caller.ask.call_count == 1
    assert caller.ask.call_args.kwargs["schema_cls"] is TriageAssessment
    assert result.verdict == "needs_human"
    assert result.confidence is None
    assert result.model_reported_confidence == 0.50
    assert result.assessment["confidence"] == 0.50
    assert result.assessment["evidence_used"] == ["surrounding_text"]
    active, dismissed, errors = route_triaged_findings(
        [{"public_id": complete_packet.finding_id, "status": "OPEN", "result": "FAIL"}],
        {complete_packet.finding_id: result},
    )
    assert not dismissed and errors == 0
    assert active[0]["status"] == "OPEN" and active[0]["result"] == "FAIL"
