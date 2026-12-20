"""Tests for rule remediation fix templates, banned advice, and Playwright validation."""

import math
from pathlib import Path

import pytest

from a11y_audit.remediation.templates import (
    compute_contrast_fix,
    determine_image_purpose,
    generate_rule_fix,
    is_advice_compliant,
    resolve_scoped_selector,
    validate_rule_fix_in_playwright,
)


def test_form_label_remediation_requires_visible_instructions():
    fix = generate_rule_fix(
        rule_id="form-field-multiple-labels", selector="#service",
        dom_snippet='<select id="service"><option>Wealth Management</option></select>',
        detail={},
    )
    advice = fix.recommended_change.lower()
    assert "visible" in advice and "<label>" in advice
    assert "aria-label alone does not" in advice
    assert "or provide an aria-label" not in advice


def test_focus_visible_template_bans_autofocus():
    """Focus-visible fix must never suggest autofocus and must provide :focus-visible outline."""
    fix = generate_rule_fix(
        rule_id="focus-visible",
        selector="input",
        dom_snippet='<input type="email" name="email" placeholder="Enter your email">',
        detail={"element_bg": "#ffffff", "page_bg": "#ffffff"},
    )
    assert "autofocus" not in fix.recommended_change.lower()
    assert "autofocus" not in fix.after_code.lower()
    assert "autofocus" not in fix.implementation_instructions.lower()
    assert fix.after_code == ""  # Unmeasured static selector cannot safely emit CSS.
    assert "outline" in fix.recommended_change.lower()

    ok, reason = is_advice_compliant("focus-visible", fix, "input")
    assert ok is True

    # Intentionally corrupt with autofocus -> must fail compliance check
    corrupt_fix = fix.model_copy(
        update={"recommended_change": "Add the autofocus attribute to input."}
    )
    bad_ok, bad_reason = is_advice_compliant("focus-visible", corrupt_fix, "input")
    assert bad_ok is False
    assert "autofocus" in bad_reason.lower()


def test_color_alone_template_bans_aria_and_scopes_selector():
    """Color-alone fix must never suggest ARIA and must scope selector."""
    snippet = '<a href="/about-us"><p>About Us <i class="fas fa-chevron-right"></i></p></a>'
    scoped_sel = resolve_scoped_selector("a:nth-of-type(1)", snippet)
    assert scoped_sel != "a:nth-of-type(1)"
    assert scoped_sel == 'a[href="/about-us"]'

    fix = generate_rule_fix(
        rule_id="color-alone",
        selector="a:nth-of-type(1)",
        dom_snippet=snippet,
        detail={},
    )
    # Check that ARIA is banned
    assert "aria" not in fix.recommended_change.lower()
    assert "aria" not in fix.after_code.lower()
    assert "a:nth-of-type(1)" not in fix.after_code
    assert fix.after_code == ""  # Static href uniqueness has not been measured.
    rec_lower = fix.recommended_change.lower()
    assert "underline" in rec_lower or "border" in rec_lower

    ok, reason = is_advice_compliant("color-alone", fix, scoped_sel)
    assert ok is True

    # Intentionally corrupt with ARIA
    bad_fix = fix.model_copy(
        update={"recommended_change": "Add aria-label to indicate this is a link."}
    )
    bad_ok, bad_reason = is_advice_compliant("color-alone", bad_fix, scoped_sel)
    assert bad_ok is False
    assert "aria" in bad_reason.lower()


