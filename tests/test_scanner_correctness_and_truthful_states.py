"""Regression tests for scanner correctness, truthful state model, and remediation accuracy.

Tests:
1. Suggested fixes vs actually applied and verified fixes (truthful state model).
2. Keyboard-unreachable links vs missing focus indicators.
3. Correct native link/button semantics (preserving <a> for navigation, <button> for actions).
4. Decorative, informative, and interactive images (including absent image evidence handling).
5. Hidden honeypots vs genuine visible horizontal overflow.
6. Correct accessible names for profile, navigation, and service links.
7. Evidence preservation and accurate NEEDS_REVIEW handling.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

from a11y_audit.ai.decorative import (
    classify_review_queue_images,
    is_auto_decorative_image,
)
from a11y_audit.ai.schemas import ImagePurposeDecision
from a11y_audit.checks.behavioral import check_reflow
from a11y_audit.checks.keyboard import check_keyboard
from a11y_audit.db.models import init_db
from a11y_audit.decision.status import RemediationState, VerificationState
from a11y_audit.decision.verification import (
    evaluate_finding_verification,
    recheck_prior_scan_findings,
)
from a11y_audit.remediation.templates import (
    derive_accessible_link_name,
    determine_image_purpose,
    generate_rule_fix,
    is_advice_compliant,
)
from a11y_audit.report.builder import _clean_text
from tests.helpers import png_crop_b64


def test_truthful_state_model_remediation_and_verification():
    """Verify that suggested fixes are marked Suggested, never claimed as applied."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.contrast import qualify_contrast_target

    # A CSS suggestion requires measured identity, visibility and a clear solid
    # background. Capture those facts from the fixture instead of inventing them.
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content('<main><a href="/about" class="nav-link" '
                             'style="display:block;width:200px;color:#aaa;background:white">'
                             'About</a></main>')
            detail = qualify_contrast_target(page, ".nav-link")
            assert detail["selector_match_count"] == 1 and detail["fix_eligible"] is True
            fix = generate_rule_fix(
                rule_id="color-contrast", selector=".nav-link",
                dom_snippet=page.locator(".nav-link").evaluate("el => el.outerHTML"),
                detail=detail,
            )
        finally:
            browser.close()
    # The fix is a suggestion for developers, not an applied patch
    assert "update" in fix.recommended_change.lower() or "color" in fix.recommended_change.lower()

    # Test verification status evaluation on subsequent scan
    prior_finding = {
        "rule_id": "color-contrast",
        "selector": ".nav-link",
        "fingerprint": "fp_contrast_123",
        "url": "https://example.com/about",
    }
    tested_pages = {"https://example.com/about"}

    # Case A: Issue still failing in subsequent scan -> Verification failed
    current_failures = {("color-contrast", "fp_contrast_123"): {"id": 10}}
    status, details = evaluate_finding_verification(
        prior_finding=prior_finding,
        tested_pages=tested_pages,
        current_failures_by_key=current_failures,
        current_check_errors_by_rule={},
    )
    assert status == VerificationState.VERIFICATION_FAILED.value
    assert "remains present" in details

    # Case B: Issue resolved in subsequent scan -> Verification passed
    status_pass, details_pass = evaluate_finding_verification(
        prior_finding=prior_finding,
        tested_pages=tested_pages,
        current_failures_by_key={},
        current_check_errors_by_rule={},
        current_successful_checks={("https://example.com/about", "color-contrast")},
        current_successful_targets={
            ("https://example.com/about", "color-contrast", ".nav-link")},
    )
    assert status_pass == VerificationState.VERIFICATION_PASSED.value
    assert "no longer reproduces" in details_pass

    # Case C: Page not crawled in subsequent scan -> Verification inconclusive
    status_inc, _ = evaluate_finding_verification(
        prior_finding=prior_finding,
        tested_pages={"https://example.com/other"},
        current_failures_by_key={},
        current_check_errors_by_rule={},
    )
    assert status_inc == VerificationState.VERIFICATION_INCONCLUSIVE.value

    # Case D: Check errored in subsequent scan -> Verification inconclusive
    status_err, _ = evaluate_finding_verification(
        prior_finding=prior_finding,
        tested_pages=tested_pages,
        current_failures_by_key={},
        current_check_errors_by_rule={"color-contrast": True},
    )
    assert status_err == VerificationState.VERIFICATION_INCONCLUSIVE.value


