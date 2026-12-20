"""Report and finding invariant checks.

Invariants checked on any scan report output:
1. Executive summary counts equal counts derived from findings and the 55-criterion matrix.
2. No finding contains a URL query string.
3. Every finding with a screenshot path points to an existing non-blank file.
4. No remediation snippet contains placeholder text
   ("accessible update", "Descriptive destination", "TODO").

Known pipeline violations are marked xfail with references to the fixing parts.
"""

from __future__ import annotations

import contextlib
import http.server
import json
import re
import sqlite3
import threading
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import pytest

from a11y_audit import safety
from a11y_audit.checks._common import truncate_html_at_tag_boundary
from a11y_audit.config import load_config
from a11y_audit.report.builder import (
    _finding_data,
    _report_context,
    build_finding_presentation,
)
from a11y_audit.scan import run_scan

PROHIBITED_PLACEHOLDERS = frozenset({"accessible update", "descriptive destination", "todo"})


# --- Core Invariant Checkers ---


def assert_executive_summary_counts_match(context: dict[str, Any]) -> None:
    """Invariant 1: Executive summary counts equal finding counts and matrix counts."""
    findings = context.get("findings", [])
    summary = context.get("summary", {})
    matrix = context.get("coverage_matrix", [])
    criterion_metrics = context.get("criterion_metrics", {})

    # Findings accounting
    expected_findings_count = len(findings)
    assert summary.get("finding_count") == expected_findings_count, (
        f"Summary finding_count {summary.get('finding_count')} != {expected_findings_count}"
    )

    expected_occurrences = sum(int(f.get("occurrence_count") or 1) for f in findings)
    assert summary.get("total_occurrences") == expected_occurrences, (
        f"Summary total_occurrences {summary.get('total_occurrences')} != {expected_occurrences}"
    )

    # Severity breakdown reconciliation
    severity_counter = Counter(f.get("severity") or "UNKNOWN" for f in findings)
    summary_sev_dict = dict(summary.get("severity", []))
    assert summary_sev_dict == dict(sorted(severity_counter.items())), (
        f"Summary severity {summary_sev_dict} != {dict(sorted(severity_counter.items()))}"
    )
    assert sum(summary_sev_dict.values()) == expected_findings_count

    # Priority breakdown reconciliation
    priority_counter = Counter(f.get("priority") or "P4" for f in findings)
    summary_prio_dict = dict(summary.get("priority", []))
    assert summary_prio_dict == dict(sorted(priority_counter.items())), (
        f"Summary priority {summary_prio_dict} != {dict(sorted(priority_counter.items()))}"
    )
    assert sum(summary_prio_dict.values()) == expected_findings_count

    # 55-criterion matrix accounting
    assert len(matrix) == 55, f"Coverage matrix length is {len(matrix)}, expected 55"
    outcome_counts = Counter(item.get("audit_outcome", "NOT_TESTED") for item in matrix)

    assert criterion_metrics.get("pass_count") == outcome_counts["PASS"]
    assert criterion_metrics.get("fail_count") == outcome_counts["FAIL"]
    assert criterion_metrics.get("review_count") == outcome_counts["NEEDS_REVIEW"]
    assert criterion_metrics.get("not_applicable_count") == outcome_counts["NOT_APPLICABLE"]
    assert criterion_metrics.get("not_tested_count") == outcome_counts["NOT_TESTED"]

    total_matrix_outcomes = sum(outcome_counts.values())
    assert total_matrix_outcomes == 55, (
        f"Total matrix outcomes sum to {total_matrix_outcomes}, expected 55"
    )


def assert_no_url_query_strings(findings: list[dict[str, Any]]) -> None:
    """Invariant 2: No finding contains a URL query string."""
    violations: list[str] = []

    for f in findings:
        fid = f.get("public_id") or f.get("id") or f.get("title") or "finding"

        # Check primary URL
        primary_url = f.get("url")
        if primary_url and primary_url != "Cross-page":
            parsed = urlparse(str(primary_url))
            if parsed.query:
                violations.append(f"Finding {fid} primary URL has query: '{primary_url}'")

        # Check affected URLs list
        raw_affected = f.get("affected_urls")
        affected_list: list[str] = []
        if isinstance(raw_affected, list):
            affected_list = raw_affected
        elif isinstance(raw_affected, str) and raw_affected:
            try:
                parsed_json = json.loads(raw_affected)
                if isinstance(parsed_json, list):
                    affected_list = [str(u) for u in parsed_json]
                else:
                    affected_list = [raw_affected]
            except (ValueError, TypeError):
                affected_list = [raw_affected]

        for url in affected_list:
            if url and url != "Cross-page":
                parsed = urlparse(str(url))
                if parsed.query:
                    violations.append(f"Finding {fid} affected URL has query: '{url}'")

    assert not violations, (
        f"Invariant violation: {len(violations)} finding URL(s) contain query strings:\n"
        + "\n".join(violations[:10])
    )


def assert_screenshots_exist_and_non_blank(
    findings: list[dict[str, Any]],
    output_dir: Path | str | None = None,
) -> None:
    """Invariant 3: Every finding with a screenshot path points to an existing non-blank file."""
    violations: list[str] = []
    base = Path(output_dir) if output_dir else None

    for f in findings:
        fid = f.get("public_id") or f.get("id") or f.get("title") or "finding"
        evidence_list = f.get("evidence") or []

        for ev in evidence_list:
            if not isinstance(ev, dict):
                continue
            ev_type = str(ev.get("evidence_type") or "").lower()
            file_path_str = ev.get("file_path")

            if "screenshot" in ev_type and file_path_str:
                p = Path(file_path_str)
                if not p.is_absolute() and base:
                    p = base / p

                if not p.exists():
                    violations.append(f"Finding {fid}: Screenshot file does not exist: {p}")
                elif not p.is_file():
                    violations.append(f"Finding {fid}: Screenshot path is not a file: {p}")
                elif p.stat().st_size == 0:
                    violations.append(f"Finding {fid}: Screenshot file is blank (0 bytes): {p}")

    assert not violations, (
        f"Invariant violation: {len(violations)} invalid screenshot(s):\n"
        + "\n".join(violations[:10])
    )


