"""Tests for manual queue reduction, decorative auto-marking, and vision image triage."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.decorative import (
    classify_image_purpose,
    classify_review_queue_images,
    is_auto_decorative_image,
)
from a11y_audit.ai.manual_review import get_human_decisions, log_human_decision
from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket, ImagePurposeDecision
from a11y_audit.ai.triage import can_code_triage, route_triaged_findings, triage_finding
from a11y_audit.config import AppConfig
from a11y_audit.db import init_db
from a11y_audit.db.repo import add_check_result, create_page, create_scan
from a11y_audit.report.builder import render_report_html
from tests.helpers import png_crop_b64


def test_is_auto_decorative_image():
    """Only explicit presentation semantics or actual hidden state resolve decorative."""
    # Dimensions alone cannot establish image purpose.
    auto, reason = is_auto_decorative_image(width=1, height=1)
    assert auto is False
    assert reason == ""

    auto, reason = is_auto_decorative_image(width=2, height=100)
    assert auto is False

    auto, reason = is_auto_decorative_image(width=50, height=2)
    assert auto is False

    # 2. Hidden via attribute or style
    auto, reason = is_auto_decorative_image(is_hidden=True)
    assert auto is True

    auto, reason = is_auto_decorative_image(html='<img src="pixel.gif" aria-hidden="true">')
    assert auto is True

    auto, reason = is_auto_decorative_image(html='<img src="pixel.gif" role="presentation">')
    assert auto is True

    auto, reason = is_auto_decorative_image(html='<img src="pixel.gif" style="display: none;">')
    assert auto is True

    auto, reason = is_auto_decorative_image(html='<img src="pixel.gif" style="opacity: 0;">')
    assert auto is True

    auto, reason = is_auto_decorative_image(html='<img src="pixel.gif" width="1" height="1">')
    assert auto is False

    # 3. Visible content image should NOT be auto-marked decorative
    auto, reason = is_auto_decorative_image(
        html='<img src="product.jpg" width="400" height="300">',
        width=400,
        height=300,
        is_hidden=False,
    )
    assert auto is False
    assert reason == ""


def test_can_code_triage_does_not_infer_from_dimensions():
    """Triage does not resolve image purpose from dimensions alone."""
    packet = EvidencePacket(
        finding_id="FIND-IMG-001",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://example.com",
        target_html='<img src="spacer.gif" width="1" height="1">',
    )
    result = can_code_triage(packet)
    assert result is None


def test_classify_image_purpose_with_vision():
    """Vision model classifies remaining image crops into decorative/informative/needs_human."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    mock_resp = {
        "classification": "decorative",
        "confidence": 0.95,
        "reason": "Image contains abstract geometric blue waves with no text or semantic meaning.",
        "suggested_alt": None,
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_resp))

    decision = classify_image_purpose(
        caller=wrapper,
        html='<img src="waves.png" alt="" class="hero-bg">',
        crop_b64=png_crop_b64(),
        rule_id="alt-text-quality",
        context="A decorative blue wave behind the homepage heading.",
    )

    assert isinstance(decision, ImagePurposeDecision)
    assert decision.classification == "decorative"
    assert decision.confidence == 0.95
    assert "abstract geometric" in decision.reason


def test_classify_image_purpose_no_crop_returns_needs_human():
    """When no crop is available, classify_image_purpose safely returns needs_human."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    decision = classify_image_purpose(
        caller=wrapper,
        html='<img src="unknown.png">',
        crop_b64=None,
    )
    assert decision.classification == "needs_human"
    assert decision.confidence is None
    assert decision.ai_status in {"BLOCKED", "ERROR"}
    assert "No sufficient image crop" in decision.reason


def test_image_pixels_without_context_are_not_classified():
    """Pixels alone do not assign image purpose when page context was not captured."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    custom_call = MagicMock(
        return_value=json.dumps(
            {
                "classification": "decorative",
                "confidence": 0.99,
                "reason": "The pixels look like an abstract pattern.",
            }
        )
    )
    wrapper.set_custom_caller(custom_call)

    decision = classify_image_purpose(
        caller=wrapper,
        html='<img src="pattern.svg" alt="">',
        crop_b64=png_crop_b64(),
        context="",
    )

    assert decision.classification == "needs_human"
    assert decision.confidence is None
    assert decision.ai_status in {"BLOCKED", "ERROR"}
    assert custom_call.call_count == 0