def test_focus_not_obscured_uses_scroll_margin_or_sticky_offset():
    """Focus-not-obscured fixes must use scroll-margin or sticky-offset."""
    snippet = '<button type="button" class="video-pause-control">Pause</button>'
    fix = generate_rule_fix(
        rule_id="focus-not-obscured",
        selector="button.video-pause-control",
        dom_snippet=snippet,
        detail={},
    )
    rec_lower = fix.recommended_change.lower()
    assert "scroll-margin" in rec_lower or "sticky" in rec_lower
    assert fix.after_code == ""  # Source selector must first be qualified live.

    ok, reason = is_advice_compliant("focus-not-obscured", fix, "button.video-pause-control")
    assert ok is True

    # Generic outline without scroll margin is non-compliant
    outline_only = fix.model_copy(
        update={"recommended_change": "Add a distinct focus outline to the button."}
    )
    bad_ok, bad_reason = is_advice_compliant(
        "focus-not-obscured", outline_only, "button.video-pause-control"
    )
    assert bad_ok is False
    assert "scroll-margin" in bad_reason.lower() or "sticky-offset" in bad_reason.lower()


def test_contrast_fix_uses_computed_passing_color_and_shows_ratio():
    """Contrast fixes must compute a passing color and display the new contrast ratio."""
    passing_color, new_ratio = compute_contrast_fix(
        bg_color="#000614", fg_color="#0d1220", is_large=True
    )
    assert passing_color.startswith("#")
    assert new_ratio >= 3.0  # Large text minimum

    snippet = '<h2 class="dogood">DO GOOD</h2>'
    detail = {
        "contrast_safety_margin": 0.0,
        "nodes": [
            {
                "any": [
                    {
                        "data": {
                            "bgColor": "#000614",
                            "fgColor": "#0d1220",
                            "fontSize": "120pt",
                            "fontWeight": "bold",
                            "expectedContrastRatio": "3:1",
                        }
                    }
                ]
            }
        ]
    }
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.contrast import qualify_contrast_target

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content('<h2 class="dogood" style="color:#0d1220;background:#000614;'
                             'font-size:160px;font-weight:bold">DO GOOD</h2>')
            measured = qualify_contrast_target(page, ".dogood")
            detail.update(measured)
            fix = generate_rule_fix("color-contrast", ".dogood", snippet, detail)
        finally:
            browser.close()
    assert passing_color in fix.recommended_change
    expected = f"{math.floor(new_ratio * 1000) / 1000:.3f}:1"
    assert f"The calculated contrast ratio is {expected}," in fix.recommended_change
    assert f"/* {expected} against #000614 */" in fix.after_code
    assert "contrast ratio" in fix.recommended_change.lower()

    ok, reason = is_advice_compliant("color-contrast", fix, ".dogood")
    assert ok is True


def test_alt_text_fixes_name_purpose_not_company_logo():
    """A filename, selector and page brand do not establish the image purpose."""
    logo_snippet = '<img class="logo nophone" src="/assets/neomi_btn.svg" alt="">'
    purpose = determine_image_purpose(logo_snippet, "img.logo", "https://www.neo.group/")
    assert purpose == ""

    menu_snippet = '<img id="menu" src="/assets/navbar.svg" alt="">'
    menu_purpose = determine_image_purpose(menu_snippet, "#menu", "https://www.neo.group/")
    assert menu_purpose == ""

    fix = generate_rule_fix(
        rule_id="alt-text-quality",
        selector="img.logo",
        dom_snippet=logo_snippet,
        detail={},
        page_url="https://www.neo.group/",
    )
    assert "Neo Group home" not in fix.recommended_change
    assert fix.after_code == ""
    assert "Company Logo" not in fix.recommended_change
    assert "Company Logo" not in fix.after_code

    ok, reason = is_advice_compliant("alt-text-quality", fix, "img.logo")
    assert ok is True

    # Bad fix with "Company Logo"
    bad_fix = fix.model_copy(
        update={"after_code": '<img src="/assets/neomi_btn.svg" alt="Company Logo">'}
    )
    bad_ok, bad_reason = is_advice_compliant("alt-text-quality", bad_fix, "img.logo")
    assert bad_ok is False
    assert "company logo" in bad_reason.lower()


