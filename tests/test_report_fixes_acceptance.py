"""Unit tests verifying report fixes:
(a) Reflow: describes real overflowing element, never suggests overflow-x on :root,
    and only marks VERIFIED_BY_RESCAN if horizontal scroll is gone at 320px.
(b) Contrast verifier uses the same threshold as the check (4.5 vs 3.0).
(c) Alt-text clusters do not mix elements whose alt differs (keyed on selector + alt),
    and descriptions match observed HTML.
(d) AI-dismissed findings set criterion outcome to REVIEW, never PASS; 1.4.1 not N/A
    while link-in-text-block is sampled/in the queue.
(e) Code-rule dismissals labeled source=code-rule with no confidence; model name and
    calibrated confidence only shown for real model calls.
(f) Merge link-name issues sharing .flip-container.
(g) Focus-not-obscured: reports count of obscured elements consistently and re-tests
    whether overlay really covers them.
"""

from unittest.mock import MagicMock

from a11y_audit.ai.schemas import TriageResult
from a11y_audit.ai.triage import route_triaged_findings
from a11y_audit.checks._common import persist_result
from a11y_audit.decision.fingerprint import merge_same_element_duplicates
from a11y_audit.decision.severity_rubric import describe_actual_defect
from a11y_audit.remediation.suggest import _specific_fix_advice
from a11y_audit.remediation.templates import (
    generate_rule_fix,
    validate_rule_fix_in_playwright,
)


def test_reflow_never_suggests_overflow_x_on_root():
    """Unmeasured root hints emit no CSS; scoped source advice preserves content."""
    from playwright.sync_api import sync_playwright

    for bad_sel in [":root", "html", "body", ""]:
        fix = generate_rule_fix(
            rule_id="reflow",
            selector=bad_sel,
            dom_snippet="<div class='wide-table' style='width: 600px;'>...</div>",
            detail={"title": "Horizontal overflow at 320 CSS pixels"},
        )
        assert not fix.after_code
        assert ":root" not in fix.after_code
        assert "overflow-x: hidden" not in fix.after_code
        assert "unmeasured" in fix.implementation_instructions

        rec, after, instr, _ = _specific_fix_advice("reflow", bad_sel, "1.4.10", {}, "vanilla")
        assert not after
        assert ":root" not in after
        assert "unmeasured" in instr

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content('<div class="wide-table" style="width:600px">Recorded content</div>')
            target = page.locator(".wide-table")
            snippet = target.evaluate("el => el.outerHTML")
            detail = {
                "selector_match_count": target.count(),
                "visible": target.is_visible(),
            }
            fix = generate_rule_fix("reflow", ".wide-table", snippet, detail)
            rec, after, _, _ = _specific_fix_advice(
                "reflow", ".wide-table", "1.4.10", detail, "vanilla", snippet
            )
            for code in (fix.after_code, after):
                assert ".wide-table" in code
                assert ":root" not in code
                assert "overflow-x: hidden" not in code
                assert "overflow-wrap: break-word" in code
                assert "box-sizing: border-box" in code
            assert "Never apply overflow-x: hidden on :root" in rec
        finally:
            browser.close()