def test_triage_finding_with_vision_classifier():
    """triage_finding invokes vision purpose classifier for image rules and labels AI-suggested."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    mock_resp = {
        "classification": "informative",
        "confidence": 0.92,
        "reason": "Image is a chart showing quarterly revenue growth with specific data points.",
        "suggested_alt": "Quarterly revenue chart for 2026",
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_resp))

    from a11y_audit.ai.schemas import ComputedProperties

    packet = EvidencePacket(
        finding_id="FIND-IMG-002",
        wcag="1.1.1",
        rule="alt-text-quality",
        page_url="https://example.com/reports",
        target_html='<img src="chart.png" alt="">',
        ancestor_chain=["html", "body", "main", "div"],
        surrounding_text="Quarterly revenue by year, shown in a bar chart.",
        computed=ComputedProperties(
            color="rgb(0,0,0)",
            parent_text_color="rgb(255,255,255)",
            role="img",
            accessible_name="",
        ),
        screenshot_crop_b64=png_crop_b64(),
    )

    res = triage_finding(wrapper, packet)
    assert res.verdict == "confirmed"
    assert res.source == "AI-suggested"
    assert res.confidence == 0.92
    assert "quarterly revenue" in res.reason


def test_decorative_image_suggestion_stays_pending_manual_review():
    """AI cannot turn a decorative suggestion into a dismissed finding."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "classification": "decorative",
                "confidence": 0.97,
                "reason": "The supplied crop shows a texture beside a named link.",
            }
        )
    )
    packet = EvidencePacket(
        finding_id="F-DECORATIVE-REVIEW",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://example.test/home",
        target_html='<a href="/home"><img src="/texture.svg" alt=""></a>',
        ancestor_chain=["main", "a"],
        surrounding_text="Home",
        computed=ComputedProperties(
            accessible_name="Home",
            role="img",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(255, 255, 255)",
            parent_link_button_name="Home",
            is_inside_text_block=False,
            is_inside_nav_or_footer=False,
        ),
        screenshot_crop_b64=png_crop_b64(),
    )

    decision = triage_finding(wrapper, packet)

    assert decision.verdict == "needs_human"
    assert decision.confidence == 0.97
    assert decision.model_name
    assert "Manually verify" in decision.reason


@pytest.mark.parametrize("control", ["button", "a"])
def test_unnamed_functional_menu_image_stays_open_p2(control: str) -> None:
    """An empty-alt image that alone labels a link/button cannot be dismissed."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    ai_call = MagicMock(
        return_value=json.dumps(
            {
                "classification": "decorative",
                "confidence": 0.99,
                "reason": "The crop looks like a simple icon.",
            }
        )
    )
    wrapper.set_custom_caller(ai_call)
    markup = (
        f'<{control} id="menu-control"><img id="menu" src="/assets/navbar.svg" alt=""></{control}>'
    )
    packet = EvidencePacket(
        finding_id="A11Y-131-MENU",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://fixture.test/",
        target_html=markup,
        ancestor_chain=["img#menu", f"{control}#menu-control", "nav"],
        computed=ComputedProperties(
            role="img",
            accessible_name="",
            parent_link_button_name="",
        ),
        screenshot_crop_b64=png_crop_b64(),
    )

    triage = triage_finding(wrapper, packet)
    assert triage.verdict == "needs_human"
    assert triage.suggested_severity == "high"
    assert ai_call.call_count == 0

    finding = {
        "public_id": packet.finding_id,
        "selector": "#menu",
        "status": "OPEN",
        "severity": "LOW",
        "priority": "P4",
    }
    active, false_positives, _ = route_triaged_findings([finding], {packet.finding_id: triage})
    assert not any(item.get("selector") == "#menu" for item in false_positives)
    assert any(
        item.get("selector") == "#menu"
        and item.get("status") == "OPEN"
        and item.get("priority") in {"P1", "P2"}
        for item in active
    )


def test_vision_decorative_answer_is_overridden_after_ai_call(monkeypatch) -> None:
    """A late functional-control guard overrides a decorative model response."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "classification": "decorative",
                "confidence": 0.99,
                "reason": "The icon appears decorative.",
            }
        )
    )
    markup = '<button><img id="menu" src="/assets/navbar.svg" alt=""></button>'
    monkeypatch.setattr(
        "a11y_audit.ai.decorative.is_unnamed_image_control",
        MagicMock(side_effect=[False, True]),
    )
    decision = classify_image_purpose(
        wrapper,
        html=markup,
        crop_b64=png_crop_b64(),
        context="Navigation menu control",
        evidence_metadata={"ancestor_chain": ["img#menu", "button"]},
    )
    assert decision.classification == "functional"
    assert decision.confidence is None
    assert "Keep the finding open" in decision.reason


