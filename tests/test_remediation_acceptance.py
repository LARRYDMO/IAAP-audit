"""Automated acceptance tests verifying the 11 requirements from the remediation brief."""

import json
import re
import sqlite3
from html import unescape
from pathlib import Path

import pytest

from a11y_audit.checks._common import persist_result
from a11y_audit.checks.keyboard import assert_keyboard_trap_allowed
from a11y_audit.checks.rules import COLOR_CONTRAST, IMAGE_ALT, TARGET_SIZE
from a11y_audit.config import AppConfig
from a11y_audit.crawler.discovery import _same_domain, is_http_url
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_finding, create_page, create_scan
from a11y_audit.decision.engine import DecisionEngine, DecisionInput, resolve_decision
from a11y_audit.decision.severity import (
    calculate_remediation_priority,
    calculate_severity,
    map_engine_impact,
)
from a11y_audit.decision.status import (
    OutcomeStatus,
    normalize_status,
)
from a11y_audit.report.builder import render_report_html
from a11y_audit.safety import SafetyError, validate_url


def test_metric_consistency(tmp_path: Path):
    """1. Metric consistency: Summary cards, charts, and detailed records reconcile."""
    conn: sqlite3.Connection = init_db(tmp_path / "metrics_consistency.db")
    scan_id = create_scan(
        conn,
        ["https://example.test"],
        {"target_criteria": ["1.1.1", "1.4.3", "2.1.1"]},
        str(tmp_path),
    )
    page_id = create_page(conn, scan_id, "https://example.test")

    # 2 PASS, 1 FAIL, 1 NEEDS_REVIEW, 1 NOT_APPLICABLE
    add_check_result(conn, page_id, "check-1", "PASS", 1.0, None, "1.1.1")
    add_check_result(conn, page_id, "check-2", "PASS", 1.0, None, "1.1.1")
    failed_id = add_check_result(
        conn, page_id, "check-3", "FAIL", 1.0, json.dumps({"title": "Contrast failed"}), "1.4.3"
    )
    add_check_result(conn, page_id, "check-4", "NEEDS_REVIEW", None, None, "2.1.1")
    add_check_result(conn, page_id, "check-5", "NOT_APPLICABLE", 1.0, None, "2.1.1")

    add_finding(
        conn,
        fingerprint="fp1",
        title="Contrast failed",
        check_result_id=failed_id,
        severity="HIGH",
        wcag_criterion="1.4.3",
        public_id="A11Y-2026-000001",
    )

    engine = DecisionEngine(conn)
    metrics = engine.metrics(scan_id)

    # Check that outcomes reconcile from stored results
    assert metrics["pass_count"] == 2
    assert metrics["fail_count"] == 1
    assert metrics["needs_review_count"] == 1
    assert metrics["not_applicable_count"] == 1
    assert metrics["evaluated_check_denominator"] == 4  # 2 pass + 1 fail + 1 needs_review

    # Pass rate must use the explicit denominator
    expected_pass_rate = 2 / 4
    assert metrics["pass_rate"] == pytest.approx(expected_pass_rate)
    assert metrics["pass_rate_formula"] == "PASS / (PASS + FAIL + NEEDS_REVIEW)"

    # Render report and ensure consistent numbers
    rendered = render_report_html(conn, scan_id)
    assert "Element check outcomes:" in rendered
    assert "Automated PASS outcomes: 2" in rendered
    assert "FAIL: 1" in rendered
    assert "NEEDS_REVIEW: 1" in rendered
    assert "not an accessibility score" in rendered
    conn.close()


