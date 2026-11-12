"""Unit and integration tests for the AI layer: prompts, schemas, and glue code."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from a11y_audit.ai.call_wrapper import (
    AICallBudgetExceeded,
    AICallError,
    AICallWrapper,
)
from a11y_audit.ai.decorative import classify_decorative_vs_content
from a11y_audit.ai.ground_rules import GROUND_RULES, build_system_prompt
from a11y_audit.ai.manual_review import draft_manual_review_item, log_human_decision
from a11y_audit.ai.schemas import (
    AISeverityProposal,
    ClusterRootCauseResult,
    ComputedProperties,
    DecorativeVsContentDecision,
    EvidencePacket,
    KeyboardToolBugAssessment,
    ManualReviewDraft,
    TriageResult,
    ValidatedFixSuggestion,
)
from a11y_audit.ai.tool_bug import (
    interpret_keyboard_trace,
    looks_like_tool_bug,
    retest_keyboard,
)
from a11y_audit.ai.triage import route_triaged_findings, triage_finding
from a11y_audit.db.models import init_db
from a11y_audit.decision.clustering import (
    cluster_findings_by_root_cause,
    deduplicate_evidence_rows,
    precluster_in_code,
)
from a11y_audit.decision.severity_rubric import (
    calculate_priority_from_proposal,
)
from a11y_audit.evidence.packet import (
    build_evidence_packet,
    capture_padded_screenshot_b64,
)
from a11y_audit.remediation.validated_fix import (
    contrast_ratio,
    passing_colors,
    propose_fix,
    validate_fix,
)
from a11y_audit.report.builder import render_report_html
from tests.helpers import png_crop_b64

# ---------------------------------------------------------------------------
# Section 0 & 9: Ground Rules, Metadata, Caching, Budget, Retries
# ---------------------------------------------------------------------------


def test_ground_rules_in_system_prompt():
    """Ground rules are present at the beginning of every system prompt."""
    sys_prompt = build_system_prompt("Specific task instruction.")
    assert GROUND_RULES in sys_prompt
    assert "You NEVER declare\nWCAG or IAAP conformance" in sys_prompt
    assert sys_prompt.startswith("You are an assistant inside an accessibility pre-audit tool.")


def test_call_wrapper_success_and_metadata():
    """Valid JSON returns structured AICallResult with all required metadata fields."""
    wrapper = AICallWrapper(model="test-model")
    sample_data = {
        "verdict": "confirmed",
        "confidence": 0.95,
        "reason": "Contrast is 2.1:1 on dark background.",
        "missing_evidence": None,
        "suggested_severity": "high",
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(sample_data))

    res = wrapper.ask(
        system=GROUND_RULES,
        user_text="Check this element.",
        schema_cls=TriageResult,
        prompt_version="triage-v1",
    )

    assert isinstance(res.data, TriageResult)
    assert res.data.verdict == "confirmed"
    assert res.model == "test-model"
    assert res.prompt_version == "triage-v1"
    assert res.confidence == 0.95
    assert len(res.input_hash) == 64
    assert res.created_at is not None
    assert not res.cached
    assert not res.retried


def test_call_wrapper_caching_by_input_hash(tmp_path):
    """Identical input returns cached result without re-invoking the model backend."""
    db_conn = init_db(tmp_path / "cache.db")
    wrapper = AICallWrapper(conn=db_conn, model="test-model")

    call_count = 0

    def mock_backend(sys, user, img, schema):
        nonlocal call_count
        call_count += 1
        return json.dumps(
            {
                "verdict": "likely_false_positive",
                "confidence": 0.9,
                "reason": "Link is inside navigation bar.",
                "missing_evidence": None,
                "suggested_severity": "low",
            }
        )

    wrapper.set_custom_caller(mock_backend)

    res1 = wrapper.ask(GROUND_RULES, "Analyze element A", schema_cls=TriageResult)
    assert call_count == 1
    assert not res1.cached

    res2 = wrapper.ask(GROUND_RULES, "Analyze element A", schema_cls=TriageResult)
    assert call_count == 1  # Not incremented
    assert res2.cached
    assert res2.data.verdict == "likely_false_positive"
    db_conn.close()


def test_cache_key_separates_model_prompt_and_image_evidence(tmp_path):
    """Cache reuse requires identical model, prompt version, and visual evidence."""
    db_conn = init_db(tmp_path / "cache-evidence.db")
    calls = 0

    def backend(system, user, image, schema):
        nonlocal calls
        calls += 1
        return json.dumps(
            {
                "verdict": "confirmed",
                "confidence": 0.9,
                "reason": "Evidence was evaluated.",
                "missing_evidence": None,
                "suggested_severity": "medium",
            }
        )

    first = AICallWrapper(conn=db_conn, model="model-a")
    first.set_custom_caller(backend)
    first.ask(GROUND_RULES, "same element context", image_b64="crop-a", schema_cls=TriageResult)
    cached = first.ask(
        GROUND_RULES, "same element context", image_b64="crop-a", schema_cls=TriageResult
    )
    assert cached.cached

    first.ask(
        GROUND_RULES,
        "same element context",
        image_b64="crop-b",
        schema_cls=TriageResult,
    )
    first.ask(
        GROUND_RULES,
        "same element context",
        image_b64="crop-a",
        schema_cls=TriageResult,
        prompt_version="triage-v2",
    )
    second = AICallWrapper(conn=db_conn, model="model-b")
    second.set_custom_caller(backend)
    second.ask(
        GROUND_RULES,
        "same element context",
        image_b64="crop-a",
        schema_cls=TriageResult,
    )

    assert calls == 4
    db_conn.close()


def test_call_wrapper_retries_once_on_malformed_json():
    """Malformed output triggers exactly one retry before succeeding."""
    wrapper = AICallWrapper(model="test-model")
    attempts = 0

    def mock_backend(sys, user, img, schema):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return "This is not valid json {"
        return json.dumps(
            {
                "verdict": "confirmed",
                "confidence": 0.88,
                "reason": "Alt text is generic.",
                "missing_evidence": None,
                "suggested_severity": "medium",
            }
        )

    wrapper.set_custom_caller(mock_backend)
    res = wrapper.ask(GROUND_RULES, "Analyze image", schema_cls=TriageResult)
    assert attempts == 2
    assert res.retried
    assert res.data.verdict == "confirmed"


def test_call_wrapper_fails_after_retry_if_still_malformed():
    """Two consecutive malformed outputs raise AICallError."""
    wrapper = AICallWrapper(model="test-model")
    wrapper.set_custom_caller(lambda sys, user, img, schema: "not json at all")

    with pytest.raises(AICallError, match="Model failed to produce valid JSON schema"):
        wrapper.ask(GROUND_RULES, "Analyze", schema_cls=TriageResult)


def test_call_wrapper_enforces_budget_and_spend_cap():
    """Inference calls exceeding max_calls or spend cap raise AICallBudgetExceeded."""
    wrapper = AICallWrapper(max_calls=2, spend_cap_dollars=1.0)
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "verdict": "confirmed",
                "confidence": 0.9,
                "reason": "Issue confirmed.",
                "missing_evidence": None,
                "suggested_severity": "low",
            }
        )
    )

    wrapper.ask(GROUND_RULES, "Call 1", schema_cls=TriageResult)
    wrapper.ask(GROUND_RULES, "Call 2", schema_cls=TriageResult)

    with pytest.raises(AICallBudgetExceeded, match="Scan inference budget exceeded"):
        wrapper.ask(GROUND_RULES, "Call 3", schema_cls=TriageResult)


def test_call_wrapper_batch_helper():
    """ask_batch processes a sequence of requests."""
    wrapper = AICallWrapper()
    wrapper.set_custom_caller(
        lambda sys, user, img, schema: json.dumps(
            {
                "verdict": "confirmed",
                "confidence": 0.89,
                "reason": "Confirmed defect.",
                "missing_evidence": None,
                "suggested_severity": "medium",
            }
        )
    )

    requests = [
        {"user_text": "Item 1", "schema_cls": TriageResult},
        {"user_text": "Item 2", "schema_cls": TriageResult},
    ]
    results = wrapper.ask_batch(requests)
    assert len(results) == 2
    assert results[0].data.verdict == "confirmed"
    assert results[1].data.verdict == "confirmed"


# ---------------------------------------------------------------------------
# Section 1: Evidence Packet
# ---------------------------------------------------------------------------


def test_evidence_packet_model_schema():
    """EvidencePacket model adheres to the exact specification."""
    packet = EvidencePacket(
        finding_id="A11Y-2026-000158",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.com/about-us",
        target_html='<a href="/x" class="nav-link">About</a>',
        ancestor_chain=["a.nav-link", "li", "ul.menu", "header"],
        surrounding_text="About our company team.",
        computed=ComputedProperties(
            accessible_name="About",
            role="link",
            text_decoration="none",
            color="rgb(255,255,255)",
            parent_text_color="rgb(255,255,255)",
            is_inside_text_block=False,
            is_inside_nav_or_footer=True,
        ),
        screenshot_crop_b64=png_crop_b64(),
    )
    p_dict = packet.model_dump()
    assert p_dict["finding_id"] == "A11Y-2026-000158"
    assert p_dict["computed"]["is_inside_nav_or_footer"] is True
    assert p_dict["computed"]["is_inside_text_block"] is False


def test_build_evidence_packet_with_mock_page():
    """build_evidence_packet extracts computed properties and ancestor chain from page."""
    mock_page = MagicMock()
    mock_page.url = "https://example.com/test"
    mock_page.evaluate.return_value = {
        "ancestor_chain": ["a.btn", "nav", "body"],
        "surrounding_text": "Navigation Menu",
        "computed": {
            "accessible_name": "Sign In",
            "role": "link",
            "text_decoration": "underline",
            "color": "rgb(0,0,0)",
            "parent_text_color": "rgb(255,255,255)",
            "is_inside_text_block": False,
            "is_inside_nav_or_footer": True,
        },
        "target_html": '<a href="/login" class="btn">Sign In</a>',
    }
    # Mock locator for screenshot
    mock_locator = MagicMock()
    mock_locator.is_visible.return_value = False
    mock_page.locator.return_value.first = mock_locator
    mock_page.locator.return_value.count.return_value = 1

    packet = build_evidence_packet(
        mock_page,
        finding_id="FIND-101",
        wcag="1.4.1",
        rule="color-alone",
        selector="a.btn",
    )
    assert packet.finding_id == "FIND-101"
    assert packet.computed.accessible_name == "Sign In"
    assert packet.computed.is_inside_nav_or_footer is True
    assert packet.ancestor_chain == ["a.btn", "nav", "body"]


@pytest.mark.parametrize("selector", ["", "body", "html", ":root", "*"])
def test_page_level_selectors_do_not_capture_whole_page(selector):
    """Page-level findings must not produce misleading whole-page screenshot evidence."""
    mock_page = MagicMock()

    assert capture_padded_screenshot_b64(mock_page, selector) is None
    mock_page.screenshot.assert_not_called()


# ---------------------------------------------------------------------------
# Section 3: Tool-Bug Detector (Keyboard-Reachable / Keyboard-Trap)
# ---------------------------------------------------------------------------


def test_looks_like_tool_bug_heuristic():
    """Identical selector failing on 100% of pages triggers tool bug suspicion."""
    findings_cross_page = [
        {"page": "p1", "selector": "#skip-link"},
        {"page": "p2", "selector": "#skip-link"},
        {"page": "p3", "selector": "#skip-link"},
    ]
    # 3 total pages, same selector on all 3 -> tool bug suspected
    assert looks_like_tool_bug(findings_cross_page, total_pages=3) is True

    # Single finding on a 5-page site -> NOT a tool bug
    single_finding = [{"page": "p1", "selector": "#menu-button"}]
    assert looks_like_tool_bug(single_finding, total_pages=5) is False


def test_retest_keyboard_trace_collection():
    """retest_keyboard presses Tab and logs document.activeElement entries."""
    mock_page = MagicMock()
    mock_page.evaluate.side_effect = [
        "A#skip-nav|skip-link",
        "BUTTON#menu|btn",
        "INPUT#search|input",
    ]

    trace = retest_keyboard(mock_page, max_tabs=3)
    assert len(trace) == 3
    assert trace[0] == "A#skip-nav|skip-link"
    assert trace[1] == "BUTTON#menu|btn"
    assert trace[2] == "INPUT#search|input"


def test_interpret_keyboard_trace_assessment():
    """interpret_keyboard_trace sends trace and claim to model and validates schema."""
    wrapper = AICallWrapper()
    mock_assessment = {
        "claim_supported": "no",
        "explanation": (
            "ActiveElement advanced to input controls then reached body; "
            "skip link is hidden until focused."
        ),
        "likely_tool_artifact": True,
        "recommended_retest": None,
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_assessment))

    trace = ["A#skip-nav|skip-link", "A#home|nav-link", "BODY|"]
    assessment = interpret_keyboard_trace(
        wrapper,
        claim="Keyboard unreachable: skip nav link was not focused.",
        trace=trace,
    )

    assert isinstance(assessment, KeyboardToolBugAssessment)
    assert assessment.claim_supported == "no"
    assert assessment.likely_tool_artifact is True


# ---------------------------------------------------------------------------
# Section 4: Decorative vs Content (Contrast Findings)
# ---------------------------------------------------------------------------


def test_classify_decorative_vs_content():
    """classify_decorative_vs_content distinguishes decorative lettering from content."""
    wrapper = AICallWrapper()
    mock_decision = {
        "classification": "decorative",
        "confidence": 0.94,
        "reason": "Text is a faint watermark background motif repeating the company logo.",
        "if_decorative_fix": 'add aria-hidden="true" and change h2 to div',
        "if_content_fix_needed": False,
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_decision))

    decision = classify_decorative_vs_content(
        wrapper,
        html='<span class="watermark">BACKGROUND</span>',
        fg_color="rgba(0,0,0,0.1)",
        bg_color="#ffffff",
        context="header background banner",
    )

    assert isinstance(decision, DecorativeVsContentDecision)
    assert decision.classification == "decorative"
    assert decision.confidence == 0.94
    assert decision.if_content_fix_needed is False
    assert 'aria-hidden="true"' in (decision.if_decorative_fix or "")


# ---------------------------------------------------------------------------
# Section 5: Fix Generation with a Validation Loop
# ---------------------------------------------------------------------------


def test_contrast_ratio_wcag_formula():
    """WCAG relative luminance and contrast ratio calculations."""
    # Black on white: 21:1
    assert contrast_ratio("#000000", "#ffffff") == 21.0
    # White on black: 21:1
    assert contrast_ratio("#ffffff", "#000000") == 21.0
    # Same color: 1:1
    assert contrast_ratio("#ffffff", "#ffffff") == 1.0

    # Named colors
    ratio_blue_white = contrast_ratio("blue", "white")
    assert ratio_blue_white > 8.0


def test_passing_colors_computed_in_code():
    """passing_colors computes candidate palette meeting minimum ratio."""
    # On white background (#ffffff), dark colors pass 4.5:1
    candidates = passing_colors("#ffffff", min_ratio=4.5)
    assert len(candidates) > 0
    for color in candidates:
        assert contrast_ratio(color, "#ffffff") >= 4.5

    # On black background, light colors pass
    candidates_dark = passing_colors("#000000", min_ratio=4.5)
    for color in candidates_dark:
        assert contrast_ratio(color, "#000000") >= 4.5


def test_propose_fix_generation():
    """propose_fix prompts model for smallest fix and live js_patch."""
    wrapper = AICallWrapper()
    mock_fix = {
        "fix_type": "attribute",
        "before": '<img src="icon.png">',
        "after": '<img src="icon.png" alt="" aria-hidden="true">',
        "js_patch": 'document.querySelector("img.icon").setAttribute("alt", "");',
        "explanation": "Add alt='' to purely decorative icon.",
        "risk": "none",
        "verification_status": "unverified",
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_fix))

    fix = propose_fix(
        wrapper,
        html='<img class="icon" src="icon.png">',
        rule="image-alt",
        ancestor_chain=["button", "nav"],
        framework_guess="React",
    )
    assert isinstance(fix, ValidatedFixSuggestion)
    assert fix.fix_type == "attribute"
    assert fix.verification_status == "unverified"
    assert "js_patch" in fix.model_dump()


def test_validate_fix_marks_verified_by_rescan():
    """validate_fix applies patch in Playwright and updates verification status."""
    mock_page = MagicMock()
    mock_page.url = "https://example.com"
    ai_fix = ValidatedFixSuggestion(
        fix_type="attribute",
        before='<img src="icon.png">',
        after='<img src="icon.png" alt="">',
        js_patch='document.querySelector("img").setAttribute("alt", "");',
        explanation="Added alt attribute.",
        risk="none",
        verification_status="unverified",
    )

    # Mock axe JSON explicitly reporting that this rule passed on the target.
    mock_axe = MagicMock()
    mock_axe.return_value = {
        "violations": [],
        "incomplete": [],
        "passes": [{"id": "image-alt", "nodes": [{"target": ["img"]}]}],
        "inapplicable": [],
    }

    verified = validate_fix(
        mock_page,
        url="https://example.com",
        selector="img",
        rule="image-alt",
        ai_fix=ai_fix,
        axe_runner=mock_axe,
    )
    assert verified.verification_status == "verified_by_rescan"
    mock_page.evaluate.assert_called_once_with(ai_fix.js_patch)


@pytest.mark.parametrize(
    ("obscured_after_patch", "expected_status"),
    [(False, "verified_by_rescan"), (True, "unverified")],
)
def test_focus_obscured_fix_requires_live_hit_test(
    obscured_after_patch: bool, expected_status: str
) -> None:
    """Focus-obscured remediation is verified only when post-patch hit testing passes."""
    mock_page = MagicMock()
    mock_page.url = "https://example.test/page"
    target = mock_page.locator.return_value.first
    target.count.return_value = 1
    target.is_visible.return_value = True
    mock_page.evaluate.side_effect = [None, obscured_after_patch]
    fix = ValidatedFixSuggestion(
        fix_type="css",
        before="",
        after="scroll-margin-top: 80px",
        js_patch="document.documentElement.dataset.retest = 'true'",
        explanation="Prevent focus from being hidden behind a sticky overlay.",
        risk="none",
        verification_status="unverified",
    )

    result = validate_fix(
        mock_page,
        url=mock_page.url,
        selector="#primary-action",
        rule="focus-not-obscured",
        ai_fix=fix,
    )

    assert result.verification_status == expected_status
    target.focus.assert_called_once_with()
    assert mock_page.evaluate.call_count == 2


# ---------------------------------------------------------------------------
# Section 6: Severity Rubric (AI proposes, code decides)
# ---------------------------------------------------------------------------


def test_severity_rubric_deterministic_scoring():
    """Section 6 rubric calculates P1-P4 priority deterministically."""
    # P1: Blocks task (3) + on critical flow (2) + single tech (0) + 1 page (0) = 5? Wait:
    # Score rubric:
    # +3 if blocks_task else 1
    # +2 if on_critical_flow else 0
    # +1 if affects_assistive_tech == 'multiple' else 0
    # +1 if page_count >= 10 else 0
    # P1 >= 6; P2 >= 4; P3 >= 2; else P4

    # Case 1: blocks_task (3) + critical_flow (2) + multiple (1) = 6 -> P1
    p1_proposal = AISeverityProposal(
        blocks_task=True,
        affects_assistive_tech="multiple",
        on_critical_flow=True,
        rationale="Blocks checkout for all assistive tech users.",
    )
    assert calculate_priority_from_proposal(p1_proposal, page_count=1) == "P1"

    # Case 2: blocks_task (3) + critical_flow (2) + screen_reader (0) = 5 -> P2
    p2_proposal = AISeverityProposal(
        blocks_task=True,
        affects_assistive_tech="screen_reader",
        on_critical_flow=True,
        rationale="Blocks submit button on contact form.",
    )
    assert calculate_priority_from_proposal(p2_proposal, page_count=1) == "P2"

    # Case 3: not blocking (1) + not critical (0) + multiple (1) = 2 -> P3
    p3_proposal = AISeverityProposal(
        blocks_task=False,
        affects_assistive_tech="multiple",
        on_critical_flow=False,
        rationale="Minor spacing issue on footer links.",
    )
    assert calculate_priority_from_proposal(p3_proposal, page_count=2) == "P3"

    # Case 4: not blocking (1) + not critical (0) + single tech (0) + <10 pages = 1 -> P4
    p4_proposal = AISeverityProposal(
        blocks_task=False,
        affects_assistive_tech="low_vision",
        on_critical_flow=False,
        rationale="Cosmetic defect on blog post.",
    )
    assert calculate_priority_from_proposal(p4_proposal, page_count=3) == "P4"

    # High page count boosts score:
    assert calculate_priority_from_proposal(p4_proposal, page_count=12) == "P3"


# ---------------------------------------------------------------------------
# Section 7: Cluster Duplicates by Root Cause
# ---------------------------------------------------------------------------


def test_precluster_in_code_and_evidence_dedup():
    """precluster_in_code groups by rule, component, and HTML shape."""
    findings = [
        {
            "id": "1",
            "rule_id": "image-alt",
            "component_id": "card",
            "dom_snippet": '<img src="a.jpg" class="avatar">',
        },
        {
            "id": "2",
            "rule_id": "image-alt",
            "component_id": "card",
            "dom_snippet": '<img src="b.jpg" class="avatar">',
        },
        {
            "id": "3",
            "rule_id": "color-contrast",
            "component_id": "footer",
            "dom_snippet": '<a href="/terms">Terms</a>',
        },
    ]

    clusters = precluster_in_code(findings)
    assert len(clusters) == 2

    # Deduplicate identical evidence rows
    evidence_rows = [
        {"evidence_type": "html", "sha256": "abc1234", "content": "<div></div>"},
        {"evidence_type": "html", "sha256": "abc1234", "content": "<div></div>"},
        {"evidence_type": "screenshot", "sha256": "def5678", "content": "crop"},
    ]
    deduped = deduplicate_evidence_rows(evidence_rows)
    assert len(deduped) == 2


def test_cluster_findings_by_root_cause_model():
    """cluster_findings_by_root_cause returns unified groups and single fix."""
    wrapper = AICallWrapper()
    mock_cluster_res = {
        "groups": [
            {
                "title": "Team card links have no accessible name",
                "finding_ids": ["A11Y-01", "A11Y-02"],
                "root_cause": (
                    "The TeamCard component renders icon-only anchor tags without aria-label."
                ),
                "single_fix": (
                    "Add aria-label={member.name} to the card anchor wrapper in TeamCard.tsx."
                ),
                "related_wcag": ["2.4.4", "4.1.2"],
            }
        ]
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_cluster_res))

    findings = [
        {"public_id": "A11Y-01", "selector": ".card:nth-child(1) a", "rule_id": "link-name"},
        {"public_id": "A11Y-02", "selector": ".card:nth-child(2) a", "rule_id": "link-name"},
    ]
    res = cluster_findings_by_root_cause(wrapper, findings)
    assert isinstance(res, ClusterRootCauseResult)
    assert len(res.groups) == 1
    assert res.groups[0].title == "Team card links have no accessible name"
    assert res.groups[0].finding_ids == ["A11Y-01", "A11Y-02"]


# ---------------------------------------------------------------------------
# Section 2: Triage of Noisy Heuristics & Routing
# ---------------------------------------------------------------------------


def test_triage_finding_and_routing():
    """High-confidence likely_false_positive is routed to collapsed section without deletion."""
    wrapper = AICallWrapper()
    mock_triage = {
        "verdict": "likely_false_positive",
        "confidence": 0.92,
        "reason": (
            "1.4.1 does not apply: link is located inside top navigation bar, evident from layout."
        ),
        "missing_evidence": None,
        "suggested_severity": "low",
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_triage))

    packet = EvidencePacket(
        finding_id="A11Y-001",
        wcag="1.4.1",
        rule="color-alone",
        page_url="https://example.com",
        target_html='<a href="/about" class="nav-link">About</a>',
        ancestor_chain=["header", "nav", "a.nav-link"],
        surrounding_text="About Us",
        computed=ComputedProperties(
            accessible_name="About",
            role="link",
            text_decoration="none",
            color="rgb(255, 255, 255)",
            parent_text_color="rgb(255, 255, 255)",
            is_inside_nav_or_footer=True,
            is_inside_text_block=False,
        ),
    )
    triage = triage_finding(wrapper, packet)
    assert triage.verdict == "likely_false_positive"
    # Code-rule dismissals carry source=code-rule and no confidence per design requirements
    if triage.source == "code-rule":
        assert triage.confidence is None
    else:
        assert triage.confidence >= 0.85

    findings = [
        {"public_id": "A11Y-001", "title": "Link color alone"},
        {"public_id": "A11Y-002", "title": "Missing form label"},
    ]
    triage_map = {"A11Y-001": triage}

    active, false_positives, _ai_errs = route_triaged_findings(
        findings, triage_map, confidence_threshold=0.85
    )

    assert len(active) == 1
    assert active[0]["public_id"] == "A11Y-002"
    assert len(false_positives) == 1
    assert false_positives[0]["public_id"] == "A11Y-001"
    assert false_positives[0]["triage_verdict"] == "likely_false_positive"


# ---------------------------------------------------------------------------
# Section 8: Draft Manual Review Items & Human Confirmation
# ---------------------------------------------------------------------------


def test_draft_manual_review_and_logging(tmp_path):
    """draft_manual_review_item returns test steps; log_human_decision records confirmation."""
    wrapper = AICallWrapper()
    mock_draft = {
        "observations": [
            "Link text is 'Read more'",
            "Card contains heading 'Annual Impact Report 2026'",
        ],
        "suspected_problem": "Link text alone is ambiguous out of context.",
        "human_check": (
            "1. Open screen reader.\n"
            "2. Navigate by links list.\n"
            "3. Verify if link destination is announced with heading context."
        ),
        "suggested_status_for_human": "likely_issue",
    }
    wrapper.set_custom_caller(lambda sys, user, img, schema: json.dumps(mock_draft))

    evidence = {
        "html": '<a href="/report">Read more</a>',
        "accessible_name": "Read more",
        "surrounding_text": "Annual Impact Report 2026",
    }
    draft = draft_manual_review_item(
        wrapper,
        sc_number="2.4.4",
        sc_title="Link Purpose (In Context)",
        evidence=evidence,
    )

    assert isinstance(draft, ManualReviewDraft)
    assert len(draft.observations) == 2
    assert "screen reader" in draft.human_check

    # Log human auditor decision
    db_conn = init_db(tmp_path / "review.db")
    log_human_decision(
        db_conn,
        review_id="REV-2026-001",
        decision="ACCEPT",
        reviewer="Larry Auditor",
        notes="Confirmed that link lacks context in Rotor.",
    )

    row = db_conn.execute("SELECT * FROM human_review_decisions").fetchone()
    assert row is not None
    assert row["decision"] == "ACCEPT"
    assert row["reviewer"] == "Larry Auditor"
    db_conn.close()


# ---------------------------------------------------------------------------
# Report Integration: Collapsed False Positives & Status Labels
# ---------------------------------------------------------------------------


def test_report_renders_false_positives_and_fix_status(tmp_path):
    """Report template displays collapsed false positives and verified_by_rescan badges."""
    db_conn = init_db(tmp_path / "report_test.db")
    from a11y_audit.db.repo import add_finding

    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, "https://example.com"))
    page_id = cur.lastrowid

    cur.execute(
        "INSERT INTO check_results (page_id, rule_id, result, criterion) VALUES (?, ?, ?, ?)",
        (page_id, "color-alone", "FAIL", "1.4.1"),
    )
    cr_id = cur.lastrowid

    # Active finding
    cur.execute(
        """INSERT INTO findings
           (public_id, check_result_id, fingerprint, title, status,
            severity, priority, wcag_criterion)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        ("A11Y-01", cr_id, "fp1", "Active finding", "OPEN", "HIGH", "P2", "1.4.1"),
    )

    # Explicit canonical false-positive disposition; legacy hints alone are advisory.
    add_finding(
        db_conn, fingerprint="fp2", title="Nav link color", public_id="A11Y-02",
        check_result_id=cr_id, status="FALSE_POSITIVE", severity="LOW", priority="P4",
        wcag_criterion="1.4.1",
    )
    db_conn.commit()

    rendered = render_report_html(db_conn, scan_id)
    assert "Likely false positives" in rendered
    assert "A11Y-02" in rendered
    assert "A11Y-01" in rendered
    db_conn.close()