@pytest.mark.parametrize(
    "markup",
    [
        '<button aria-label="Menu"><img id="menu" src="/assets/navbar.svg" alt=""></button>',
        '<a aria-labelledby="menu-name"><img id="menu" src="/assets/navbar.svg" alt=""></a>',
        '<button title="Menu"><img id="menu" src="/assets/navbar.svg" alt=""></button>',
        '<button>Menu<img id="menu" src="/assets/navbar.svg" alt=""></button>',
    ],
)
def test_named_control_does_not_trigger_unnamed_functional_guard(markup: str) -> None:
    """A visible label or explicit naming attribute remains respected."""
    from a11y_audit.ai.decorative import is_unnamed_image_control

    assert not is_unnamed_image_control(markup)


def test_review_queue_keeps_functional_menu_image_open_without_ai(tmp_path: Path) -> None:
    """The manual image queue cannot auto-dismiss an unnamed functional image."""
    conn = init_db(tmp_path / "functional_image_queue.db")
    scan_id = create_scan(conn, ["https://fixture.test/"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://fixture.test/")
    markup = '<button><img id="menu" src="/assets/navbar.svg" alt=""></button>'
    detail = {
        "html": markup,
        "alt": "",
        "role": "img",
        "parent_accessible_name": "",
        "ancestor_chain": ["img#menu", "button"],
        "screenshot_crop_b64": png_crop_b64(),
        "surrounding_text": "",
    }
    check_id = add_check_result(
        conn, page_id, "image-alt", "NEEDS_REVIEW", None, json.dumps(detail), "1.1.1"
    )
    caller = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    ai_call = MagicMock(return_value=json.dumps({"classification": "decorative"}))
    caller.set_custom_caller(ai_call)

    stats = classify_review_queue_images(conn, scan_id, caller)
    row = conn.execute(
        "SELECT result, detail FROM check_results WHERE id = ?", (check_id,)
    ).fetchone()
    stored_detail = json.loads(row["detail"])
    assert row["result"] == "NEEDS_REVIEW"
    assert stored_detail["ai_classification"] == "functional"
    assert stats["needs_human"] == 1
    assert ai_call.call_count == 0
    conn.close()


def test_low_image_confidence_is_not_reported_as_supported():
    """Image classification below the threshold is left for manual review."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "classification": "informative",
                "confidence": 0.62,
                "reason": "The crop may show a person.",
            }
        )
    )
    packet = EvidencePacket(
        finding_id="F-LOW-CONFIDENCE",
        wcag="1.1.1",
        rule="image-alt",
        page_url="https://example.test/team",
        target_html='<img src="/staff.jpg" alt="">',
        ancestor_chain=["main", "figure"],
        surrounding_text="Our team",
        computed=ComputedProperties(
            accessible_name="",
            role="img",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(255, 255, 255)",
            is_inside_text_block=True,
            is_inside_nav_or_footer=False,
        ),
        screenshot_crop_b64=png_crop_b64(),
    )

    decision = triage_finding(wrapper, packet)

    assert decision.verdict == "needs_human"
    assert decision.confidence == 0.62
    assert "confidence 0.62" in decision.reason


@pytest.mark.parametrize(
    ("classification", "criterion", "expected_verdict"),
    [("functional", "1.1.1", "confirmed"), ("text", "1.4.5", "needs_human")],
)
def test_functional_and_text_images_are_distinguished(
    classification: str, criterion: str, expected_verdict: str
) -> None:
    """Functional labels and embedded image text receive distinct AI treatment."""
    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "classification": classification,
                "confidence": 0.93,
                "reason": "Pixels show text inside an image used by a named component.",
            }
        )
    )
    packet = EvidencePacket(
        finding_id=f"F-{classification}",
        wcag=criterion,
        rule="image-alt" if criterion == "1.1.1" else "images-of-text",
        page_url="https://example.test/catalog",
        target_html='<a href="/item"><img src="/item.png" alt=""></a>',
        ancestor_chain=["main", "a"],
        surrounding_text="Open item",
        computed=ComputedProperties(
            accessible_name="Open item",
            role="img",
            text_decoration="none",
            color="rgb(0, 0, 0)",
            parent_text_color="rgb(255, 255, 255)",
            is_inside_text_block=False,
            is_inside_nav_or_footer=False,
        ),
        screenshot_crop_b64=png_crop_b64(),
    )

    decision = triage_finding(wrapper, packet)

    assert decision.verdict == expected_verdict


def test_classify_review_queue_images_reduces_queue(tmp_path: Path):
    """Dimensions do not resolve purpose; supplied image pixels remain reviewable."""
    db_path = tmp_path / "test_audit.db"
    conn = init_db(db_path)

    # Setup scan and page
    conn.execute("INSERT INTO scans (id, urls) VALUES (1, 'https://example.com')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.com')")

    dummy_crop = png_crop_b64()

    # 1. Tiny 1x1 image in manual review queue
    tiny_detail = {
        "html": '<img src="track.png" width="1" height="1">',
        "width": 1,
        "height": 1,
        "title": "Content image has empty alt text",
    }
    conn.execute(
        """
        INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail)
        VALUES (101, 1, 'alt-text-quality', '1.1.1', 'NEEDS_REVIEW', ?)
        """,
        (json.dumps(tiny_detail),),
    )

    # 2. Content image with empty alt and screenshot crop
    content_detail = {
        "html": '<img id="diagram" src="diagram.png?size=large" width="300" height="200">',
        "width": 300,
        "height": 200,
        "screenshot_crop_b64": dummy_crop,
        "surrounding_text": "Quarterly revenue chart in the investor report.",
        "heading_text": "Revenue",
        "title": "Content image has empty alt text",
    }
    conn.execute(
        """
        INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail)
        VALUES (102, 1, 'alt-text-quality', '1.1.1', 'NEEDS_REVIEW', ?)
        """,
        (json.dumps(content_detail),),
    )

    # 3. Image of text with screenshot crop
    iot_detail = {
        "html": '<img src="promo_banner.png" alt="sale">',
        "width": 450,
        "height": 120,
        "screenshot_crop_b64": dummy_crop,
        "surrounding_text": "Summer sale promotion.",
        "heading_text": "Summer Sale",
        "title": "Potential raster image of text requires review",
    }
    conn.execute(
        """
        INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail)
        VALUES (103, 1, 'images-of-text', '1.4.5', 'NEEDS_REVIEW', ?)
        """,
        (json.dumps(iot_detail),),
    )
    conn.commit()

    wrapper = AICallWrapper(AppConfig(vision_model="test-vision-model"))
    mock_responses = [
        {
            "classification": "decorative",
            "confidence": 0.90,
            "reason": "Background ornamental pattern divider.",
            "suggested_alt": None,
        },
        {
            "classification": "informative",
            "confidence": 0.94,
            "reason": "Banner contains raster text '50% OFF SUMMER SALE'.",
            "suggested_alt": "50% Off Summer Sale",
        },
    ]
    call_idx = 0

    def mock_caller(sys, user, img, schema):
        nonlocal call_idx
        resp = mock_responses[min(call_idx, len(mock_responses) - 1)]
        call_idx += 1
        return json.dumps(resp)

    wrapper.set_custom_caller(mock_caller)

    stats = classify_review_queue_images(conn, scan_id=1, caller=wrapper)

    assert stats["auto_decorative"] == 0
    assert stats["vision_classified"] == 2
    assert stats["needs_human"] == 1

    # Verify dimension-only image remains under manual review without an AI call.
    r101 = conn.execute("SELECT result, detail FROM check_results WHERE id = 101").fetchone()
    assert r101[0] == "NEEDS_REVIEW"
    d101 = json.loads(r101[1])
    assert d101["ai_classification"] == "needs_human"
    assert "No valid image crop" in d101["ai_reason"]
    assert d101["image_url"] == "track.png"
    assert d101["page_url"] == "https://example.com"

    # Verify check_result 102 was labeled AI-suggested decorative
    r102 = conn.execute(
        "SELECT result, detail, confidence FROM check_results WHERE id = 102"
    ).fetchone()
    d102 = json.loads(r102[1])
    assert d102["label"] == "AI-suggested"
    assert d102["ai_classification"] == "decorative"
    assert "Background ornamental pattern" in d102["ai_reason"]
    assert d102["is_ai_draft"] is True
    assert d102["image_url"] == "diagram.png?size=large"
    assert d102["stable_locator"] == "#diagram"
    assert d102["dimensions"] == {"width": 300, "height": 200}

    # Verify check_result 103 was labeled AI-suggested informative
    r103 = conn.execute(
        "SELECT result, detail, confidence FROM check_results WHERE id = 103"
    ).fetchone()
    d103 = json.loads(r103[1])
    assert d103["label"] == "AI-suggested"
    assert d103["ai_classification"] == "informative"
    assert "raster text" in d103["ai_reason"]


def test_human_accept_reject_and_report_rendering(tmp_path: Path):
    """Unbound legacy reviews remain stored without implying a bound current decision."""
    db_path = tmp_path / "test_report.db"
    conn = init_db(db_path)

    conn.execute("INSERT INTO scans (id, urls) VALUES (1, 'https://example.com')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.com')")

    # Insert review item with AI-suggested classification
    detail = {
        "html": '<img src="header_icon.png" alt="">',
        "title": "Content image has empty alt text",
        "description": "Image has empty alt text.",
        "is_ai_draft": True,
        "label": "AI-suggested",
        "ai_classification": "decorative",
        "ai_reason": "Visual ornament next to navigation header.",
        "human_check": "Confirm if header icon conveys meaning.",
    }
    conn.execute(
        """
        INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail)
        VALUES (201, 1, 'alt-text-quality', '1.1.1', 'NEEDS_REVIEW', ?)
        """,
        (json.dumps(detail),),
    )
    conn.commit()

    # 1. Auditor accepts the AI-suggested classification
    log_human_decision(
        conn,
        review_id="201",
        decision="ACCEPT",
        reviewer="Larry Auditor",
        notes="Confirmed purely decorative floral flourish.",
    )

    decisions = get_human_decisions(conn)
    assert "201" in decisions
    assert decisions["201"]["decision"] == "ACCEPT"
    assert decisions["201"]["reviewer"] == "Larry Auditor"

    # Render report HTML
    html = render_report_html(conn, scan_id=1)
    assert "AI-suggested: decorative" in html
    assert "Visual ornament next to navigation header." in html
    assert "Auditor ACCEPT" not in html
    assert get_human_decisions(conn)["201"]["decision"] == "ACCEPT"