def assert_no_placeholder_remediations(findings: list[dict[str, Any]]) -> None:
    """Invariant 4: No remediation snippet contains placeholder text."""
    violations: list[str] = []

    fields_to_check = (
        "recommendation",
        "before_code",
        "after_code",
        "remediation",
        "remediation_verification",
    )

    for f in findings:
        fid = f.get("public_id") or f.get("id") or f.get("title") or "finding"

        for field_name in fields_to_check:
            val = str(f.get(field_name) or "").lower()
            for placeholder in PROHIBITED_PLACEHOLDERS:
                if placeholder in val:
                    violations.append(
                        f"Finding {fid} field '{field_name}' contains placeholder "
                        f"'{placeholder}': {val[:100]}..."
                    )

    assert not violations, (
        f"Invariant violation: {len(violations)} finding(s) contain placeholder remediation text:\n"
        + "\n".join(violations[:10])
    )


def assert_contrast_summary_matches_details(findings: list[dict[str, Any]]) -> None:
    """Invariant 5: Any color/ratio in the summary must equal the one in details."""
    violations: list[str] = []

    for f in findings:
        rule_id = str(f.get("rule_id") or f.get("cr_rule_id") or "").lower()
        if "contrast" not in rule_id:
            continue

        fid = f.get("public_id") or f.get("id") or "contrast-finding"
        detail = f.get("finding_detail")
        if not detail and "detail" in f:
            raw_d = f.get("detail")
            if isinstance(raw_d, str):
                try:
                    detail = json.loads(raw_d)
                except Exception:
                    detail = {}
            elif isinstance(raw_d, dict):
                detail = raw_d
        if not isinstance(detail, dict):
            detail = {}

        # Detail values
        detail_fg = str(detail.get("fg_color") or "").lower().strip()
        detail_bg = str(detail.get("bg_color") or "").lower().strip()
        detail_ratio = detail.get("contrast_ratio")
        detail_ratio_float = None
        if detail_ratio is not None:
            with contextlib.suppress(ValueError):
                detail_ratio_float = round(float(detail_ratio), 2)

        fields_to_check = [
            str(f.get("title") or ""),
            str(f.get("description") or ""),
            str(f.get("observed_condition") or ""),
            str(f.get("reproduction_steps") or ""),
            str(f.get("severity_rationale") or ""),
        ]
        combined_text = " ".join(fields_to_check)

        # Check hex colors in summary text against detail colors
        hex_colors = [c.lower() for c in re.findall(r"#[0-9a-fA-F]{3,8}\b", combined_text)]
        allowed_colors = {c for c in (detail_fg, detail_bg) if c}
        for color in hex_colors:
            if (
                allowed_colors
                and color not in allowed_colors
                and color not in {"#ffffff", "#000000"}
            ):
                violations.append(
                    f"Finding {fid}: summary mentions color {color} not in details {allowed_colors}"
                )

        # Check measured ratios in summary text against detail ratio
        ratio_matches = re.findall(
            r"(?:ratio|of|observed)\s+([0-9]+\.[0-9]+)(?::1)?", combined_text, re.IGNORECASE
        )
        standard_thresholds = {3.0, 4.5, 7.0}
        for r_str in ratio_matches:
            with contextlib.suppress(ValueError):
                r_val = round(float(r_str), 2)
                if (
                    r_val not in standard_thresholds
                    and detail_ratio_float is not None
                    and abs(r_val - detail_ratio_float) > 0.05
                ):
                    violations.append(
                        f"Finding {fid}: summary ratio {r_val} != detail ratio {detail_ratio_float}"
                    )

    assert not violations, (
        "Invariant violation: contrast summary does not match detail:\n"
        + "\n".join(violations[:10])
    )


def assert_cross_page_evidence_is_page_level(findings: list[dict[str, Any]]) -> None:
    """Invariant 6: Cross-page findings must list evidence as page-level items, never 'label'."""
    violations: list[str] = []

    for f in findings:
        rule_id = str(f.get("rule_id") or f.get("cr_rule_id") or "").lower()
        is_cross_page = (
            rule_id
            in {
                "page-titles-unique",
                "consistent-help",
                "consistent-navigation",
                "consistent-identification",
            }
            or str(f.get("url") or "") == "Cross-page"
            or str(f.get("wcag_criterion") or "") in {"2.4.2", "3.2.6", "3.2.3", "3.2.4"}
        )
        if not is_cross_page:
            continue

        fid = f.get("public_id") or f.get("id") or rule_id
        evidence_list = f.get("evidence") or []

        for ev in evidence_list:
            if not isinstance(ev, dict):
                continue
            etype = str(ev.get("evidence_type") or "").lower()
            content = str(ev.get("content") or "")
            snippet = str(ev.get("dom_snippet") or "")

            if "<label" in content.lower() or "<label" in snippet.lower():
                violations.append(
                    f"Finding {fid}: cross-page evidence contains '<label>': {content[:80]}"
                )
            if etype not in {
                "page_level_item",
                "page_title",
                "help_link_location",
                "note",
            } and ("element" in etype or "selector" in etype):
                violations.append(
                    f"Finding {fid}: cross-page evidence has non-page-level type '{etype}'"
                )

    assert not violations, (
        "Invariant violation: cross-page findings contain invalid evidence records:\n"
        + "\n".join(violations[:10])
    )