def test_unknown_outcome_never_becomes_pass():
    """2. Unknown outcome: A test exception or missing evidence never becomes PASS."""
    # Decision with missing AI and missing deterministic result
    item_missing = DecisionInput(rule_id="r1", criterion="1.1.1", applicable=True)
    resolved_missing = resolve_decision(item_missing)
    assert resolved_missing.result != "PASS"
    assert resolved_missing.result != "FAIL"
    assert resolved_missing.result == OutcomeStatus.NEEDS_REVIEW

    # Decision with invalid evidence refs
    item_invalid_refs = DecisionInput(
        rule_id="r2",
        criterion="1.1.1",
        applicable=True,
        evidence_refs_valid=False,
    )
    resolved_invalid = resolve_decision(item_invalid_refs)
    assert resolved_invalid.result == OutcomeStatus.NEEDS_REVIEW
    assert resolved_invalid.result != "PASS"


def test_status_validity():
    """3. Status validity: Only the supported outcome enum is accepted and rendered."""
    for valid in ("FAIL", "PASS", "NEEDS_REVIEW", "NOT_TESTED", "NOT_APPLICABLE"):
        assert normalize_status(valid) == valid

    # Legacy INCONCLUSIVE is mapped to canonical NEEDS_REVIEW
    assert normalize_status("INCONCLUSIVE") == OutcomeStatus.NEEDS_REVIEW

    # Unsupported status raises ValueError
    with pytest.raises(ValueError, match="Invalid outcome status"):
        normalize_status("MAYBE")
    with pytest.raises(ValueError, match="Invalid outcome status"):
        normalize_status("UNKNOWN_STATUS")


