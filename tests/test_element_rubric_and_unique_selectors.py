"""Tests for per-element rubric computation, unique selector generation, and hiding evidence IDs."""

from pathlib import Path

import pytest

from a11y_audit.decision.severity_rubric import (
    evaluate_element_rubric,
    generate_unique_selector,
)


def test_element_rubric_navigation_control_without_name_blocks_task():
    """An image or control opening navigation with no accessible name has blocks_task=True (P1)."""
    finding = {
        "critical_flow": True,  # Explicit critical journey membership for this fixture.
        "rule_id": "alt-text-quality",
        "selector": "#menu",
        "dom_snippet": '<img id="menu" src="/assets/navbar.svg" alt="">',
        "title": "Interactive image has empty alt text",
        "detail": {
            "title": "Interactive image has empty alt text",
            "html": '<img id="menu" src="/assets/navbar.svg" alt="">',
        },
    }

    priority, severity, factors = evaluate_element_rubric(
        rule_id="alt-text-quality",
        element_html=finding["dom_snippet"],
        selector="#menu",
        finding_data=finding,
    )

    # A critical journey and filename alone do not establish an unnamed menu button.
    assert not factors["blocks_task"]
    assert priority != "P1"
    assert "navigation" not in factors["rationale"].lower()
    markup = f'<button aria-haspopup="menu">{finding["dom_snippet"]}</button>'
    priority, severity, factors = evaluate_element_rubric(
        rule_id="alt-text-quality", element_html=markup, selector="#menu", finding_data=finding,
    )
    # Must have blocks_task=True and be on_critical_flow=True
    assert factors["blocks_task"] is True
    assert factors["on_critical_flow"] is True
    assert priority == "P1"
    assert severity == "CRITICAL"

    # Defect rationale must describe the actual defect, not generic text
    rationale = factors["rationale"]
    assert "enclosing menu button" in rationale.lower()
    assert "menu" in rationale.lower() or "navbar" in rationale.lower()
    assert "generic" not in rationale.lower()
    assert "Image alt text contains file extension" not in rationale


def test_element_rubric_form_submit_without_name_blocks_task():
    """A form submit button with no accessible name blocks form completion (blocks_task=True)."""
    snippet = '<button type="submit" class="submit-btn"><i class="fa fa-arrow"></i></button>'
    finding = {
        "critical_flow": True,
        "rule_id": "button-name",
        "selector": "button.submit-btn",
        "dom_snippet": snippet,
        "title": "Buttons must have discernible text",
    }

    priority, severity, factors = evaluate_element_rubric(
        rule_id="button-name",
        element_html=snippet,
        selector="button.submit-btn",
        finding_data=finding,
    )

    assert factors["blocks_task"] is True
    assert factors["on_critical_flow"] is True
    assert priority in {"P1", "P2"}
    assert "submit" in factors["rationale"].lower()


def test_unique_selector_generation_resolves_to_exactly_one_element():
    """Every generated selector must resolve to document.querySelectorAll(selector).length === 1."""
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

        # Selectors on page-496.html that would be ambiguous without disambiguation
        test_targets = [
            ".dogood",
            'input[name="email"]',
            "button.video-pause-control",
            'img[src*="neomi_btn"]',
            "#menu",
            'p.svelte-vq5ovl > a[href="/about-us"]',
        ]

        for orig_sel in test_targets:
            unique_sel = generate_unique_selector(page, orig_sel)
            match_count = page.locator(unique_sel).count()
            assert match_count == 1, (
                f"Selector '{unique_sel}' (from '{orig_sel}') matched {match_count}; expected 1."
            )

        browser.close()


def test_untruncated_html_preservation():
    """Element HTML is not truncated at 200 characters."""
    long_html = (
        '<a href="/about-us" class="svelte-vq5ovl">'
        '<span style="color:#AC8A3A;font-weight:600" class="svelte-vq5ovl">'
        '<u class="uyd">About Us with detailed text that exceeds standard two hundred character '
        "truncations and preserves the complete anchor structure</u></span></a>"
    )
    assert len(long_html) > 200

    # Ensure helper does not truncate
    from a11y_audit.decision.severity_rubric import preserve_untruncated_html

    preserved = preserve_untruncated_html(long_html)
    assert len(preserved) == len(long_html)
    assert preserved == long_html


def test_hide_internal_evidence_ids_in_checklist():
    """Manual review checklist must not expose raw internal database evidence IDs."""
    from a11y_audit.coverage.checklist import build_checklist

    mock_matrix = [
        {
            "criterion": "1.1.1",
            "title": "Non-text Content",
            "status": "PARTIAL",
            "evidence_ids": [154774, 154775, 154776],
            "evidence_paths": ["page-1.png", "page-1.html"],
            "manual_steps": ["Inspect image alternatives"],
        }
    ]
    mock_pages = [{"url": "https://example.com/test"}]
    checklist = build_checklist(mock_matrix, mock_pages)

    assert len(checklist) == 1
    row = checklist[0]
    # Check that raw integer IDs like '154774' are not present in evidence summary
    assert "154774" not in row["evidence_ids"]
    assert "artifact" in row["evidence_ids"].lower() or "record" in row["evidence_ids"].lower()
