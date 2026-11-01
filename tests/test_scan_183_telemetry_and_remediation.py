"""Tests covering Scan #183 fixes: AI telemetry reconciliation, accessible-name remediation,
focus-not-obscured validation, and standardized severity rubric.
"""

from __future__ import annotations

from typing import Any

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.db.models import init_db
from a11y_audit.decision.severity_rubric import evaluate_element_rubric
from a11y_audit.remediation.suggest import _specific_fix_advice
from a11y_audit.remediation.templates import (
    check_enclosing_control_accessible_name,
    derive_accessible_link_name,
    derive_image_purpose_with_reliability,
    generate_rule_fix,
)
from a11y_audit.report.builder import _report_context

# ============================================================================
# Section A: AI Telemetry Reconciliation Tests
# ============================================================================


def test_ai_call_wrapper_telemetry_counters():
    """Verify AICallWrapper tracks lookups, hits, misses, attempts, retries, and successes."""
    wrapper = AICallWrapper(provider="mock")

    # Mock custom caller that fails on first attempt and succeeds on second
    attempt_count = 0

    def mock_backend(system: str, user_text: str, image_b64: Any, schema_cls: Any):
        nonlocal attempt_count
        attempt_count += 1
        if attempt_count == 1:
            return "invalid json output"
        return '{"result": "ok", "confidence": 0.95}'

    wrapper.set_custom_caller(mock_backend)

    # 1. First call: cache miss with 1 retry (2 attempts total)
    res = wrapper.ask(system="", user_text="Task 1")
    assert res.data == {"result": "ok", "confidence": 0.95}

    summary = wrapper.get_telemetry_summary()
    assert summary["cache_lookups"] == 1
    assert summary["cache_hits"] == 0
    assert summary["cache_misses"] == 1
    assert summary["requests_sent_to_provider"] == 2
    assert summary["total_retries"] == 1
    assert summary["successful_responses"] == 1

    # 2. Second call: identical prompt -> cache hit
    res_cached = wrapper.ask(system="", user_text="Task 1")
    assert res_cached.cached is True

    summary2 = wrapper.get_telemetry_summary()
    assert summary2["cache_lookups"] == 2
    assert summary2["cache_hits"] == 1
    assert summary2["cache_misses"] == 1
    # Requests sent to provider must not increase on cache hit
    assert summary2["requests_sent_to_provider"] == 2


def test_report_builder_telemetry_reconciliation(tmp_path):
    """Verify report builder accurately reconciles the Scan #183 telemetry metrics.

    Discrepancy explained: 348 cache lookups = 198 cache misses + 150 cache hits.
    The 198 cache misses required 250 inference attempts (including 52 retries).
    """
    conn = init_db(tmp_path / "telemetry_test.db")

    # Insert test scan (representing Scan #183)
    conn.execute(
        "INSERT INTO scans (id, created_at, urls, status, runtime_seconds) "
        "VALUES (183, '2026-10-26', 'https://neo.group', 'COMPLETED', 2151.5)"
    )
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 183, 'https://neo.group')")

    # Insert 150 cache hits into ai_runs
    for _ in range(150):
        conn.execute(
            """INSERT INTO ai_runs (scan_id, analyzer, rule_id, model_name, cache_hit,
                                   retried, latency_seconds, final_state)
               VALUES (183, 'triage', 'image-alt', 'qwen2.5:7b', 1, 0, 0.0, 'COMPLETED')"""
        )

    # Insert 198 cache misses (52 were retried, summing to 1661.3s latency)
    for i in range(198):
        retried = 1 if i < 52 else 0
        conn.execute(
            """INSERT INTO ai_runs (scan_id, analyzer, rule_id, model_name, cache_hit,
                                   retried, latency_seconds, final_state)
               VALUES (183, 'triage', 'image-alt', 'qwen2.5:7b', 0, ?, ?, 'COMPLETED')""",
            (retried, 1661.3 / 198),
        )
    conn.commit()

    timings = {
        "total_seconds": 2151.5,
        "ai_call_count": 250,
        "ai_cache_lookups": 348,
        "ai_cache_hits": 150,
        "ai_cache_misses": 198,
        "ai_requests_sent": 250,
        "ai_successful_responses": 198,
        "ai_total_retries": 52,
        "ai_stage_seconds": 1600.0,
    }

    report_data = _report_context(conn, 183, findings=[], inconclusive=[], timings=timings)

    ai_metrics = report_data["ai_metrics"]
    profile = report_data["scan_metrics"]["ai_request_profile"]

    # Verify reconciliation
    assert ai_metrics["cache_lookups"] == 348
    assert ai_metrics["cache_hits"] == 150
    assert ai_metrics["cache_misses"] == 198
    assert ai_metrics["inference_attempts"] == 250
    assert ai_metrics["retried_requests"] == 52
    assert ai_metrics["successful_responses"] == 198

    # Verify evaluation_engines header text on cover
    assert (
        "198 model queries [250 inference attempts incl. 52 retries], 150 cached"
        in report_data["evaluation_engines"]
    )

    # Verify explanation string in request profile
    explanation = profile["discrepancy_explanation"]
    assert "348 cache lookups comprised 150 cache hits and 198 cache misses" in explanation
    assert "250 model inference attempts (including 52 retries)" in explanation


