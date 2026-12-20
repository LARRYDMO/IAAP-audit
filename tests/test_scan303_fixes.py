"""Tests for Scan #303 P0, P1, and P2 fixes."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from playwright.sync_api import sync_playwright

from a11y_audit.ai.decorative import classify_image_purpose
from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket
from a11y_audit.ai.triage import triage_finding
from a11y_audit.checks.extended import check_media_and_timing
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.fingerprint import (
    extract_element_root_cause_key,
    merge_same_element_duplicates,
)
from a11y_audit.report.builder import _finding_data, _render_report_context, _report_context
from a11y_audit.report.catalogue import resolve_finding_fix, shorten_selector_for_display
from a11y_audit.report.privacy import public_report_data


def test_p0_1_scan_check_results_reconcile_across_matrix_and_grid(tmp_path: Path):
    """3.2.3/3.2.4/3.2.6 scan_check_results appear in both coverage_matrix and verdict grid."""
    with init_db(tmp_path / "audit.db") as conn:
        scan_id = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        for u in ("https://public.example/", "https://public.example/about"):
            pid = repo.create_page(conn, scan_id, u)
            conn.execute(
                "UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (pid,)
            )
        for crit, rid in (
            ("3.2.3", "consistent-navigation"),
            ("3.2.4", "consistent-identification"),
            ("3.2.6", "consistent-help"),
        ):
            conn.execute(
                "INSERT INTO scan_check_results (scan_id, rule_id, criterion, result, detail) "
                "VALUES (?, ?, ?, 'PASS', '{}')",
                (scan_id, rid, crit),
            )
        conn.commit()
        findings_data, inconclusive, _, _ = _finding_data(conn, scan_id)
        ctx = _report_context(conn, scan_id, findings_data, inconclusive)

    for sc in ("3.2.3", "3.2.4", "3.2.6"):
        cr = next(item for item in ctx["criterion_results"] if item["sc"] == sc)
        assert cr["verdict"] == "NO_ISSUES_FOUND"
    assert (
        ctx["verdict_grid_counts"]["NO_ISSUES_FOUND"]
        == ctx["automation_summary"]["outcome_pass"]
    )


def test_p0_2_multi_criteria_mapping_and_no_select_link_merge():
    """Comma-separated criteria never fall into Unmapped, and <select> never merges with <a>."""
    link_f = {
        "id": "f1",
        "rule_id": "form-field-no-name",
        "wcag_criterion": "2.4.4, 3.3.2",
        "selector": '[data-a11y-name-index="15"]',
        "dom_snippet": '<a href="/people/alice"></a>',
        "url": "https://public.example/our-people",
    }
    select_f = {
        "id": "f2",
        "rule_id": "form-field-no-name",
        "wcag_criterion": "2.4.4, 3.3.2",
        "selector": '[data-a11y-name-index="1"]',
        "dom_snippet": '<select name="serviceSelection"></select>',
        "url": "https://public.example/contact-us",
    }
    assert extract_element_root_cause_key(link_f) != extract_element_root_cause_key(select_f)

    axe_select = {
        "id": "f3",
        "rule_id": "select-name",
        "source": "axe-core",
        "wcag_criterion": "4.1.2",
        "selector": 'select[name="serviceSelection"]',
        "dom_snippet": '<select name="serviceSelection"></select>',
        "url": "https://public.example/contact-us",
        "page_id": 2,
    }
    custom_select = {**select_f, "source": "custom", "page_id": 2}
    # Equal names and matching snippets alone cannot establish node identity.
    assert len(merge_same_element_duplicates([axe_select, custom_select])) == 2
    for finding in (axe_select, custom_select):
        finding["dom_snippet"] = '<select name="serviceSelection" id="services"></select>'
    merged = merge_same_element_duplicates([axe_select, custom_select])
    assert len(merged) == 1
    assert merged[0]["rule_id"] == "select-name"


def test_p0_3_redactor_does_not_corrupt_static_wcag_copy():
    """Static WCAG text like 'basic geometry jumps' is never redacted as authorization."""
    static_text = (
        "Heuristics check positive tabindex and basic geometry jumps, "
        "but dynamic widget transitions require manual tabbing."
    )
    out = public_report_data({"automation_limits": static_text, "note": static_text})
    assert "[authorization redacted]" not in out["automation_limits"]
    assert "[authorization redacted]" not in out["note"]
    assert "basic geometry jumps" in out["note"]


def test_p1_4_image_cache_key_is_content_addressed_across_pages():
    """Reuse identical submitted evidence across pages; isolate changed semantics."""
    keys = []
    prompts = []
    pixels = []

    class _FakeCaller:
        config = SimpleNamespace(vision_model="qwen-vl", model="qwen2.5:7b")

        def ask(self, *, cache_key_override, user_text, image_b64, **kwargs):
            keys.append(cache_key_override)
            prompts.append(user_text)
            pixels.append(image_b64)
            return SimpleNamespace(
                data=SimpleNamespace(
                    verdict="functional",
                    classification="functional",
                    confidence=0.9,
                    reason="LinkedIn icon",
                    suggested_alt="LinkedIn",
                    uses_visible_evidence=True,
                ),
                model="qwen-vl",
                prompt_version="v4",
                input_hash="h",
                confidence=0.9,
                created_at="2026-12-04T00:00:00Z",
                latency_seconds=0.1,
                raw_output="{}",
                cached=False,
            )

    buf = io.BytesIO()
    Image.new("RGB", (20, 20), color=(10, 20, 30)).save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    # Page references alone are not provider input. Reuse is valid only
    # while the actual heading and layout context submitted with the pixels match.
    for page_url, page_heading, context in (
        ("https://public.example/about", "About Us", "Corporate contact links"),
        ("https://public.example/contact", "About Us", "Corporate contact links"),
        ("https://public.example/contact", "Contact Us", "Corporate contact links"),
        ("https://public.example/contact", "About Us", "Recruitment contact links"),
    ):
        classify_image_purpose(
            _FakeCaller(),
            html='<img src="/linkedin.svg" alt="LinkedIn">',
            crop_b64=b64,
            context=context,
            evidence_metadata={
                "page_url": page_url,
                "alt": "LinkedIn",
                "heading_text": page_heading,
                "isInsideControl": True,
                "ancestorChain": ["a"],
            },
        )
    assert len(keys) == len(prompts) == len(pixels) == 4
    assert all(value == b64 for value in pixels)
    assert keys[0] == keys[1] and prompts[0] == prompts[1]
    assert keys[0] != keys[2] and prompts[0] != prompts[2]
    assert keys[0] != keys[3] and prompts[0] != prompts[3]
    assert "About Us" in prompts[0] and "Contact Us" in prompts[2]
    assert "Corporate contact links" in prompts[0]
    assert "Recruitment contact links" in prompts[3]


def test_p1_5_141_link_color_uses_link_prompt_not_image_prompt():
    """SC 1.4.1 triage uses LINK_COLOR_TRIAGE_PROMPT and never asks for images or alt text."""
    prompts = []

    class _FakeCaller:
        model = "qwen2.5:7b"
        config = None

        def ask(self, *, system, user_text, **kwargs):
            prompts.append((system, user_text))
            return SimpleNamespace(
                data=SimpleNamespace(
                    verdict="CONFIRMED",
                    confidence=0.9,
                    reason="Inline link lacks underline",
                    evidence_used=["target_html", "computed"],
                    to_legacy=lambda allowed: SimpleNamespace(
                        verdict="confirmed",
                        confidence=0.9,
                        source="ai-triage",
                        reason="Inline link lacks underline",
                        suggested_severity="medium",
                        ai_status="COMPLETED",
                        model_name="qwen2.5:7b",
                    ),
                ),
                model="qwen2.5:7b",
                cached=False,
            )

    pkt = EvidencePacket(
        finding_id="f-141",
        rule="color-alone",
        wcag="1.4.1",
        page_url="https://neo.group/",
        target_html='<a href="mailto:info@neo.group">info@neo.group</a>',
        ancestor_chain=["main", "p"],
        surrounding_text="Email us at info@neo.group for details.",
        computed=ComputedProperties(
            in_text_block=True,
            contrast_ratio=1.8,
            color="#2563eb",
            parent_text_color="#111827",
            role="link",
        ),
    )
    triage_finding(_FakeCaller(), pkt)
    assert prompts
    sys_p, usr_p = prompts[0]
    assert "SC 1.4.1" in usr_p
    assert "alt text" not in usr_p.lower() or "do not look for images or alt text" in usr_p.lower()


def test_p2_6_dynamic_remediation_and_no_placeholders():
    """Remediation uses actual video src, strips data-a11y-*, and avoids fake CSS/URLs."""
    fix_v = resolve_finding_fix(
        {
            "rule_id": "pause-stop-hide",
            "wcag_criterion": "2.2.2",
            "selector": 'video[data-a11y-media-index="2"]',
            "dom_snippet": '<video autoplay muted loop><source src="/assets/wealth.mp4"></video>',
        }
    )
    assert "/assets/wealth.mp4" in fix_v["after"]
    assert "/assets/banner.mp4" not in fix_v["after"]
    assert "data-a11y-" not in shorten_selector_for_display('a[data-a11y-name-index="9"]')

    fix_c = resolve_finding_fix(
        {
            "rule_id": "color-contrast",
            "wcag_criterion": "1.4.3",
            "selector": ".dogood",
            "detail": {"is_large_text": True, "required_ratio": "3.00", "fg_color": "#999999"},
        }
    )
    assert "higher-contrast colour" not in fix_c["after"]
    assert "3.00:1" in fix_c["done_when"]


def test_p2_7_global_pause_background_videos_button_avoids_fail():
    """A page with a visible 'Pause background videos' button moves 2.2.2 to NEEDS_REVIEW."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(
            '<main><video autoplay muted loop></video></main>'
            '<footer><button type="button">Pause background videos</button></footer>'
        )
        rows = check_media_and_timing(page)
        browser.close()
    res_222 = [r["result"] for r in rows if r["criterion"] == "2.2.2"]
    assert res_222 == ["NEEDS_REVIEW"]