def assert_no_pass_matrix_with_open_findings(context: dict[str, Any]) -> None:
    """Invariant 7: Matrix outcome cannot be PASS for any criterion with open/active findings."""
    findings = context.get("findings", [])
    matrix = context.get("coverage_matrix", [])
    matrix_by_criterion = {
        str(item.get("criterion")): str(item.get("audit_outcome")) for item in matrix
    }

    # Criteria with active findings (not resolved or likely false positive)
    criteria_with_findings = {
        str(f.get("wcag_criterion"))
        for f in findings
        if f.get("wcag_criterion")
        and str(f.get("status", "")).upper() not in {"RESOLVED", "LIKELY_FALSE_POSITIVE"}
    }

    violations: list[str] = []
    for crit in sorted(criteria_with_findings):
        outcome = matrix_by_criterion.get(crit)
        if outcome == "PASS":
            violations.append(
                f"Criterion {crit} has active findings but coverage matrix outcome is PASS"
            )

    assert not violations, (
        "Invariant violation: matrix reports PASS despite active findings:\n"
        + "\n".join(violations)
    )


def assert_summary_arithmetic_derives_from_one_list(context: dict[str, Any]) -> None:
    """Invariant 8: root-cause issues, open issues, and priorities derive from one list."""
    findings = context.get("findings", [])
    summary = context.get("summary", {})
    accounting = context.get("accounting", {})
    metrics = context.get("metrics", {})

    open_findings = [
        f
        for f in findings
        if str(f.get("status", "")).upper() not in {"RESOLVED", "LIKELY_FALSE_POSITIVE"}
    ]

    total_findings_count = len(findings)
    open_findings_count = len(open_findings)

    # 1. Summary finding_count and accounting unique_root_cause_issues match len(findings)
    assert summary.get("finding_count") == total_findings_count, (
        f"Summary finding_count {summary.get('finding_count')} != {total_findings_count}"
    )
    if "unique_root_cause_issues" in accounting:
        acc_unique = accounting["unique_root_cause_issues"]
        assert acc_unique == total_findings_count, (
            f"Accounting unique_root_cause_issues {acc_unique} != {total_findings_count}"
        )
    if "unique_findings_count" in metrics:
        assert metrics["unique_findings_count"] == total_findings_count

    # 2. Open issues match len(open_findings)
    if "open_issues" in summary:
        assert summary["open_issues"] == open_findings_count, (
            f"Summary open_issues {summary['open_issues']} != {open_findings_count}"
        )
    if "open_issues" in accounting:
        assert accounting["open_issues"] == open_findings_count, (
            f"Accounting open_issues {accounting['open_issues']} != {open_findings_count}"
        )
    if "open_findings_count" in metrics:
        assert metrics["open_findings_count"] == open_findings_count

    # 3. Sum of findings by priority equals total findings
    priority_counts = dict(summary.get("priority", []))
    assert sum(priority_counts.values()) == total_findings_count, (
        f"Sum of priority counts {sum(priority_counts.values())} != {total_findings_count}"
    )


# --- Reusable Test Server Setup ---

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()