# ============================================================================
# Section B: Accessible-Name Remediation Tests
# ============================================================================


def test_accessible_name_decorative_when_enclosing_control_already_named():
    """If the enclosing <a> or <button> already has a name, inner image is decorative."""
    # 1. Enclosing <a> with aria-label
    snippet_aria = (
        '<a href="/about" aria-label="About Our Company"><img src="/icons/about.svg"></a>'
    )
    has_name, name = check_enclosing_control_accessible_name(snippet_aria)
    assert has_name is True
    assert name == "About Our Company"

    fix_aria = generate_rule_fix(
        rule_id="image-alt",
        selector="a[aria-label='About Our Company'] > img",
        dom_snippet=snippet_aria,
    )
    assert 'alt=""' in fix_aria.after_code
    assert 'aria-hidden="true"' in fix_aria.after_code
    assert "already provides an accessible name" in fix_aria.recommended_change
    assert "decorative" in fix_aria.root_cause

    # 2. Enclosing <button> with visible text
    snippet_text = '<button type="button"><img src="/icons/download.svg"> Download PDF</button>'
    has_name2, name2 = check_enclosing_control_accessible_name(snippet_text)
    assert has_name2 is True
    assert "Download PDF" in name2


def test_accessible_name_reliable_destinations():
    """Verify specific destinations (LinkedIn, mailto, tel, X, YouTube) generate reliable names."""
    # LinkedIn
    linkedin_snip = (
        '<a href="https://www.linkedin.com/company/neogroup/"><img src="/in.svg" alt=""></a>'
    )
    purpose, is_reliable = derive_image_purpose_with_reliability(linkedin_snip, "a.linkedin")
    assert is_reliable is True
    assert purpose == "LinkedIn company profile"
    assert purpose != "Descriptive interactive control"

    # Mailto
    email_snip = '<a href="mailto:info@domain.com"><img src="/mail.svg" alt=""></a>'
    purpose_email, is_rel_email = derive_image_purpose_with_reliability(email_snip, "a.email")
    assert is_rel_email is True
    assert purpose_email == "Email info@domain.com"
    assert purpose_email != "Descriptive interactive control"

    # Tel
    tel_snip = '<a href="tel:+1-800-555-0199"><img src="/phone.svg" alt=""></a>'
    purpose_tel, is_rel_tel = derive_image_purpose_with_reliability(tel_snip, "a.phone")
    assert is_rel_tel is True
    assert purpose_tel == "Call +1-800-555-0199"

    # Twitter / X
    x_snip = '<a href="https://x.com/neogroup"><img src="/x.svg" alt=""></a>'
    purpose_x, is_rel_x = derive_image_purpose_with_reliability(x_snip, "a.x")
    assert is_rel_x is True
    assert purpose_x == "Visit our X profile"

    # YouTube
    yt_snip = '<a href="https://youtube.com/@neogroup"><img src="/yt.svg" alt=""></a>'
    purpose_yt, is_rel_yt = derive_image_purpose_with_reliability(yt_snip, "a.yt")
    assert is_rel_yt is True
    assert purpose_yt == "Visit our YouTube channel"

    # Link name derivative for links
    name, is_rel = derive_accessible_link_name(
        '<a href="https://linkedin.com/in/user"></a>', "a.linkedin"
    )
    assert is_rel is True
    assert "LinkedIn" in name


def test_accessible_name_unknown_destination_avoids_invented_text():
    """When destination is unknown/ambiguous, do NOT invent text and require manual review."""
    ambig_snippet = '<a href="#"><img src="/unknown.svg" alt=""></a>'
    purpose, is_reliable = derive_image_purpose_with_reliability(ambig_snippet, "a.unknown")
    assert is_reliable is False
    assert purpose == ""

    fix = generate_rule_fix(
        rule_id="image-alt",
        selector="a.unknown > img",
        dom_snippet=ambig_snippet,
    )
    assert "Descriptive interactive control" not in fix.recommended_change
    assert "conduct manual review" in fix.recommended_change
    assert "cannot be reliably determined" in fix.recommended_change