def test_playwright_validation_of_the_six_scan84_fixes():
    """Preview supported changes and leave ambiguous image alternatives for review."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")

    page_file = Path("output/84/page-496.html").resolve()
    if not page_file.exists():
        pytest.skip("Scan 84 HTML page not found")

    with sync_playwright() as p:
        try:
            browser = p.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Chromium not available: {exc}")

        page = browser.new_page()
        page.goto(page_file.as_uri(), wait_until="domcontentloaded")

        # 1. Color Contrast (.dogood)
        contrast_detail = {
            "nodes": [
                {
                    "any": [
                        {
                            "data": {
                                "bgColor": "#000614",
                                "fgColor": "#0d1220",
                                "expectedContrastRatio": "3:1",
                            }
                        }
                    ]
                }
            ]
        }
        fix_contrast = generate_rule_fix(
            rule_id="color-contrast",
            selector=".dogood",
            dom_snippet='<h2 class="dogood svelte-vq5ovl">DO GOOD</h2>',
            detail=contrast_detail,
        )
        res_contrast = validate_rule_fix_in_playwright(
            page, "color-contrast", ".dogood", '<h2 class="dogood">', fix_contrast
        )
        assert res_contrast["status"] == "PASS"
        assert res_contrast["verified_by_rescan"] is True

        # 2. Focus Visible (input)
        fix_focus_vis = generate_rule_fix(
            rule_id="focus-visible",
            selector="input",
            dom_snippet='<input type="email" name="email" placeholder="Enter your email">',
            detail={},
        )
        res_focus_vis = validate_rule_fix_in_playwright(
            page, "focus-visible", "input", '<input type="email">', fix_focus_vis
        )
        assert res_focus_vis["status"] == "PASS"
        assert res_focus_vis["verified_by_rescan"] is True

        # 3. Focus Not Obscured (button)
        fix_obscured = generate_rule_fix(
            rule_id="focus-not-obscured",
            selector="button.video-pause-control",
            dom_snippet='<button type="button" class="video-pause-control">Pause</button>',
            detail={},
        )
        res_obscured = validate_rule_fix_in_playwright(
            page, "focus-not-obscured", "button.video-pause-control", "<button>", fix_obscured
        )
        assert res_obscured["status"] == "PASS"
        assert res_obscured["verified_by_rescan"] is True

        # 4. Alt Text Quality (logo / img:nth-of-type(2))
        fix_logo = generate_rule_fix(
            rule_id="alt-text-quality",
            selector="img.logo",
            dom_snippet='<img class="logo nophone" src="/assets/neomi_btn.svg" alt="">',
            detail={},
            page_url="https://www.neo.group/",
        )
        res_logo = validate_rule_fix_in_playwright(
            page, "alt-text-quality", "img.logo", '<img class="logo">', fix_logo
        )
        assert res_logo["status"] == "NEEDS_REVIEW"
        assert res_logo["verified_by_rescan"] is False
        assert res_logo["applied_patch"] == ""

        # 5. Alt Text Quality (#menu)
        fix_menu = generate_rule_fix(
            rule_id="alt-text-quality",
            selector="#menu",
            dom_snippet='<img id="menu" src="/assets/navbar.svg" alt="">',
            detail={},
            page_url="https://www.neo.group/",
        )
        res_menu = validate_rule_fix_in_playwright(
            page, "alt-text-quality", "#menu", '<img id="menu">', fix_menu
        )
        assert res_menu["status"] == "NEEDS_REVIEW"
        assert res_menu["verified_by_rescan"] is False
        assert res_menu["applied_patch"] == ""

        # 6. Color Alone (a[href="/about-us"])
        fix_color_alone = generate_rule_fix(
            rule_id="color-alone",
            selector="a:nth-of-type(1)",
            dom_snippet='<a href="/about-us"><p>About Us</p></a>',
            detail={},
        )
        res_color_alone = validate_rule_fix_in_playwright(
            page, "color-alone", "a:nth-of-type(1)", '<a href="/about-us">', fix_color_alone
        )
        assert res_color_alone["status"] == "PASS"
        assert res_color_alone["verified_by_rescan"] is True

        browser.close()