class Handler(http.server.SimpleHTTPRequestHandler):
    """Serve fixture files with query-param testing support."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture(scope="module")
def local_server():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


@pytest.fixture(autouse=True)
def allow_local(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )


# --- Unit Tests on Clean and Invalid Synthesis Data ---


def test_unit_executive_summary_counts_invariant_valid() -> None:
    """Synthetic context with matching counts satisfies invariant 1."""
    matrix = [{"criterion": f"1.1.{i}", "audit_outcome": "PASS"} for i in range(1, 31)] + [
        {"criterion": f"2.1.{i}", "audit_outcome": "NOT_TESTED"} for i in range(1, 26)
    ]
    findings = [
        {"severity": "HIGH", "priority": "P2", "occurrence_count": 2},
        {"severity": "MEDIUM", "priority": "P3", "occurrence_count": 1},
    ]
    context = {
        "findings": findings,
        "inconclusive": [],
        "summary": {
            "finding_count": 2,
            "total_occurrences": 3,
            "severity": [("HIGH", 1), ("MEDIUM", 1)],
            "priority": [("P2", 1), ("P3", 1)],
        },
        "coverage_matrix": matrix,
        "criterion_metrics": {
            "pass_count": 30,
            "fail_count": 0,
            "review_count": 0,
            "not_applicable_count": 0,
            "not_tested_count": 25,
        },
    }
    assert_executive_summary_counts_match(context)


def test_unit_no_url_query_strings_invariant_valid() -> None:
    """Clean URLs without queries pass invariant 2."""
    findings = [
        {"url": "https://example.com/about", "affected_urls": '["https://example.com/about"]'},
        {"url": "https://example.com/contact", "affected_urls": '["https://example.com/contact"]'},
    ]
    assert_no_url_query_strings(findings)


def test_unit_screenshots_exist_and_non_blank_valid(tmp_path: Path) -> None:
    """Valid non-blank screenshot file passes invariant 3."""
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"\x89PNG\r\n\x1a\nfakeimagebytes")
    findings = [
        {
            "id": 1,
            "evidence": [{"evidence_type": "screenshot", "file_path": str(shot)}],
        }
    ]
    assert_screenshots_exist_and_non_blank(findings)


def test_unit_no_placeholder_remediations_valid() -> None:
    """Genuine remediation advice without placeholders passes invariant 4."""
    findings = [
        {
            "public_id": "F-001",
            "recommendation": "Add descriptive aria-label='Previous slide' to the button element.",
            "after_code": "<button aria-label='Previous slide'>...</button>",
        }
    ]
    assert_no_placeholder_remediations(findings)


def test_unit_no_pass_matrix_with_open_findings_valid() -> None:
    """Matrix where criteria with findings are FAIL or REVIEW passes invariant 7."""
    context = {
        "findings": [
            {"wcag_criterion": "4.1.2", "status": "CONFIRMED"},
            {"wcag_criterion": "2.4.2", "status": "NEEDS_REVIEW"},
        ],
        "coverage_matrix": [
            {"criterion": "4.1.2", "audit_outcome": "FAIL"},
            {"criterion": "2.4.2", "audit_outcome": "NEEDS_REVIEW"},
            {"criterion": "1.1.1", "audit_outcome": "PASS"},
        ],
    }
    assert_no_pass_matrix_with_open_findings(context)


def test_unit_no_pass_matrix_with_open_findings_violation_raises() -> None:
    """Matrix reporting PASS for a criterion with open findings raises AssertionError."""
    context = {
        "findings": [
            {"wcag_criterion": "4.1.2", "status": "CONFIRMED"},
        ],
        "coverage_matrix": [
            {"criterion": "4.1.2", "audit_outcome": "PASS"},
        ],
    }
    with pytest.raises(AssertionError, match="Criterion 4.1.2 has active findings"):
        assert_no_pass_matrix_with_open_findings(context)


def test_unit_summary_arithmetic_derives_from_one_list() -> None:
    """Summary metrics, accounting, and priority breakdown reconcile to len(findings)."""
    findings = [
        {"severity": "CRITICAL", "priority": "P1", "status": "CONFIRMED"},
        {"severity": "HIGH", "priority": "P2", "status": "NEEDS_REVIEW"},
        {"severity": "LOW", "priority": "P4", "status": "LIKELY_FALSE_POSITIVE"},
    ]
    context = {
        "findings": findings,
        "summary": {
            "finding_count": 3,
            "open_issues": 2,
            "priority": [("P1", 1), ("P2", 1), ("P4", 1)],
        },
        "accounting": {
            "unique_root_cause_issues": 3,
            "open_issues": 2,
        },
        "metrics": {
            "unique_findings_count": 3,
            "open_findings_count": 2,
        },
    }
    assert_summary_arithmetic_derives_from_one_list(context)


# --- Integration Tests on Live Scan Outputs ---


def test_scan_invariant_executive_summary_counts(local_server: int, tmp_path: Path) -> None:
    """Live scan output must satisfy executive summary count accounting."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    ctx = _report_context(conn, scan_res.scan_id, f_data[0], f_data[1])
    conn.close()

    assert_executive_summary_counts_match(ctx)


def test_scan_invariant_no_query_strings(local_server: int, tmp_path: Path) -> None:
    """Scan on URL with query strings must not leak query strings into findings."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html?session=abc123&utm_source=test"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    assert_no_url_query_strings(f_data[0])


def test_scan_invariant_screenshots_exist_and_non_blank(local_server: int, tmp_path: Path) -> None:
    """All generated screenshot evidence files in a scan must exist and be non-empty."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")
    out_dir = tmp_path / "out"

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_dir),
        no_ai=True,
        clean=False,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    assert_screenshots_exist_and_non_blank(f_data[0], output_dir=out_dir)


def test_scan_invariant_no_placeholder_remediations(local_server: int, tmp_path: Path) -> None:
    """Scan findings must not contain placeholder remediation snippets."""
    url = f"http://127.0.0.1:{local_server}/carousel_arrows.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    assert_no_placeholder_remediations(f_data[0])


def test_unit_contrast_summary_matches_details_valid() -> None:
    findings = [
        {
            "id": 1,
            "rule_id": "color-contrast",
            "title": (
                "Element has insufficient color contrast of 3.25 "
                "(foreground color: #ac8a3a, background color: #ffffff)"
            ),
            "observed_condition": "Measured contrast ratio 3.25:1 (fg: #ac8a3a, bg: #ffffff).",
            "finding_detail": {
                "fg_color": "#ac8a3a",
                "bg_color": "#ffffff",
                "contrast_ratio": 3.25,
            },
        }
    ]
    assert_contrast_summary_matches_details(findings)


def test_unit_contrast_summary_matches_details_mismatch_raises() -> None:
    findings = [
        {
            "id": 1,
            "rule_id": "color-contrast",
            "title": (
                "Element has insufficient color contrast of 3.31 "
                "(foreground color: #8d8d8d, background color: #ffffff)"
            ),
            "observed_condition": "Measured contrast ratio 3.31:1 (fg: #8d8d8d, bg: #ffffff).",
            "finding_detail": {
                "fg_color": "#ac8a3a",
                "bg_color": "#ffffff",
                "contrast_ratio": 3.25,
            },
        }
    ]
    with pytest.raises(AssertionError, match="summary mentions color #8d8d8d"):
        assert_contrast_summary_matches_details(findings)


def test_unit_truncate_html_at_tag_boundary() -> None:
    html = (
        '<div class="card"><span class="badge">Active</span><p>Description text goes here</p></div>'
    )
    truncated = truncate_html_at_tag_boundary(html, max_length=50)
    assert truncated.endswith("…")
    assert not re.search(r"<[^>]*…", truncated)
    assert truncate_html_at_tag_boundary("<p>Short</p>", max_length=100) == "<p>Short</p>"