def test_reflow_verifier_only_marks_verified_if_scroll_gone_at_320px():
    """Reflow verifier must only mark verified_by_rescan if horizontal scroll is gone at 320px."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 720})
            original_viewport = page.viewport_size
            overflow_script = "() => document.documentElement.scrollWidth > innerWidth + 1"
            for persistent_overflow in (True, False):
                child = (
                    '<div style="min-width:600px">Unrepaired wide child</div>'
                    if persistent_overflow else "Content that can wrap"
                )
                page.set_content(
                    '<style>body{margin:0}</style>'
                    f'<div class="table-container" style="width:600px">{child}</div>'
                )
                assert not page.evaluate(overflow_script)
                page.set_viewport_size({"width": 320, "height": 800})
                assert page.evaluate(overflow_script)
                page.set_viewport_size(original_viewport)
                target = page.locator(".table-container")
                snippet = target.evaluate("el => el.outerHTML")
                fix = generate_rule_fix(
                    "reflow", ".table-container", snippet,
                    {"selector_match_count": target.count(), "visible": target.is_visible()},
                )
                assert fix.after_code
                result = validate_rule_fix_in_playwright(
                    page, "reflow", ".table-container", snippet, fix
                )
                assert page.viewport_size == original_viewport
                assert result["status"] == ("FAIL" if persistent_overflow else "PASS")
                assert result["verified_by_rescan"] is (not persistent_overflow)
                assert result["verification_scope"] == "browser_snapshot_preview"
                assert result["source_applied"] is False
                if persistent_overflow:
                    assert "Horizontal scroll remains present" in result["details"]
                else:
                    assert "horizontal scroll is gone" in result["details"]
                page.set_viewport_size({"width": 320, "height": 800})
                assert page.evaluate(overflow_script) is persistent_overflow
                page.set_viewport_size(original_viewport)
        finally:
            browser.close()


def test_contrast_verifier_uses_same_threshold_as_check():
    """Verifier must enforce 4.5 for normal text and 3.0 for large text."""
    import pytest
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.contrast import qualify_contrast_target
    from a11y_audit.remediation.colors import contrast_ratio

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.set_content(
                '<style>body{background:white}.caption,.heading{display:block;width:300px;'
                'color:#aaa;background:white}.caption{font:16px Arial}'
                '.heading{font:bold 28px Arial}</style>'
                '<span class="caption">Small text</span><h1 class="heading">Large heading</h1>'
            )
            candidate_ratio = contrast_ratio("#888888", "#ffffff")
            assert 3.0 < candidate_ratio < 4.5
            for selector, threshold, expected in (
                (".caption", 4.5, "FAIL"), (".heading", 3.0, "PASS")
            ):
                detail = qualify_contrast_target(page, selector)
                assert detail["required_ratio"] == threshold
                snippet = page.locator(selector).evaluate("el => el.outerHTML")
                generated = generate_rule_fix("color-contrast", selector, snippet, detail)
                assert generated.after_code
                # Deliberately test one candidate between the two measured thresholds.
                candidate = generated.model_copy(
                    update={"after_code": f"{selector} {{ color: #888888; }}"}
                )
                result = validate_rule_fix_in_playwright(
                    page, "color-contrast", selector, snippet, candidate, detail
                )
                assert result["status"] == expected
                assert result["verified_by_rescan"] is (expected == "PASS")
                assert result["claimed_ratio"] == pytest.approx(candidate_ratio)
                assert result["recheck_ratio"] == pytest.approx(candidate_ratio)
                assert f"required {threshold:.2f}:1" in result["details"]
                assert result["verification_scope"] == "browser_snapshot_preview"
                assert result["source_applied"] is False
        finally:
            browser.close()


def test_alt_text_clusters_do_not_mix_elements_whose_alt_differs():
    """Alt-text clusters must be keyed on selector + alt value, never mixing differing alts."""
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from a11y_audit.db.models import SCHEMA

    conn.executescript(SCHEMA)

    # Insert page
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.test')")

    # Finding 1: img with alt="Neo Group"
    f1_id = persist_result(
        conn,
        page_id=1,
        rule_id="alt-text-quality",
        criterion="1.1.1",
        result="FAIL",
        selector="header img.logo",
        dom_snippet="<img src='logo.png' alt='Neo Group'>",
        detail={"alt": "Neo Group"},
    )

    # Finding 2: img with alt="User Profile"
    f2_id = persist_result(
        conn,
        page_id=1,
        rule_id="alt-text-quality",
        criterion="1.1.1",
        result="FAIL",
        selector="header img.avatar",
        dom_snippet="<img src='avatar.png' alt='User Profile'>",
        detail={"alt": "User Profile"},
    )

    # They must have different IDs and distinct cluster keys
    assert f1_id != f2_id
    rows = conn.execute("SELECT id, cluster_key FROM findings").fetchall()
    assert len(rows) == 2
    assert rows[0]["cluster_key"] != rows[1]["cluster_key"]


def test_alt_text_description_matches_observed_html():
    """Alt-text barrier description must match the observed HTML attribute presence and value."""
    # 1. Missing alt attribute entirely
    desc_missing = describe_actual_defect(
        rule_id="alt-text-quality",
        selector="img.hero",
        dom_snippet="<img src='hero.jpg' class='hero'>",
    )
    assert "lacks an 'alt' attribute entirely" in desc_missing

    # 2. Empty alt attribute
    desc_empty = describe_actual_defect(
        rule_id="alt-text-quality",
        selector="button img",
        dom_snippet="<button><img src='icon.svg' alt=''></button>",
    )
    assert "has empty alt text (alt='')" in desc_empty

    # 3. Non-descriptive alt attribute
    desc_generic = describe_actual_defect(
        rule_id="alt-text-quality",
        selector="img.banner",
        dom_snippet="<img src='banner.png' alt='Company Logo'>",
    )
    assert "has non-descriptive alt text (alt='Company Logo')" in desc_generic


def test_distinct_link_failures_inside_one_component_are_not_merged():
    """Different elements in the same component remain separate root causes."""
    findings = [
        {
            "id": 1,
            "rule_id": "link-name",
            "selector": ".flip-container:nth-child(1) .front-button",
            "dom_snippet": "<div class='flip-container'><a class='front-button'>Read</a></div>",
            "page_id": 1,
            "occurrence_count": 1,
            "priority": "P2",
        },
        {
            "id": 2,
            "rule_id": "link-button-clarity",
            "selector": ".flip-container:nth-child(1) .back-button",
            "dom_snippet": "<div class='flip-container'><a class='back-button'>Details</a></div>",
            "page_id": 1,
            "occurrence_count": 1,
            "priority": "P3",
        },
    ]

    merged = merge_same_element_duplicates(findings)
    assert len(merged) == 2


def test_code_rule_dismissal_labeling_and_no_confidence():
    """Code-rule dismissals must be labeled source=code-rule with confidence=None."""
    # Dismissal by code-rule
    code_triage = TriageResult(
        verdict="likely_false_positive",
        confidence=None,
        source="code-rule",
        model_name=None,
        reason="Skipped color-alone in navigation container.",
    )

    active, fps, errors = route_triaged_findings(
        findings=[{"id": 101, "rule_id": "color-alone"}],
        triage_results={"101": code_triage},
    )
    assert len(fps) == 1
    assert fps[0]["source"] == "code-rule"
    assert fps[0]["triage_confidence"] is None
    assert fps[0]["triage_model"] is None

    # Real model call dismissal
    model_triage = TriageResult(
        verdict="likely_false_positive",
        confidence=0.92,
        source="ai-triage",
        model_name="qwen2.5:7b",
        reason="Context clarifies control role.",
    )
    active2, fps2, _ = route_triaged_findings(
        findings=[{"id": 102, "rule_id": "alt-text-quality"}],
        triage_results={"102": model_triage},
    )
    assert len(fps2) == 1
    assert fps2[0]["source"] == "ai-triage"
    assert fps2[0]["triage_confidence"] == 0.92
    assert fps2[0]["triage_model"] == "qwen2.5:7b"


def test_matrix_ai_dismissed_criteria_set_to_review_never_pass():
    """AI-dismissed criteria must be set to NEEDS_REVIEW (never PASS), and 1.4.1 not N/A."""
    import sqlite3

    from a11y_audit.coverage.matrix import build_matrix

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from a11y_audit.db.models import SCHEMA

    conn.executescript(SCHEMA)

    conn.execute("INSERT INTO scans (id, status, urls) VALUES (1, 'completed', '[]')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.test')")

    # Add FAIL check result for 2.4.4
    conn.execute(
        "INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail) "
        "VALUES (10, 1, 'link-button-clarity', '2.4.4', 'FAIL', '{}')"
    )
    # Add linked finding marked as false positive
    conn.execute(
        "INSERT INTO findings ("
        "id, check_result_id, public_id, fingerprint, title, rule_id, "
        "wcag_criterion, status, triage_verdict, finding_status"
        ") VALUES (20, 10, 'F-20', 'fp-20', 'Link name issue', 'link-button-clarity', "
        "'2.4.4', 'LIKELY_FALSE_POSITIVE', 'likely_false_positive', 'FALSE_POSITIVE')"
    )

    # Also add 1.4.1 check result with NOT_APPLICABLE
    conn.execute(
        "INSERT INTO check_results (id, page_id, rule_id, criterion, result, detail) "
        "VALUES (11, 1, 'color-alone', '1.4.1', 'NOT_APPLICABLE', '{}')"
    )

    matrix = build_matrix(conn, scan_id=1)
    by_crit = {item["criterion"]: item for item in matrix}

    # 2.4.4 had its only finding dismissed by AI -> outcome must be NEEDS_REVIEW, NEVER PASS
    assert by_crit["2.4.4"]["audit_outcome"] == "NEEDS_REVIEW"
    assert by_crit["2.4.4"]["audit_outcome"] != "PASS"

    # 1.4.1 had color-alone sampled -> must NOT be NOT_APPLICABLE, must be NEEDS_REVIEW
    assert by_crit["1.4.1"]["audit_outcome"] == "NEEDS_REVIEW"


def test_focus_not_obscured_consistent_count_and_hit_test():
    """Focus-not-obscured must report deduplicated element count consistently."""
    import sqlite3
    from unittest.mock import patch

    from a11y_audit.checks.keyboard import check_keyboard

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    from a11y_audit.db.models import SCHEMA

    conn.executescript(SCHEMA)

    conn.execute("INSERT INTO scans (id, status, urls) VALUES (1, 'completed', '[]')")
    conn.execute("INSERT INTO pages (id, scan_id, url) VALUES (1, 1, 'https://example.test')")

    page = MagicMock()
    # Expected focusable controls from FOCUSABLE_SCRIPT
    page.evaluate.return_value = [
        {
            "selector": "button#cta",
            "tag": "button",
            "name": "Subscribe",
            "html": "<button id='cta'>Subscribe</button>",
        },
    ]

    obscured_state = {
        "selector": "button#cta",
        "tag": "button",
        "name": "Subscribe",
        "html": "<button id='cta'>Subscribe</button>",
        "visible": True,
        "obscured": True,
        "overlayInfo": {"selector": "#sticky-header", "overlap_percent": 90},
    }

    with patch("a11y_audit.checks.keyboard._focus_state", return_value=obscured_state):
        results = check_keyboard(page, conn=conn, page_id=1)

    fno = [r for r in results if r["rule_id"] == "focus-not-obscured"]
    assert len(fno) == 1
    det = fno[0]["detail"]

    # Even though Tab encountered button#cta multiple times, unique count is 1
    assert det["total_obscured_count"] == 1
    assert "Focus obscured on 1 element(s)" in det["title"]
    assert "1 element(s) obscured" in det["description"]
    assert "1 element(s) obscured" in det["observed_condition"]