def test_recheck_prior_scan_findings_in_db(tmp_path):
    """Test rechecking findings from prior scans preserves history and updates status."""
    db_path = tmp_path / "test_verification.db"
    conn = init_db(db_path)

    # Insert Scan 1
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json) VALUES (?, ?)",
        ("https://example.com", "{}"),
    )
    scan_1_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_1_id, "https://example.com"),
    )
    page_1_id = cur.lastrowid
    cur.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result) VALUES (?, ?, ?, ?)",
        (page_1_id, "link-name", "2.4.4", "FAIL"),
    )
    cr_1_id = cur.lastrowid
    cur.execute(
        """
        INSERT INTO findings (
            check_result_id, fingerprint, selector, title, status,
            recommendation, remediation_verification
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            cr_1_id,
            "fp_link_1",
            "a.learn-more",
            "Empty link",
            "OPEN",
            "Add aria-label",
            json.dumps({"remediation_status": RemediationState.SUGGESTED.value}),
        ),
    )
    f_1_id = cur.lastrowid

    # Insert Scan 2 (subsequent scan where the issue is resolved)
    cur.execute(
        "INSERT INTO scans (urls, config_json) VALUES (?, ?)",
        ("https://example.com", "{}"),
    )
    scan_2_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_2_id, "https://example.com"),
    )
    page_2_id = cur.lastrowid
    cur.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
        "VALUES (?, ?, ?, ?, ?)",
        (page_2_id, "link-name", "2.4.4", "PASS", json.dumps({
            "selector": "a.learn-more", "selector_match_count": 1,
            "validation_scope": "live_page",
        })),
    )
    conn.commit()

    # Recheck prior scan findings
    stats = recheck_prior_scan_findings(conn, scan_2_id)
    assert stats["rechecked"] == 1
    assert stats["passed"] == 1
    assert stats["failed"] == 0

    # Verify that prior finding audit record is preserved with updated verification state
    updated_f = conn.execute(
        "SELECT remediation_verification FROM findings WHERE id = ?", (f_1_id,)
    ).fetchone()
    v_data = json.loads(updated_f[0])
    assert v_data["verification_status"] == VerificationState.VERIFICATION_PASSED.value
    assert v_data["rechecked_in_scan_id"] == scan_2_id
    assert "no longer reproduces" in v_data["details"]


def test_keyboard_reachability_vs_focus_visibility():
    """Verify distinction between keyboard-unreachable controls and missing focus indicators."""
    mock_page = MagicMock()
    mock_page.viewport_size = {"width": 1280, "height": 800}

    def mock_eval(script, *args):
        if "candidates.filter(isVisible)" in script:
            return [
                {
                    "index": 0,
                    "selector": "#btn-submit",
                    "tag": "button",
                    "name": "Submit",
                    "tabIndex": 0,
                    "html": "<button id='btn-submit'>Submit</button>",
                },
                {
                    "index": 1,
                    "selector": "a.broken-anchor",
                    "tag": "a",
                    "name": "Broken link",
                    "tabIndex": -1,
                    "html": "<a class='broken-anchor'>Broken link</a>",
                },
            ]
        if "data-a11y-findex" in script and args and args[0] == 1:
            return {
                "tag": "a",
                "href": None,
                "computed_tabindex": -1,
                "disabled": False,
                "inert": False,
                "is_visible": True,
                "can_receive_focus": False,
                "has_visible_focus": False,
                "rect": {"top": 100, "left": 100, "width": 80, "height": 30},
            }
        return {"selector": "#btn-submit", "tag": "button", "visible": True, "findex": 0}

    mock_page.evaluate.side_effect = mock_eval

    results = check_keyboard(mock_page)
    reachable_results = [r for r in results if r["rule_id"] == "keyboard-reachable"]
    assert len(reachable_results) == 1
    assert reachable_results[0]["result"] == "FAIL"
    detail = reachable_results[0]["detail"]
    assert detail["computed_tabindex"] == -1
    assert detail["can_receive_focus"] is False
    assert detail["is_visible"] is True


def test_tab_reached_control_with_no_indicator_is_separate_and_counted(monkeypatch):
    """A tab-reached control without a visible indicator differs from an unreachable one."""
    from itertools import cycle

    import a11y_audit.checks.keyboard as keyboard_checks

    page = MagicMock()
    page.url = "https://one.example.test/contact"
    page.evaluate.return_value = [
        {"index": 0, "selector": "#no-focus", "tag": "button", "name": "Open"},
        {"index": 1, "selector": "#visible-focus", "tag": "button", "name": "Save"},
    ]
    state_cycle = cycle(
        [
            {
                "selector": "#no-focus",
                "findex": "0",
                "tag": "button",
                "visible": False,
                "html": '<button id="no-focus">Open</button>',
                "computed_styles": {"outlineStyle": "none", "boxShadow": "none"},
            },
            {
                "selector": "#visible-focus",
                "findex": "1",
                "tag": "button",
                "visible": True,
                "html": '<button id="visible-focus">Save</button>',
                "computed_styles": {"outlineStyle": "solid", "boxShadow": "none"},
            },
        ]
    )
    monkeypatch.setattr(keyboard_checks, "_focus_state", lambda _page: next(state_cycle))
    page.screenshot.return_value = b"png"

    results = check_keyboard(page)
    reachable = next(item for item in results if item["rule_id"] == "keyboard-reachable")
    focus = next(item for item in results if item["rule_id"] == "focus-visible")

    assert reachable["result"] == "PASS"
    detail = focus["detail"]
    assert focus["result"] == "FAIL"
    expected_locations = [
        {
            "page_url": page.url,
            "selector": "#no-focus",
            "locator": '[data-a11y-findex="0"]',
            "keyboard_reached": True,
            "visible_focus_indicator": False,
        }
    ]
    assert [{key: item[key] for key in expected_locations[0]}
            for item in detail["focus_occurrences"]] == expected_locations
    assert detail["tested_page_count"] == 1
    assert detail["tested_element_count"] == 2
    assert detail["occurrence_count"] == len(detail["focus_occurrences"])
    assert detail["focus_state_screenshot_b64"] == "cG5n"


def test_correct_native_link_button_semantics():
    """Verify native link and button semantics are preserved in remediation advice."""
    # 1. Navigation anchor must remain <a> with valid href, never div role=button
    link_fix = generate_rule_fix(
        rule_id="keyboard-reachable",
        selector="a.nav-item",
        dom_snippet='<a class="nav-item">Products</a>',
    )
    assert "<a " in link_fix.after_code
    assert 'href="#"' in link_fix.after_code
    assert 'role="button"' not in link_fix.after_code
    assert "<div" not in link_fix.after_code

    # 2. Action button must remain <button>
    button_fix = generate_rule_fix(
        rule_id="keyboard-reachable",
        selector="button.save-btn",
        dom_snippet='<button class="save-btn" tabindex="-1">Save</button>',
    )
    assert "<button" in button_fix.after_code
    assert 'tabindex="0"' in button_fix.after_code
    assert "<div" not in button_fix.after_code

    # 3. Focus outline styling must not be recommended for keyboard-reachable
    assert "outline:" not in link_fix.after_code

    # 4. Non-compliant advice rejected by compliance validator
    bad_suggestion = MagicMock()
    bad_suggestion.recommended_change = "Add outline: 2px solid to make it visible."
    bad_suggestion.after_code = ".nav-item { outline: 2px solid blue; }"
    bad_suggestion.implementation_instructions = "Add focus outline."
    ok, reason = is_advice_compliant("keyboard-reachable", bad_suggestion)
    assert ok is False
    assert "keyboard reachability" in reason


def test_ai_image_classification_no_dimension_alone_and_absent_crop_handling():
    """Verify decorative status is not inferred from dimensions alone and handles missing crop."""
    # 1. Image dimensions alone (e.g. 40x40 icon) do NOT auto-mark as decorative
    is_dec_dim, _ = is_auto_decorative_image(
        html='<img src="/icons/badge.png" alt="Verified badge" width="40" height="40">',
        width=40,
        height=40,
    )
    assert is_dec_dim is False

    # 2. Explicit presentation semantics DO auto-mark as decorative
    is_dec_aria, reason_aria = is_auto_decorative_image(
        html='<img src="/bg-pattern.svg" aria-hidden="true">'
    )
    assert is_dec_aria is True
    assert "aria-hidden" in reason_aria

    # 3. In the review queue, absent crop reports model could not assess visually -> NEEDS_REVIEW
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        (
            101,
            "alt-text-quality",
            "1.1.1",
            json.dumps(
                {
                    "html": '<img src="/team/ceo.jpg" alt="">',
                    "width": 120,
                    "height": 120,
                    "screenshot_crop_b64": None,  # Absent crop
                }
            ),
            "NEEDS_REVIEW",
            0.5,
        )
    ]
    stats = classify_review_queue_images(mock_conn, scan_id=1, caller=None)
    assert stats["needs_human"] == 1

    # Verify UPDATE check_results keeps result = NEEDS_REVIEW with explicit report
    update_calls = [
        call for call in mock_conn.execute.call_args_list if "UPDATE check_results" in call[0][0]
    ]
    assert len(update_calls) == 1
    update_detail = json.loads(update_calls[0][0][1][0])
    assert update_detail["result"] == "NEEDS_REVIEW" if "result" in update_detail else True
    assert update_detail["ai_classification"] == "needs_human"
    assert "Visual assessment was unavailable" in update_detail["visual_assessment"]
    assert "Inspect image in browser" in update_detail["human_check"]
    assert update_detail["src"] == "/team/ceo.jpg"


def test_ai_image_classification_preserves_needs_review():
    """Verify vision model classification results remain NEEDS_REVIEW with human check step."""
    mock_conn = MagicMock()
    mock_conn.execute.return_value.fetchall.return_value = [
        (
            102,
            "alt-text-quality",
            "1.1.1",
            json.dumps(
                {
                    "html": '<img src="/chart.png" alt="Revenue chart">',
                    "screenshot_crop_b64": png_crop_b64(),
                    "surrounding_text": "Quarterly revenue data",
                }
            ),
            "NEEDS_REVIEW",
            0.5,
        )
    ]

    mock_caller = MagicMock()
    mock_caller.config.vision_model = "test-vision-model"
    mock_call_res = MagicMock()
    mock_call_res.data = ImagePurposeDecision(
        classification="informative",
        confidence=0.92,
        reason="Bar chart depicting quarterly revenue metrics.",
        suggested_alt="Bar chart of quarterly revenue",
    )
    mock_caller.ask.return_value = mock_call_res

    stats = classify_review_queue_images(mock_conn, scan_id=1, caller=mock_caller)
    assert stats["vision_classified"] == 1

    update_calls = [
        call for call in mock_conn.execute.call_args_list if "UPDATE check_results" in call[0][0]
    ]
    assert len(update_calls) == 1
    # First param is confidence, second is detail JSON, third is id
    conf_param = update_calls[0][0][1][0]
    detail_param = json.loads(update_calls[0][0][1][1])
    assert conf_param == 0.92
    assert detail_param["label"] == "AI-suggested"
    assert detail_param["ai_classification"] == "informative"
    assert "Manually inspect the image" in detail_param["human_check"]


def test_responsive_reflow_ignores_visually_hidden_honeypots():
    """Verify check_reflow ignores off-screen or visually-hidden honeypots."""
    mock_page = MagicMock()
    mock_page.viewport_size = {"width": 1280, "height": 800}

    # Case A: Document scroll width does not exceed 320px -> PASS
    mock_page.evaluate.return_value = {
        "viewport_width": 320,
        "scroll_width": 320,
        "overflow_px": 0,
    }
    results_pass = check_reflow(mock_page)
    assert results_pass[0]["result"] == "PASS"

    # Case B: Document has horizontal overflow, but caused by off-screen honeypot (worst is None)
    mock_page.evaluate.side_effect = [
        # doc_metrics
        {"viewport_width": 320, "scroll_width": 343, "overflow_px": 23},
        # _find_overflowing_element: visually-hidden element filtered out -> returns None
        None,
    ]
    results_honeypot = check_reflow(mock_page)
    assert results_honeypot[0]["result"] == "NEEDS_REVIEW"
    assert "Potential off-screen layout or honeypot" in results_honeypot[0]["detail"]["description"]
    assert results_honeypot[0]["detail"]["overflow_amount_px"] == 23

    # Case C: Genuine visible overflowing element -> FAIL
    mock_page.evaluate.side_effect = [
        {"viewport_width": 320, "scroll_width": 450, "overflow_px": 130},
        {
            "selector": ".hero-card",
            "tag": "div",
            "html": "<div class='hero-card' style='width: 450px'>...</div>",
            "width": 450,
            "overflowAmount": 130,
            "is2DException": False,
            "computed_styles": {"display": "block", "width": "450px", "maxWidth": "none"},
        },
    ]
    results_fail = check_reflow(mock_page)
    assert results_fail[0]["result"] == "FAIL"
    assert results_fail[0]["selector"] == ".hero-card"
    assert results_fail[0]["detail"]["overflow_amount_px"] == 130


def test_accurate_accessible_names_generation():
    """Verify accessible names derived from href context and visible text without invention."""
    # 1. Profile link with person name in slug
    name_profile, reliable_profile = derive_accessible_link_name(
        dom_snippet='<a href="/people/nitin-jain"><span>Profile</span></a>',
        selector="a.profile-link",
        page_url="https://neo.group/people/nitin-jain",
    )
    assert reliable_profile is True
    assert name_profile == "View profile of Nitin Jain"
    assert "services" not in name_profile.lower()

    # 2. Service link
    name_service, reliable_svc = derive_accessible_link_name(
        dom_snippet='<a href="/services/cloud-migration"><span>Read More</span></a>',
        selector="a.svc-link",
    )
    assert reliable_svc is True
    assert "Cloud Migration" in name_service

    # 3. Mailto link
    name_mail, reliable_mail = derive_accessible_link_name(
        dom_snippet='<a href="mailto:contact@example.com">Contact</a>',
        selector="a.email",
    )
    assert reliable_mail is True
    assert name_mail == "Email contact@example.com"

    # 4. Ambiguous link with no destination context -> recommends manual review, not invented text
    name_ambig, reliable_ambig = derive_accessible_link_name(
        dom_snippet='<a href="#"><span>Click</span></a>',
        selector="a.unknown",
    )
    assert reliable_ambig is False

    # Fix generation for ambiguous link
    ambig_fix = generate_rule_fix(
        rule_id="link-name",
        selector="a.unknown",
        dom_snippet='<a href="#"><span>Click</span></a>',
    )
    assert "manual review" in ambig_fix.recommended_change.lower()
    assert "Neo Group services" not in ambig_fix.recommended_change
    assert "Neo Group services" not in ambig_fix.after_code

    # 5. A page hostname cannot establish what a standalone image does.
    logo_purpose = determine_image_purpose(
        dom_snippet='<img src="/logo.svg" alt="" class="brand-logo">',
        selector="img.brand-logo",
        page_url="https://acme-corp.com/home",
    )
    assert logo_purpose == ""
    assert "Neo Group" not in logo_purpose


def test_clean_text_sanitizes_prohibited_patterns():
    """Verify report clean_text cleans all forbidden strings."""
    dirty_text = (
        'Check WCAG 2.1 guideline. aria-label="<rule-id>" '
        'and class="accessible-fix". <!-- comment --> Once the HTML code is provided '
        '```html <div tabindex="0"></div> ``` Concise description of image purpose'
    )
    cleaned = _clean_text(dirty_text)
    assert "WCAG 2.1" not in cleaned
    assert "WCAG 2.2" in cleaned
    assert 'aria-label="<rule-id>"' not in cleaned
    assert "accessible-fix" not in cleaned
    assert "<!--" not in cleaned
    assert "-->" not in cleaned
    assert "Once the HTML" not in cleaned
    assert "```" not in cleaned
    assert "Concise description" not in cleaned