# ============================================================================
# Section C: Focus Not Obscured Tests
# ============================================================================


def test_focus_obscured_sticky_header_vs_large_overlay():
    """Verify compact sticky headers get scroll-margin; large overlays get focus trapping."""
    # 1. Compact sticky header (height = 64px)
    fix_sticky = generate_rule_fix(
        rule_id="focus-not-obscured",
        selector="button.header-action",
        dom_snippet='<button class="header-action">Action</button>',
        detail={
            "overlay_info": {
                "selector": "#site-header",
                "overlay_rect": {"top": 0, "height": 64, "width": 1280},
                "element_rect": {"top": 40, "height": 30, "width": 100},
                "viewport_rect": {"height": 720, "width": 1280},
            }
        },
    )
    assert "scroll-margin-top: 72px" in fix_sticky.after_code
    assert "scroll-margin" in fix_sticky.recommended_change

    # 2. Large modal / video overlay (height = 720px)
    fix_large = generate_rule_fix(
        rule_id="focus-not-obscured",
        selector="button.video-pause",
        dom_snippet='<button class="video-pause">Pause</button>',
        detail={
            "overlay_info": {
                "selector": ".hero-video-overlay",
                "overlay_rect": {"top": 0, "height": 720, "width": 1280},
                "element_rect": {"top": 300, "height": 40, "width": 40},
                "viewport_rect": {"height": 720, "width": 1280},
            }
        },
    )
    # Must NOT recommend 728px scroll-margin!
    assert "728px" not in fix_large.after_code
    assert "scroll-margin-top: 728px" not in fix_large.after_code
    assert "inert" in fix_large.recommended_change or "trap" in fix_large.recommended_change
    assert "inert" in fix_large.after_code


def test_suggest_advice_focus_obscured_large_overlay():
    """Verify _specific_fix_advice in suggest.py also handles large overlays."""
    rec, after, instr, verif = _specific_fix_advice(
        rule_id="focus-not-obscured",
        selector=".modal-content",
        criterion="2.4.11",
        detail={
            "overlay_info": {
                "selector": ".modal-backdrop",
                "overlay_rect": {"height": 600, "width": 1000},
            }
        },
        framework_name="plain HTML",
    )
    assert "scroll-margin-top: 608px" not in after
    assert "inert" in rec or "modal" in rec


# ============================================================================
# Section D: Standardized Severity Rubric Tests
# ============================================================================


def test_severity_rubric_footer_social_icons_standardized_to_medium():
    """Footer social media icons (LinkedIn, Twitter, YouTube) must receive P3 (MEDIUM)."""
    social_elements = [
        ('<a href="https://linkedin.com/company/neogroup"><svg></svg></a>', "footer a.linkedin"),
        ('<a href="https://twitter.com/neogroup"><svg></svg></a>', "footer a.twitter"),
        ('<a href="https://youtube.com/@neogroup"><svg></svg></a>', "footer a.youtube"),
        ('<a href="https://facebook.com/neogroup"><svg></svg></a>', ".social-links a.fb"),
    ]

    for snip, sel in social_elements:
        priority, severity, factors = evaluate_element_rubric(
            rule_id="link-name",
            element_html=snip,
            selector=sel,
            page_count=5,
        )
        assert priority == "P3", f"Expected P3 for {sel}, got {priority}"
        assert severity == "MEDIUM", f"Expected MEDIUM for {sel}, got {severity}"
        assert factors["blocks_task"] is False
        assert factors["on_critical_flow"] is False
        assert "Secondary/supplementary navigation link" in factors["rationale"]


def test_severity_rubric_primary_nav_and_actions_high_or_critical():
    """Primary navigation hamburger and form submit buttons without names must receive P1 or P2."""
    # Hamburger / Menu toggle
    p_menu, s_menu, f_menu = evaluate_element_rubric(
        rule_id="button-name",
        element_html='<button id="menu-toggle" class="navbar-toggle"></button>',
        selector="#menu-toggle",
        page_count=5,
    )
    assert p_menu in {"P1", "P2"}
    assert s_menu in {"CRITICAL", "HIGH"}
    assert f_menu["blocks_task"] is True
    assert f_menu["on_critical_flow"] is True

    # Form submit
    p_sub, s_sub, f_sub = evaluate_element_rubric(
        rule_id="button-name",
        element_html='<button type="submit" class="submit"></button>',
        selector="form button.submit",
        page_count=5,
    )
    assert p_sub in {"P1", "P2"}
    assert s_sub in {"CRITICAL", "HIGH"}
    assert f_sub["blocks_task"] is True