def test_p2_8_suspected_test_content_excluded_from_verdicts_and_fix_plan(tmp_path: Path):
    """SUSPECTED_TEST_CONTENT findings are quarantined and excluded from Fix Plan & verdicts."""
    with init_db(tmp_path / "audit.db") as conn:
        scan_id = repo.create_scan(
            conn,
            ["https://public.example/people/xss-test-neo"],
            {"suspected_test_content_urls": ["https://public.example/people/xss-test-neo"]},
            str(tmp_path),
        )
        pid = repo.create_page(conn, scan_id, "https://public.example/people/xss-test-neo")
        conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (pid,))
        cr_id = repo.add_check_result(
            conn,
            page_id=pid,
            rule_id="link-name",
            criterion="2.4.4",
            result="FAIL",
            detail=json.dumps({"selector": "a.profile", "title": "Link has no name"}),
        )
        repo.add_finding(
            conn,
            check_result_id=cr_id,
            fingerprint="fp-xss",
            wcag_criterion="2.4.4",
            severity="HIGH",
            title="Link has no accessible name",
        )
        conn.commit()
        findings_data, inconclusive, _, _ = _finding_data(conn, scan_id)
        ctx = _report_context(conn, scan_id, findings_data, inconclusive)

    assert len(ctx["fix_plan"]) == 0
    assert len(ctx["excluded_test_findings"]) == 1
    html = _render_report_context(ctx)
    assert "Excluded / Suspected Test Content" in html