def test_unit_build_finding_presentation() -> None:
    source_item = {
        "rule_id": "color-contrast",
        "wcag_criterion": "1.4.3",
        "url": "https://example.com/test",
        "finding_detail": {
            "fg_color": "#ac8a3a",
            "bg_color": "#ffffff",
            "contrast_ratio": 3.25,
            "required_ratio": 4.5,
        },
        "dom_snippet": '<a href="#" style="color: #ac8a3a;">Click here</a>',
    }
    presentation = build_finding_presentation(dict(source_item))
    assert presentation["rule_id"] == "color-contrast"
    assert "3.25" in presentation["observed_condition"]
    assert "#ac8a3a" in presentation["observed_condition"]
    assert presentation["priority"] in {"P1", "P2", "P3", "P4"}
    assert presentation["severity"] in {"CRITICAL", "HIGH", "MEDIUM", "LOW"}
    assert "Rubric factors:" in presentation["severity_rationale"]
    assert "measurement" in presentation["recommendation"].lower()
    # Static colors do not establish a visible, unobstructed, unique rendered target.
    assert presentation["after_code"] == ""
    assert not presentation.get("suggested_fix")


def test_scan_contrast_gold_link_summary_matches_details(local_server: int, tmp_path: Path) -> None:
    """contrast_gold_link.html produces consistent numbers across summary and detail."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    findings = f_data[0]
    contrast_findings = [f for f in findings if "contrast" in str(f.get("rule_id") or "").lower()]
    assert len(contrast_findings) >= 2, (
        f"Expected at least 2 contrast findings, got {len(contrast_findings)}"
    )

    # Invariant check: any color/ratio in summary equals details
    assert_contrast_summary_matches_details(contrast_findings)

    # Verify that each finding's values are distinct and not cross-contaminated
    colors_found = {
        (f.get("finding_detail") or {}).get("fg_color", "").lower() for f in contrast_findings
    }
    assert "#ac8a3a" in colors_found
    assert "#8d8d8d" in colors_found


def test_cross_page_findings_evidence_is_page_level_never_label(
    local_server: int, tmp_path: Path
) -> None:
    """Cross-page findings (2.4.2) list evidence as page-level items, never 'label'."""
    urls = [
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup1.html",
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup2.html",
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup3.html",
    ]
    cfg = load_config()
    cfg.max_pages_per_site = 5
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        urls,
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    findings = f_data[0]
    # Check invariant on all findings
    assert_cross_page_evidence_is_page_level(findings)

    # Specifically check the duplicate titles cross-page finding
    title_findings = [f for f in findings if str(f.get("wcag_criterion") or "") == "2.4.2"]
    assert title_findings, "Expected at least one 2.4.2 (Page Titled) cross-page finding"
    for tf in title_findings:
        evidence = tf.get("evidence") or []
        assert evidence, "Cross-page finding should have evidence attached"
        for ev in evidence:
            assert ev.get("evidence_type") == "page_level_item"
            assert "<label" not in str(ev.get("content") or "").lower()


def test_empty_name_button_matrix_412_fail(local_server: int, tmp_path: Path) -> None:
    """Empty-name button appears as 4.1.2 FAIL, and coverage matrix shows 4.1.2 FAIL (not PASS)."""
    url = f"http://127.0.0.1:{local_server}/carousel_arrows.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    ctx = _report_context(conn, scan_res.scan_id, f_data[0], f_data[1])
    conn.close()

    findings = f_data[0]
    # Check that button-name rule appears with criterion 4.1.2
    button_findings = [
        f
        for f in findings
        if str(f.get("rule_id") or "") in {"button-name", "input-button-name"}
        or "button" in str(f.get("rule_id") or "").lower()
    ]
    assert button_findings, (
        f"Expected button name finding, got: {[f.get('rule_id') for f in findings]}"
    )

    # Verify every button finding has wcag_criterion == 4.1.2 (not 2.4.4!)
    for bf in button_findings:
        assert bf.get("wcag_criterion") == "4.1.2", (
            f"Button finding mapped to {bf.get('wcag_criterion')}, expected 4.1.2"
        )
        assert bf.get("severity") in {"HIGH", "MEDIUM", "CRITICAL"}

    # Coverage matrix check
    matrix = ctx.get("coverage_matrix", [])
    matrix_by_criterion = {
        str(item.get("criterion")): str(item.get("audit_outcome")) for item in matrix
    }
    assert matrix_by_criterion.get("4.1.2") == "FAIL", (
        f"Expected 4.1.2 audit_outcome to be FAIL, got {matrix_by_criterion.get('4.1.2')}"
    )

    # Invariant checks
    assert_no_pass_matrix_with_open_findings(ctx)
    assert_summary_arithmetic_derives_from_one_list(ctx)


def test_duplicate_titles_matrix_review(local_server: int, tmp_path: Path) -> None:
    """Duplicate titles produce a REVIEW finding and matrix outcome REVIEW (not FAIL)."""
    urls = [
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup1.html",
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup2.html",
        f"http://127.0.0.1:{local_server}/duplicate_titles/dup3.html",
    ]
    cfg = load_config()
    cfg.max_pages_per_site = 5
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        urls,
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    ctx = _report_context(conn, scan_res.scan_id, f_data[0], f_data[1])
    conn.close()

    findings = f_data[0]
    title_findings = [f for f in findings if str(f.get("wcag_criterion") or "") == "2.4.2"]
    assert title_findings, "Expected 2.4.2 finding"
    for tf in title_findings:
        outcome = str(tf.get("status") or tf.get("audit_outcome") or "").upper()
        # Should be REVIEW (or NEEDS_REVIEW), never FAIL
        assert "FAIL" not in outcome, f"Duplicate titles finding should not be FAIL, got {outcome}"

    matrix = ctx.get("coverage_matrix", [])
    matrix_by_criterion = {
        str(item.get("criterion")): str(item.get("audit_outcome")) for item in matrix
    }
    assert matrix_by_criterion.get("2.4.2") == "NEEDS_REVIEW", (
        f"Expected 2.4.2 outcome to be NEEDS_REVIEW, got {matrix_by_criterion.get('2.4.2')}"
    )

    # Invariants
    assert_no_pass_matrix_with_open_findings(ctx)
    assert_summary_arithmetic_derives_from_one_list(ctx)


def test_policy_viewer_safe_identifier() -> None:
    """Policy viewer URLs are reduced to path + human-readable title without query params."""
    from a11y_audit.url_utils import sanitize_url

    raw_url = (
        "https://example.com/policy-viewer"
        "?title=Risk%20Management%20Policy"
        "&doc=s3://bucket/key.pdf"
        "&X-Amz-Signature=abcdef123456"
        "&token=xyz789"
    )
    sanitized = sanitize_url(raw_url)
    assert sanitized == "/policy-viewer [Risk Management Policy]"

    # If title is missing, keep only path
    no_title = "https://example.com/policy-viewer?token=secret123"
    assert sanitize_url(no_title) == "/policy-viewer"


def test_two_consecutive_scans_produce_identical_ids_and_order(
    local_server: int, tmp_path: Path
) -> None:
    """Consecutive scans of identical fixtures produce deterministic IDs and ordering."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"

    # Scan A
    cfg_a = load_config()
    cfg_a.max_pages_per_site = 1
    cfg_a.database_path = str(tmp_path / "scan_a.db")
    out_a = tmp_path / "out_a"
    scan_a = run_scan(
        [url],
        cfg_a,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_a),
        no_ai=True,
        clean=True,
    )

    # Scan B
    cfg_b = load_config()
    cfg_b.max_pages_per_site = 1
    cfg_b.database_path = str(tmp_path / "scan_b.db")
    out_b = tmp_path / "out_b"
    scan_b = run_scan(
        [url],
        cfg_b,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_b),
        no_ai=True,
        clean=True,
    )

    conn_a = sqlite3.connect(cfg_a.database_path)
    conn_a.row_factory = sqlite3.Row
    f_data_a = _finding_data(conn_a, scan_a.scan_id)
    conn_a.close()

    conn_b = sqlite3.connect(cfg_b.database_path)
    conn_b.row_factory = sqlite3.Row
    f_data_b = _finding_data(conn_b, scan_b.scan_id)
    conn_b.close()

    findings_a = f_data_a[0]
    findings_b = f_data_b[0]

    assert len(findings_a) > 0, "Scan A should produce findings"
    assert len(findings_a) == len(findings_b), "Finding counts must match across scans"

    ids_a = [str(f.get("id")) for f in findings_a]
    ids_b = [str(f.get("id")) for f in findings_b]

    assert ids_a == ids_b, f"Finding IDs must match exactly:\nA: {ids_a}\nB: {ids_b}"

    # Also verify occurrence IDs are distinct occurrence sequences
    occ_a = [str(f.get("occurrence_id")) for f in findings_a]
    assert all(o.startswith("OCC-") for o in occ_a if o != "None")