def test_run_scan_full_ai_mode(tmp_path):
    """Verify run_scan executes end-to-end in full AI mode without error."""
    from unittest.mock import patch

    from a11y_audit.config import load_config
    from a11y_audit.scan import run_scan

    cfg = load_config()
    cfg.database_path = str(tmp_path / "audit.db")
    out_dir = tmp_path / "scan_out"

    with (
        patch("a11y_audit.scan.discover", return_value=["https://example.com"]),
        patch("a11y_audit.scan.chromium_context"),
        patch("a11y_audit.scan.load_page") as mock_load,
        patch("a11y_audit.scan._run_deterministic", return_value={}),
        patch("urllib.request.urlopen") as mock_http,
    ):
        mock_page = MagicMock()
        mock_page.title.return_value = "Example Domain"
        mock_page.url = "https://example.com"
        mock_page.evaluate.return_value = ""
        mock_load.return_value = mock_page

        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(
            {
                "message": {
                    "content": json.dumps(
                        {
                            "verdict": "likely_false_positive",
                            "confidence": 0.95,
                            "reason": "Navigation link evident from context.",
                            "missing_evidence": None,
                            "suggested_severity": "low",
                        }
                    )
                }
            }
        ).encode("utf-8")
        mock_http.return_value.__enter__.return_value = mock_resp

        result = run_scan(
            ["https://example.com"],
            cfg,
            authorized={"example.com"},
            output_dir=out_dir,
            mode="full",
        )
        assert result.scan_id is not None