def test_deduplication_repeated_shared_component(tmp_path: Path):
    """4. Deduplication: Repeated shared component groups across pages while keeping evidence."""
    conn: sqlite3.Connection = init_db(tmp_path / "dedup.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))

    # Same header element failing on 5 different pages
    for i in range(5):
        page_id = create_page(conn, scan_id, f"https://example.test/page-{i}")
        conn.execute("UPDATE pages SET template_id = 'header-nav' WHERE id = ?", (page_id,))
        conn.commit()

        persist_result(
            conn,
            page_id,
            rule_id=TARGET_SIZE,
            result="FAIL",
            selector="nav.main-nav > a.nav-item",
            criterion="2.5.8",
            detail={
                "title": "Interactive target too small",
                "impact": "moderate",
                "description": "Touch target is less than 24x24px.",
            },
        )

    # Must be consolidated into exactly 1 finding
    findings = conn.execute("SELECT * FROM findings").fetchall()
    assert len(findings) == 1
    assert findings[0]["occurrence_count"] == 5

    urls = json.loads(findings[0]["affected_urls"])
    assert len(urls) == 5
    assert "https://example.test/page-0" in urls
    assert "https://example.test/page-4" in urls

    # Page-level evidence must be retained for each occurrence
    evidence = conn.execute(
        "SELECT * FROM evidence WHERE finding_id = ?", (findings[0]["id"],)
    ).fetchall()
    assert len(evidence) == 5
    conn.close()


def test_finding_separation_different_defects_same_criterion(tmp_path: Path):
    """5. Finding separation: Different defects with the same WCAG criterion remain separate."""
    conn: sqlite3.Connection = init_db(tmp_path / "separation.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test/home")

    # Defect A: Missing alt on header logo
    persist_result(
        conn,
        page_id,
        rule_id=IMAGE_ALT,
        result="FAIL",
        selector="header img.logo",
        criterion="1.1.1",
        detail={"title": "Header logo missing alt", "impact": "serious"},
    )

    # Defect B: Missing alt on footer icon (same criterion 1.1.1, different element)
    persist_result(
        conn,
        page_id,
        rule_id=IMAGE_ALT,
        result="FAIL",
        selector="footer img.social-icon",
        criterion="1.1.1",
        detail={"title": "Footer social icon missing alt", "impact": "minor"},
    )

    findings = conn.execute("SELECT * FROM findings").fetchall()
    assert len(findings) == 2
    selectors = {f["selector"] for f in findings}
    assert "header img.logo" in selectors
    assert "footer img.social-icon" in selectors
    conn.close()


def test_severity_missing_impact_not_silently_upgraded():
    """6. Severity: Missing or unmapped impact is not silently upgraded to High."""
    assert map_engine_impact("critical", engine="axe-core") == "CRITICAL"
    assert map_engine_impact("serious", engine="axe-core") == "HIGH"
    assert map_engine_impact("moderate", engine="axe-core") == "MEDIUM"
    assert map_engine_impact("minor", engine="axe-core") == "LOW"

    # Missing impact must be UNKNOWN, not HIGH!
    assert map_engine_impact(None, engine="axe-core") == "UNKNOWN"
    assert map_engine_impact("", engine="axe-core") == "UNKNOWN"
    assert map_engine_impact("unrecognized-rating", engine="axe-core") == "UNKNOWN"

    # calculate_severity with missing impact returns UNKNOWN
    sev, _ = calculate_severity(
        wcag_level="A", user_impact="unknown", critical_journey=False, occurrences=1
    )
    assert sev == "UNKNOWN"

    # Priority separation
    assert calculate_remediation_priority("CRITICAL") == "P1"
    assert calculate_remediation_priority("UNKNOWN") == "P4"


def test_contrast_evidence_fields(tmp_path: Path):
    """7. Contrast evidence: Report includes colors, ratio, threshold, and text classification."""
    conn: sqlite3.Connection = init_db(tmp_path / "contrast_ev.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")

    persist_result(
        conn,
        page_id,
        rule_id=COLOR_CONTRAST,
        result="FAIL",
        selector="button.cta-btn",
        criterion="1.4.3",
        detail={
            "title": "Insufficient contrast",
            "impact": "serious",
            "fg_color": "#767676",
            "bg_color": "#ffffff",
            "contrast_ratio": 4.48,
            "required_ratio": 4.5,
            "font_size": "14px",
            "font_weight": "normal",
            "text_classification": "normal text",
            "expected_condition": "Contrast ratio >= 4.5:1 (normal text)",
            "observed_condition": (
                "Measured contrast ratio 4.48:1 (fg: #767676, bg: #ffffff, size: 14px)"
            ),
        },
    )

    finding = conn.execute("SELECT * FROM findings WHERE rule_id = ?", (COLOR_CONTRAST,)).fetchone()
    assert finding is not None
    assert "4.48" in finding["observed_condition"]
    assert "4.5:1" in finding["expected_condition"]
    assert "normal text" in finding["expected_condition"]

    rendered = render_report_html(conn, scan_id)
    assert "4.48:1" in rendered
    assert "#767676" in rendered
    conn.close()


def test_keyboard_evidence_focusable_list_alone_cannot_assert_trap():
    """8. Keyboard evidence: A focusable-element list alone cannot assert a keyboard trap."""
    # Static focusable element list without verified exit failure must not assert a trap
    can_assert = assert_keyboard_trap_allowed(
        focusable_elements_only=True, verified_exit_failure=False
    )
    assert can_assert is False

    # Only when exit was actively tested and failed can trap be asserted
    can_assert_verified = assert_keyboard_trap_allowed(
        focusable_elements_only=False, verified_exit_failure=True
    )
    assert can_assert_verified is True


def test_crawler_safety_enforces_boundaries():
    """9. Crawler safety: Off-scope domains are not crawled; configured limits respected."""
    from a11y_audit.safety import is_domain_authorized

    authorized = {"authorized.example.com", "mysite.com"}

    # Authorized domains pass authorization check
    assert is_domain_authorized("https://authorized.example.com/about", authorized) is True
    assert is_domain_authorized("https://sub.mysite.com/contact", authorized) is True
    assert is_domain_authorized("https://other-domain.com", authorized) is False

    # Off-scope domain fails validation with SafetyError
    with pytest.raises(SafetyError, match="not authorized"):
        validate_url("https://malicious-external.test/evil", {"owned.example.com"})

    # SSRF / loopback protection
    with pytest.raises(SafetyError, match="blocked"):
        validate_url("http://127.0.0.1:8080/secret", {"127.0.0.1"})

    # Subdomain check
    assert _same_domain("https://mysite.com/page", "mysite.com") is True
    assert _same_domain("https://sub.mysite.com/page", "mysite.com") is True
    assert _same_domain("https://other.com/page", "mysite.com") is False

    # Non-HTTP URLs rejected
    assert is_http_url("javascript:alert(1)") is False
    assert is_http_url("file:///etc/passwd") is False
    assert is_http_url("https://mysite.com") is True

    # Config limits
    cfg = AppConfig(max_pages_per_site=10, max_depth=2)
    assert cfg.max_pages_per_site == 10
    assert cfg.max_depth == 2


def test_report_rendering_integrity(tmp_path: Path):
    """10. Report rendering: No contradictory totals, missing URLs, or blank criterion states."""
    conn: sqlite3.Connection = init_db(tmp_path / "report_integrity.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test/landing")

    # Add 1 failure finding
    persist_result(
        conn,
        page_id,
        rule_id="target-size",
        result="FAIL",
        selector="a.nav-link",
        criterion="2.5.8",
        detail={
            "title": "Target size below minimum",
            "impact": "moderate",
            "description": "Interactive target is 16x16px.",
            "expected_condition": "Interactive target must be at least 24x24px.",
            "observed_condition": "Measured target is 16x16px.",
            "recommendation": (
                "Increase padding or element dimensions to at least 24x24 CSS pixels."
            ),
        },
    )

    rendered = render_report_html(conn, scan_id)

    # Ensure required sections exist and no banned words
    assert "Pre-Audit Report" in rendered
    assert "Executive summary" in rendered
    assert "Automated coverage disclosure" in rendered
    assert "WCAG coverage &amp; follow-up" in rendered
    assert "55 selected criteria" in rendered
    assert len(re.findall(r"<tr><td>\d\.\d\.\d{1,2}</td>", rendered)) == 55
    assert "not a WCAG 2.2 conformance claim" in rendered

    # No banned compliance claims
    assert "IAAP Conformance Readiness" not in rendered
    assert "compliant" not in rendered.lower() or "meeting requirements" in rendered
    conn.close()


def test_historical_scan_immutability(tmp_path: Path):
    """11. Historical scan: A new scan does not overwrite or mutate a previous scan's results."""
    conn: sqlite3.Connection = init_db(tmp_path / "history.db")

    # First scan
    scan1_id = create_scan(
        conn, ["https://example.test"], {"version": "1.0"}, str(tmp_path / "scan1")
    )
    page1_id = create_page(conn, scan1_id, "https://example.test/home")
    cr1 = add_check_result(conn, page1_id, "image-alt", "FAIL", 1.0, None, "1.1.1")
    add_finding(
        conn,
        fingerprint="fp-scan1",
        title="Scan 1 finding",
        check_result_id=cr1,
        severity="HIGH",
        public_id="A11Y-2026-000001",
    )
    conn.execute("UPDATE scans SET status = 'completed' WHERE id = ?", (scan1_id,))
    conn.commit()

    # Second scan (rescan or new audit)
    scan2_id = create_scan(
        conn, ["https://example.test"], {"version": "2.0"}, str(tmp_path / "scan2")
    )
    assert scan2_id != scan1_id
    page2_id = create_page(conn, scan2_id, "https://example.test/home")
    add_check_result(conn, page2_id, "image-alt", "PASS", 1.0, None, "1.1.1")
    conn.execute("UPDATE scans SET status = 'completed' WHERE id = ?", (scan2_id,))
    conn.commit()

    # Verify Scan 1 remains completely unchanged and unmutated
    scan1_findings = conn.execute(
        """
        SELECT f.* FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ?
        """,
        (scan1_id,),
    ).fetchall()
    assert len(scan1_findings) == 1
    assert scan1_findings[0]["public_id"] == "A11Y-2026-000001"
    assert scan1_findings[0]["title"] == "Scan 1 finding"

    # Verify Scan 2 has its own separate results
    scan2_checks = conn.execute(
        "SELECT result FROM check_results cr JOIN pages p ON cr.page_id = p.id WHERE p.scan_id = ?",
        (scan2_id,),
    ).fetchall()
    assert len(scan2_checks) == 1
    assert scan2_checks[0]["result"] == "PASS"

    conn.close()


def test_regression_metric_reconciliation_with_errors_and_skipped(tmp_path: Path):
    """Regression: Recomputed totals show PASS, FAIL, NEEDS_REVIEW, ERROR, SKIPPED separately.

    Errors never count as pass and are part of evaluated denominator.
    """
    conn: sqlite3.Connection = init_db(tmp_path / "recon.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")

    add_check_result(conn, page_id, "r1", "PASS", 1.0, None, "1.1.1")
    add_check_result(conn, page_id, "r2", "FAIL", 1.0, None, "1.4.3")
    add_check_result(conn, page_id, "r3", "NEEDS_REVIEW", None, None, "2.1.1")
    add_check_result(conn, page_id, "r4", "ERROR", None, "Timeout waiting for DOM", "2.1.2")
    add_check_result(conn, page_id, "r5", "SKIPPED", None, "Skipped due to dependency", "2.4.7")
    add_check_result(conn, page_id, "r6", "NOT_APPLICABLE", 1.0, None, "1.2.1")

    engine = DecisionEngine(conn)
    metrics = engine.metrics(scan_id)

    assert metrics["pass_count"] == 1
    assert metrics["fail_count"] == 1
    assert metrics["needs_review_count"] == 1
    assert metrics["error_count"] == 1
    assert metrics["skipped_count"] == 1
    assert metrics["not_applicable_count"] == 1

    # Errors are part of the evaluated denominator; skipped is not
    assert metrics["evaluated_check_denominator"] == 4  # 1 pass + 1 fail + 1 review + 1 error
    assert metrics["pass_rate"] == pytest.approx(1 / 4)
    assert "ERROR" in metrics["pass_rate_formula"]

    rendered = render_report_html(conn, scan_id)
    assert "Automated PASS outcomes: 1" in rendered
    assert "FAIL: 1" in rendered
    assert "NEEDS_REVIEW: 1" in rendered
    assert "ERROR: 1" in rendered
    assert "SKIPPED: 1" in rendered
    conn.close()


def test_regression_contrast_threshold_consistency(tmp_path: Path):
    """Threshold guidance uses actual visible browser measurements and text sizing."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.contrast import qualify_contrast_target
    from a11y_audit.remediation.colors import contrast_ratio, parse_color
    from a11y_audit.remediation.framework_detect import FrameworkDetection
    from a11y_audit.remediation.suggest import _fallback
    from a11y_audit.remediation.templates import validate_rule_fix_in_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            cases = [
                ('h1', 'hero-title', '#0d1220', '#000614', '160px', '700',
                 3.0, 'large text'),
                ('p', 'body-text', '#999', '#ffffff', '14px', '400',
                 4.5, 'normal text'),
            ]
            for tag, cls, fg, bg, size, weight, threshold, classification in cases:
                selector = f'{tag}.{cls}'
                page.set_content(f'<{tag} class="{cls}" style="color:{fg};background:{bg};'
                                 f'font-size:{size};font-weight:{weight}">Measured text</{tag}>')
                measured = qualify_contrast_target(page, selector)
                assert measured['fix_eligible']
                assert measured['selector'] == measured['remediation_selector'] == selector
                assert measured['selector_match_count'] == 1 and measured['visible'] is True
                assert measured['required_ratio'] == pytest.approx(threshold)
                assert measured['text_classification'] == classification
                assert measured['font_size'] == size and measured['font_weight'] == weight
                assert parse_color(measured['fg_color']) == parse_color(fg)
                assert parse_color(measured['bg_color']) == parse_color(bg)
                assert contrast_ratio(measured['fg_color'], measured['bg_color']) < threshold
                finding = {'rule_id': 'color-contrast', 'selector': selector,
                           'wcag_criterion': '1.4.3', 'detail': json.dumps(measured)}
                suggestion = _fallback(finding, FrameworkDetection('React', 1.0, []))
                guidance_threshold = re.search(
                    r'\bat least\s+(\d+(?:\.\d+)?)\s*:\s*1\b',
                    suggestion.recommended_change,
                )
                assert guidance_threshold is not None
                assert float(guidance_threshold.group(1)) == pytest.approx(
                    measured['required_ratio'],
                )
                assert selector in suggestion.recommended_change
                assert '1.4.3' in suggestion.recommended_change
                assert suggestion.after_code
                color_declaration = re.search(
                    rf'(?m)^{re.escape(selector)}\s*\{{\s*color:\s*(#[0-9A-Fa-f]{{6}})\s*;',
                    suggestion.after_code,
                )
                assert color_declaration is not None
                proposed_color = color_declaration.group(1)
                assert proposed_color in suggestion.recommended_change
                proposed_ratio = contrast_ratio(proposed_color, measured['bg_color'])
                assert proposed_ratio >= measured['required_ratio']
                preview = validate_rule_fix_in_playwright(
                    page, 'color-contrast', selector, measured['html'], suggestion, measured,
                )
                assert preview['status'] == 'PASS'
                assert preview['verification_status'] == 'VERIFIED'
                assert preview['verified_by_rescan'] is True
                assert preview['selector'] == selector and preview['rule_id'] == 'color-contrast'
                assert preview['source_applied'] is False
                assert preview['verification_scope'] == 'browser_snapshot_preview'
                assert preview['claimed_ratio'] == pytest.approx(proposed_ratio)
                assert preview['recheck_ratio'] == pytest.approx(proposed_ratio)
                assert preview['recheck_ratio'] >= measured['required_ratio']
        finally:
            browser.close()


def test_regression_duplicate_review_grouping_and_not_provided_confidence(tmp_path: Path):
    """Regression: Duplicate review items are grouped and missing confidence is 'Not provided'."""
    conn: sqlite3.Connection = init_db(tmp_path / "review_grouping.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")

    # Add 3 duplicate contextual-contrast checks on the same page with blank confidence
    for _ in range(3):
        add_check_result(
            conn,
            page_id,
            "contextual-contrast",
            "NEEDS_REVIEW",
            confidence=None,
            detail=json.dumps({"description": "Text over complex gradient requires visual check"}),
            criterion="1.4.3",
        )

    rendered = render_report_html(conn, scan_id)
    assert "n/a (deterministic)" not in rendered
    assert "3 instance(s) grouped" in rendered
    conn.close()


def test_regression_coverage_matrix_separates_capability_execution_outcome(tmp_path: Path):
    """Regression: Matrix separates capability, execution status, and audit outcome."""
    from a11y_audit.coverage.matrix import build_matrix

    conn: sqlite3.Connection = init_db(tmp_path / "cov_sep.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")

    # Pass 1.1.1, fail 1.4.3
    add_check_result(conn, page_id, "image-alt", "PASS", 1.0, None, "1.1.1")
    add_check_result(conn, page_id, "color-contrast", "FAIL", 1.0, None, "1.4.3")

    matrix = build_matrix(conn, scan_id)
    crit_111 = next(item for item in matrix if item["criterion"] == "1.1.1")
    crit_143 = next(item for item in matrix if item["criterion"] == "1.4.3")
    crit_331 = next(item for item in matrix if item["criterion"] == "3.3.1")

    assert crit_111["execution_status"] == "EXECUTED"
    assert crit_111["audit_outcome"] == "PASS"

    assert crit_143["execution_status"] == "EXECUTED"
    assert crit_143["audit_outcome"] == "FAIL"

    assert crit_331["execution_status"] == "NOT_EXECUTED"
    assert crit_331["audit_outcome"] == "NOT_TESTED"
    conn.close()


def test_regression_pdf_sample_scope_and_two_page_disclosure(tmp_path: Path):
    """Regression: PDF states two-page sample and displays exact sampled URLs."""
    conn: sqlite3.Connection = init_db(tmp_path / "two_page.db")
    scan_id = create_scan(conn, ["https://www.neo.group/"], {}, str(tmp_path))
    create_page(conn, scan_id, "https://www.neo.group/")
    create_page(conn, scan_id, "https://www.neo.group/about-us")

    rendered = render_report_html(conn, scan_id)
    assert "2-page sample audit" in rendered
    assert "https://www.neo.group/" in rendered
    assert "https://www.neo.group/about-us" in rendered
    assert "not a site-wide assessment" in rendered
    conn.close()


def test_regression_scan7_canonical_metrics_and_report_reconciliation():
    """Verify Scan #7 metric arithmetic, review task semantics, and matrix reconciliation."""
    db_path = Path("data/a11y_audit.db")
    if not db_path.is_file():
        pytest.skip("data/a11y_audit.db not present")

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    if conn.execute("SELECT 1 FROM scans WHERE id = 7").fetchone() is None:
        conn.close()
        pytest.skip("Optional historical Scan #7 is absent from data/a11y_audit.db")

    # 1. Metric arithmetic
    engine = DecisionEngine(conn)
    metrics = engine.metrics(7)

    assert metrics["pass_count"] == 195
    assert metrics["fail_count"] == 8
    assert metrics["needs_review_count"] == 14
    assert metrics["not_applicable_count"] == 80
    assert metrics["evaluated_check_denominator"] == 217
    assert metrics["evaluated_check_denominator"] == 195 + 8 + 14
    assert round(metrics["pass_rate"] * 100, 1) == 89.9
    assert metrics["unique_findings_count"] == 5
    assert metrics["total_occurrences"] == 8

    # 2. The historical layout contract explicitly exercises technical mode.
    from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context

    findings, inconclusive, likely_fps, manual_reviews = _finding_data(conn, 7)
    context = _report_context(
        conn, 7, findings, inconclusive,
        likely_false_positives=likely_fps, manual_reviews=manual_reviews,
    )
    rendered = _render_report_context(context, report_detail="technical")
    decoded = unescape(rendered)
    assert "Automated outcome distribution (not an accessibility score)" in rendered
    assert f"Automated PASS outcomes: {metrics['pass_count']}" in rendered
    assert f"NEEDS_REVIEW: {metrics['needs_review_count']}" in rendered
    assert f"NOT_APPLICABLE: {metrics['not_applicable_count']}" in rendered
    assert metrics["pass_rate_formula"] in decoded
    assert f"Evaluated-check denominator: {metrics['evaluated_check_denominator']}" in rendered
    assert context["manual_review_queue"]
    task = context["manual_review_queue"][0]
    assert task["reason_undecided"] in decoded and task["action"] in decoded

    # 3. Scope and manual review queue
    assert "Site-wide (2 pages sampled)" not in rendered
    assert "2-page sample audit" in rendered and "not a site-wide assessment" in rendered
    assert all(page["url"] in decoded for page in context["pages"])

    # 4. Contrast consistency
    assert "Contrast ratio >= 3.00:1 (large text)" in decoded
    assert "meets or exceeds 3.00:1" in decoded

    # 5. Reproduction instructions
    assert "Reproduction Instructions:" in rendered

    # 6. Matrix summary consistency
    assert context["automation_summary"]["executed_count"] == 41
    assert context["automation_summary"]["outcome_pass"] == 28
    assert "Execution on Sample:</strong> 41 Executed" in rendered
    assert "Sample Outcomes:</strong> 28 PASS" in rendered
    conn.close()