def test_secret_scanner_regex_on_artifacts(local_server: int, tmp_path: Path) -> None:
    """Artifacts (PDF, JSON, HTML, appendix) must not contain query strings or secret patterns."""
    import pypdf

    from a11y_audit.report.builder import build_report

    secret_url = (
        f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
        "?AWSAccessKeyId=AKIAIOSFODNN7EXAMPLE"
        "&Signature=vjbyPxybdZaNmGa%2ByT272YEAiv4%3D"
        "&X-Amz-Signature=abcdef123456"
        "&token=secrettoken999"
        "&key=secretkey123"
    )

    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan_secret.db")
    out_dir = tmp_path / "out_secret"

    scan_res = run_scan(
        [secret_url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_dir),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    pdf_path = out_dir / "report.pdf"
    build_report(conn, scan_res.scan_id, pdf_path)

    # Also simulate AI run with model triage
    conn.execute(
        """
        INSERT INTO ai_runs (
            scan_id, analyzer, rule_id, model_name, raw_model_output,
            cache_hit, latency_seconds, final_state
        ) VALUES (
            ?, 'triage', 'color-contrast', 'qwen2.5vl:7b',
            '{"verdict": "confirmed"}', 0, 0.5, 'SUCCESS'
        )
        """,
        (scan_res.scan_id,),
    )
    conn.commit()
    pdf_ai_path = out_dir / "report_ai.pdf"
    build_report(conn, scan_res.scan_id, pdf_ai_path)
    conn.close()

    forbidden_patterns = [
        re.compile(r"AKIA[0-9A-Z]{16}"),
        re.compile(r"X-Amz-Signature", re.IGNORECASE),
        re.compile(r"Signature=", re.IGNORECASE),
        re.compile(r"token=", re.IGNORECASE),
        re.compile(r"key=", re.IGNORECASE),
    ]

    # Collect all text from generated artifacts in out_dir
    files_checked = 0
    for p in out_dir.rglob("*"):
        if not p.is_file():
            continue
        text_content = ""
        if p.suffix.lower() == ".pdf":
            reader = pypdf.PdfReader(str(p))
            text_content = "".join(page.extract_text() or "" for page in reader.pages)
        elif p.suffix.lower() in {".json", ".html", ".txt", ".csv"}:
            text_content = p.read_text(encoding="utf-8", errors="replace")
        else:
            continue

        files_checked += 1
        for pat in forbidden_patterns:
            match = pat.search(text_content)
            assert not match, (
                f"Secret pattern '{pat.pattern}' leaked into artifact '{p.name}': "
                f"matched '{match.group(0)}'"
            )

    assert files_checked >= 3, f"Expected at least 3 artifacts to be checked, found {files_checked}"


def test_no_ai_mode_suppression(local_server: int, tmp_path: Path) -> None:
    """When AI is disabled, no AI sections, models, or AI-suggested labels appear."""
    from a11y_audit.report.builder import build_report

    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan_no_ai.db")
    out_dir = tmp_path / "out_no_ai"

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(out_dir),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    pdf_path = out_dir / "report.pdf"
    rendered_html = build_report(conn, scan_res.scan_id, pdf_path)
    conn.close()

    assert "AI: disabled" in rendered_html
    assert "AI-SUGGESTED" not in rendered_html.upper()
    # Model names belong to the report surface, not encoded raster bytes.
    # Preserve every other source byte, including text, attributes, and scripts.
    import base64
    from html.parser import HTMLParser
    from io import BytesIO

    from PIL import Image

    def without_inline_png_payloads(markup: str) -> str:
        line_offsets = [0]
        line_offsets.extend(match.end() for match in re.finditer("\n", markup))
        payload_ranges: list[tuple[int, int]] = []

        class ImagePayloadRanges(HTMLParser):
            def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
                if tag != "img":
                    return
                sources = [value for name, value in attrs if name == "src"]
                if len(sources) != 1:
                    return
                raw_tag = self.get_starttag_text()
                tag_open = re.match(r'<\s*img\b', raw_tag, re.I)
                assert tag_open is not None
                attribute = re.compile(
                    r"\s+(?P<name>[^\s\"'<>/=]+)(?:\s*=\s*(?:"
                    r'"(?P<double>[^"]*)"|'
                    r"'(?P<single>[^']*)'|(?P<bare>[^\s\"'=<>`]+)))?"
                )
                cursor = tag_open.end()
                source_span = None
                while not re.fullmatch(r'\s*/?>', raw_tag[cursor:]):
                    token = attribute.match(raw_tag, cursor)
                    if token is None:
                        return  # Malformed/ambiguous tags remain fully visible.
                    if token.group('name').lower() == 'src':
                        quoted = 'double' if token.group('double') is not None else 'single'
                        if source_span is not None or token.group(quoted) is None:
                            return
                        source_span = token.span(quoted)
                    cursor = token.end()
                if source_span is None:
                    return
                source_start, source_end = source_span
                source_value = raw_tag[source_start:source_end]
                source = re.fullmatch(
                    r'data:image/png;base64,(?P<payload>[A-Za-z0-9+/]+={0,2})',
                    source_value,
                    re.I,
                )
                if source is None or source_value != sources[0]:
                    return
                try:
                    pixels = base64.b64decode(source.group('payload'), validate=True)
                    with Image.open(BytesIO(pixels)) as image:
                        if image.format != 'PNG':
                            return
                        image.verify()
                except (ValueError, OSError, SyntaxError):
                    return
                line, column = self.getpos()
                start = line_offsets[line - 1] + column
                payload_ranges.append((start + source_start + source.start('payload'),
                                       start + source_start + source.end('payload')))

        parser = ImagePayloadRanges(convert_charrefs=False)
        parser.feed(markup)
        parser.close()
        for start, end in reversed(payload_ranges):
            markup = markup[:start] + '[encoded PNG payload]' + markup[end:]
        return markup

    semantic_html = without_inline_png_payloads(rendered_html)
    assert "qwen" not in semantic_html.lower()
    # The exclusion must not hide real model disclosure or unvalidated payloads.
    visible_model = '<p>qwen</p><img alt="qwen" src="/qwen.png">'
    script_model = '<script>const model="qwen";</script>'
    invalid_image = '<img src="data:image/png;base64,qwen">'
    assert without_inline_png_payloads(visible_model) == visible_model
    assert without_inline_png_payloads(script_model) == script_model
    assert without_inline_png_payloads(invalid_image) == invalid_image
    # A src-looking value inside alt is semantic content, even with valid PNG bytes.
    png_buffer = BytesIO()
    Image.new('RGB', (1, 1), 'white').save(png_buffer, format='PNG')
    valid_payload = base64.b64encode(png_buffer.getvalue()).decode('ascii')
    uri = 'data:image/png;base64,' + valid_payload
    src_looking_alt = f"<img alt='src=\"{uri}\"' src=\"{uri}\">"
    expected_markup = (
        f"<img alt='src=\"{uri}\"' src=\"data:image/png;base64,[encoded PNG payload]\">"
    )
    assert without_inline_png_payloads(src_looking_alt) == expected_markup
    assert "AI Evaluation &amp; Triage" not in rendered_html
    assert "ai-summary-bar" not in rendered_html
    assert "Measured AI work" not in rendered_html
    assert "Appendix: AI tool health" not in rendered_html


def test_diff_scans_command(tmp_path: Path) -> None:
    """Legacy references compare without turning disappearance into a source repair."""
    from a11y_audit.report.diff import diff_scans

    scan_a = {
        "findings": [
            {
                "id": "A11Y-1111111111",
                "rule_id": "color-contrast",
                "severity": "HIGH",
                "title": "Contrast",
            },
            {
                "id": "A11Y-2222222222",
                "rule_id": "image-alt",
                "severity": "MEDIUM",
                "title": "Alt",
            },
        ]
    }
    scan_b = {
        "findings": [
            {
                "id": "A11Y-2222222222",
                "rule_id": "image-alt",
                "severity": "MEDIUM",
                "title": "Alt",
            },
            {
                "id": "A11Y-3333333333",
                "rule_id": "button-name",
                "severity": "CRITICAL",
                "title": "Button",
            },
        ]
    }

    path_a = tmp_path / "scan_a.json"
    path_b = tmp_path / "scan_b.json"
    path_a.write_text(json.dumps(scan_a), encoding="utf-8")
    path_b.write_text(json.dumps(scan_b), encoding="utf-8")

    result = diff_scans(path_a, path_b)

    assert result["counts"]["unchanged"] == 1
    assert result["counts"]["fixed"] == 0
    assert result["counts"]["removed_unverified"] == 1
    assert result["counts"]["new"] == 1

    assert result['comparison']['status'] == 'UNKNOWN'
    assert result["removed_unverified"][0]["id"] == "A11Y-1111111111"
    assert result["unchanged"][0]["id"] == "A11Y-2222222222"
    assert result["new"][0]["id"] == "A11Y-3333333333"


def test_remediation_contrast_gold_link(local_server: int, tmp_path: Path) -> None:
    """Contrast remediations must preserve hue, show original color and ratio, and verify."""
    url = f"http://127.0.0.1:{local_server}/contrast_gold_link.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    original_targets = dict(conn.execute(
        "SELECT public_id,selector FROM findings WHERE rule_id LIKE '%contrast%'"
    ))
    conn.close()

    contrast_findings = [f for f in f_data[0] if "contrast" in str(f.get("rule_id") or "").lower()]
    assert len(contrast_findings) >= 1

    for f in contrast_findings:
        rec = f.get("recommendation") or ""
        # Show the own recorded foreground and background, independent of labels.
        from a11y_audit.remediation.colors import contrast_ratio, parse_color

        detail = f['finding_detail']
        original_color = str(detail['fg_color'])
        background = str(detail['bg_color'])
        required_ratio = float(detail['required_ratio'])
        assert original_color.lower() in rec.lower()
        assert background.lower() in rec.lower()
        assert contrast_ratio(original_color, background) < required_ratio
        proposed = re.search(r'\bcolor\s*:\s*(#[0-9a-f]{6})\b',
                             str(f.get('after_code') or ''), re.I)
        assert proposed is not None
        proposed_color = proposed.group(1)
        assert proposed_color.lower() in rec.lower()
        assert parse_color(proposed_color) != parse_color(original_color)
        actual_ratio = contrast_ratio(proposed_color, background)
        assert actual_ratio >= required_ratio
        claimed = re.search(r'contrast ratio is\s+(\d+(?:\.\d+)?):1', rec, re.I)
        assert claimed is not None
        assert float(claimed.group(1)) == pytest.approx(actual_ratio, abs=0.005)
        threshold = re.search(r'meeting at least\s+(\d+(?:\.\d+)?):1', rec, re.I)
        assert threshold is not None
        assert float(threshold.group(1)) == pytest.approx(required_ratio)
        # Must compute achieved ratio
        assert "achieved contrast ratio:" in rec or "ratio" in rec
        # Reports and previews preserve the detector's original target identity.
        sel = f.get("selector") or ""
        assert sel and sel == original_targets[f['public_id']]
        # A passing sandbox preview cannot verify an unimplemented source repair.
        assert f.get("verification_status") == "NOT_VERIFIED"
        assert f.get("remediation_status") == "SUGGESTED"
        assert f["preview_verification"]["status"] == "PASS"


def test_remediation_carousel_arrows_icon_inference(local_server: int, tmp_path: Path) -> None:
    """Icon-only buttons must infer Previous/Next, add aria-hidden on SVG, and verify."""
    url = f"http://127.0.0.1:{local_server}/carousel_arrows.html"
    cfg = load_config()
    cfg.max_pages_per_site = 1
    cfg.database_path = str(tmp_path / "scan.db")

    scan_res = run_scan(
        [url],
        cfg,
        authorized={"127.0.0.1", "localhost"},
        output_dir=str(tmp_path / "out"),
        no_ai=True,
        clean=True,
    )

    conn = sqlite3.connect(cfg.database_path)
    conn.row_factory = sqlite3.Row
    f_data = _finding_data(conn, scan_res.scan_id)
    conn.close()

    btn_findings = [f for f in f_data[0] if "button" in str(f.get("rule_id") or "").lower()]
    assert len(btn_findings) >= 1

    recs = " ".join(f.get("recommendation") or "" for f in btn_findings)
    assert "Previous" in recs or "Next" in recs
    assert "confirm intent" in recs
    for f in btn_findings:
        assert f.get("verification_status") == "NOT_VERIFIED"
        assert f.get("remediation_status") == "SUGGESTED"
        assert f["preview_verification"]["status"] == "PASS"
        after = f.get("after_code") or ""
        if after:
            assert 'aria-hidden="true"' in after


def test_remediation_keyboard_trap_manual_fix_no_code() -> None:
    """Keyboard trap must output Manual fix required with empty after_code and no closeOverlay."""
    from a11y_audit.remediation.templates import generate_rule_fix

    fix = generate_rule_fix(
        rule_id="keyboard-trap",
        selector="#trap-widget",
        dom_snippet='<div id="trap-widget">Trapped content</div>',
    )
    assert fix.recommended_change.startswith("Manual fix required")
    assert fix.after_code == ""
    assert "closeOverlay" not in fix.recommended_change
    assert "closeOverlay" not in fix.implementation_instructions
