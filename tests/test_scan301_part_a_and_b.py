"""Tests for Scan #301 Part A (N1-N15) fixes and Part B 55-criterion report redesign."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.ai.call_wrapper import ai_phase_budget
from a11y_audit.ai.decorative import classify_image_purpose
from a11y_audit.checks.extended import check_media_and_timing
from a11y_audit.crawler.clustering import cluster_by_skeleton, extract_dom_skeleton
from a11y_audit.crawler.safe_fetch import FetchError, browser_fetch_bytes
from a11y_audit.crawler.scan_warnings import record_scan_warnings
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _render_report_context, _report_context
from a11y_audit.report.catalogue import (
    criterion_verdict,
    load_criteria_catalogue,
    shorten_selector_for_display,
)
from a11y_audit.report.integrity import reconcile_register
from a11y_audit.scope import Journey, ScopeProfile


def test_n1_main_skeleton_and_interactive_types_separate_templates():
    """Shared header/footer/nav no longer collapses distinct <main> interactive pages."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        shell = "<header><nav><a href='/'>Home</a><a href='/contact-us'>Contact</a></nav></header>"
        footer = "<footer><p>Copyright</p></footer>"

        page.set_content(f"{shell}<main><h1>About</h1><p>Text</p></main>{footer}")
        skel_about = extract_dom_skeleton(page)

        page.set_content(
            f"{shell}<main><h1>Contact</h1><form><select><option>A</option></select>"
            f"</form></main>{footer}"
        )
        skel_contact = extract_dom_skeleton(page)

        page.set_content(
            f"{shell}<main><h1>Home</h1><video autoplay muted loop></video></main>{footer}"
        )
        skel_home = extract_dom_skeleton(page)
        browser.close()

    sampled, clusters = cluster_by_skeleton(
        {
            "https://example.test/about": skel_about,
            "https://example.test/contact-us": skel_contact,
            "https://example.test/": skel_home,
        },
        max_per_cluster=3,
    )
    assert len(clusters) == 3
    assert len(sampled) == 3
    assert all(c.path_pattern != "DOM skeleton" for c in clusters.values())


def test_n1_never_dedupe_and_min_per_cluster():
    """Never-dedupe URLs are always sampled and multi-page clusters sample at least 2."""
    skeletons = {
        f"https://example.test/people/p{i}": "main(article(h1(),p()))"
        for i in range(6)
    }
    sampled, clusters = cluster_by_skeleton(
        skeletons,
        max_per_cluster=1,
        min_per_cluster=2,
        never_dedupe_urls={"https://example.test/people/p5"},
    )
    assert "https://example.test/people/p5" in sampled
    assert len(sampled) >= 2
    cluster = next(iter(clusters.values()))
    assert cluster.sampled_for


def test_n2_muted_background_loop_video_is_na_for_122():
    """Muted autoplaying looping background video without controls must not FAIL 1.2.2."""
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_content(
            '<video autoplay muted loop playsinline src="https://example.org/banner.mp4"></video>'
        )
        # Simulate Chromium reporting decoded audio bytes on a silent track in MP4
        page.evaluate(
            "Object.defineProperty(document.querySelector('video'), "
            "'webkitAudioDecodedByteCount', {value: 256})"
        )
        rows = check_media_and_timing(page)
        browser.close()

    by_crit = {r["criterion"]: r["result"] for r in rows}
    assert by_crit["1.2.2"] == "NOT_APPLICABLE"
    assert by_crit["1.2.3"] == "NOT_APPLICABLE"
    assert by_crit["1.2.5"] == "NOT_APPLICABLE"
    assert by_crit["1.2.1"] == "NEEDS_REVIEW"
    assert by_crit["2.2.2"] == "FAIL"


def test_n5_reconcile_register_matches_across_redirected_hosts_and_skipped_pages():
    """Register on neo-group.in matches scan on neo.group by normalized path and marks skipped."""
    issues = [
        {
            "issue_number": 3,
            "url": "https://www.neo-group.in/",
            "wcag_criterion": "2.2.2",
            "status": "Not Fixed",
        },
        {
            "issue_number": 9,
            "url": "https://www.neo-group.in/contact-us",
            "wcag_criterion": "3.3.2",
            "status": "Not Fixed",
        },
        {
            "issue_number": 14,
            "url": "https://www.neo-group.in/asset-management",
            "wcag_criterion": "1.1.1",
            "status": "Not Fixed",
        },
    ]
    checks = [
        {"id": 10, "url": "https://www.neo.group/", "criterion": "2.2.2", "result": "FAIL"},
    ]
    pages = [
        {
            "url": "https://www.neo.group/",
            "status": "completed",
            "audit_completeness": "COMPLETE",
            "execution": {"page_state": "OK"},
        },
        {
            "url": "https://www.neo.group/contact-us",
            "status": "skipped_template_cluster",
            "audit_completeness": "SKIPPED",
            "execution": {"page_state": "SKIPPED"},
        },
        {
            "url": "https://www.neo.group/asset-management",
            "status": "error",
            "audit_completeness": "FAILED",
            "execution": {"page_state": "FAILED", "http_status": 500},
        },
    ]
    rows = reconcile_register(issues, checks, pages)
    assert rows[0]["retest_method"] == "automated"
    assert rows[0]["retest_status"] == "FAIL"
    assert rows[0]["agreement"] == "yes"
    assert rows[1]["retest_method"] == "page_skipped"
    assert rows[1]["agreement"] == "page_skipped"
    assert rows[2]["retest_method"] == "page_failed"
    assert rows[2]["tool_outcome"] == "PAGE_FAILED (HTTP 500)"


def test_n7_browser_fetch_uses_bounded_cookie_stream_and_hides_typeerror(monkeypatch):
    """Cross-origin retry retains HTTP status without an unbounded Playwright body."""
    def unavailable(*args, **kwargs):
        raise FetchError("HTTP 404")

    monkeypatch.setattr("a11y_audit.crawler.safe_fetch.fetch_bytes", unavailable)
    page = SimpleNamespace(request=SimpleNamespace(
        get=lambda *args, **kwargs: pytest.fail("unbounded Playwright request body"),
    ))
    with pytest.raises(FetchError, match="HTTP 404"):
        browser_fetch_bytes(
            page,
            "https://neowealthpartners.com/Investor_Charter.pdf",
            {"neowealthpartners.com"},
            max_bytes=1024,
            validate=lambda *a: None,
        )


def test_n8_single_content_hygiene_warning_with_urls(tmp_path):
    """record_scan_warnings emits one CONTENT_HYGIENE warning listing all matched URLs."""
    with init_db(tmp_path / "audit.db") as conn:
        scan_id = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        ledger = [
            {"url": "https://public.example/people/xss-test-neo", "state": "DISCOVERED"},
            {"url": "https://public.example/people/mass-assign-test-2", "state": "DISCOVERED"},
        ]
        record_scan_warnings(conn, scan_id, [], ledger)
        row = conn.execute("SELECT config_json FROM scans WHERE id=?", (scan_id,)).fetchone()
    import json

    cfg = json.loads(row[0])
    hygiene = [w for w in cfg["tool_warnings"] if w["type"] == "CONTENT_HYGIENE"]
    assert len(hygiene) == 1
    assert "xss-test-neo" in hygiene[0]["message"]
    assert "mass-assign-test-2" in hygiene[0]["message"]


def test_n9_vision_prompt_strips_alt_and_overrides_links():
    """Vision prompt never leaks alt text, and images inside links are forced functional."""
    captured = {}

    class _FakeCaller:
        config = SimpleNamespace(vision_model="qwen-vl", model="qwen2.5:7b")

        def ask(self, *, system, user_text, **kwargs):
            captured["user_text"] = user_text
            return SimpleNamespace(
                data=SimpleNamespace(
                    verdict="decorative",
                    classification="decorative",
                    confidence=0.95,
                    reason="Logo in nav",
                    suggested_alt="LinkedIn",
                    uses_visible_evidence=True,
                ),
                model="qwen-vl",
                prompt_version="v4",
                input_hash="abc",
                confidence=0.95,
                created_at="2026-12-04T00:00:00Z",
                latency_seconds=0.1,
                raw_output="{}",
                cached=False,
            )

    # Valid 20x20 PNG base64 so is_sufficient_image_crop (>=16x16) succeeds
    import base64 as _b64
    import io as _io

    from PIL import Image as _Image

    _buf = _io.BytesIO()
    _Image.new("RGB", (20, 20), color=(20, 40, 80)).save(_buf, format="PNG")
    png_20x20 = _b64.b64encode(_buf.getvalue()).decode("ascii")
    decision = classify_image_purpose(
        _FakeCaller(),
        html='<img src="/li.png" alt="Neo Group Logo">',
        crop_b64=png_20x20,
        context="Follow us",
        evidence_metadata={
            "alt": "Neo Group Logo",
            "isInsideControl": True,
            "ancestorChain": ["a"],
        },
    )
    assert "Neo Group Logo" not in captured["user_text"]
    assert decision.classification == "functional"


def test_n10_ai_budget_scales_with_inspected_pages():
    cfg = SimpleNamespace(ai_wall_budget_fraction=0.3, ai_budget_seconds=600.0)
    assert ai_phase_budget(cfg, 40.0, inspected_pages=20) == 160.0
    assert ai_phase_budget(cfg, 40.0, inspected_pages=5) == 60.0


def test_n11_journey_matching_prevents_bio_overmatch():
    """Biographies match nothing on prose alone; strong signals (form/pdf/mailto) still match."""
    scope = ScopeProfile(
        journeys=[
            Journey("Financial reporting", priority="high", url_patterns=["/financial*"]),
            Journey(
                "Apply or enquire",
                priority="critical",
                url_patterns=["/contact*"],
                documents=["*apply*"],
            ),
        ]
    )
    bio_signals = [
        {"kind": "main_text", "value": "Puneet leads financial reporting and you can apply."}
    ]
    assert (
        scope.match_page_signals(
            "https://neo.group/people/puneet-jain", "Puneet Jain", bio_signals
        )
        == []
    )


def test_n13_shorten_selector_uses_stable_anchor():
    long_sel = "html > body > div > main#main-content > div > div.news-card:nth-of-type(2) > a"
    short = shorten_selector_for_display(long_sel)
    assert short == "div.news-card:nth-of-type(2) > a"


def test_b2_criterion_verdict_all_states():
    """criterionVerdict derives all six verdict states and incomplete coverage modifier."""
    assert criterion_verdict(["PASS", "FAIL"], {"pages_checked": 3})["verdict"] == "NOT_MET"
    assert (
        criterion_verdict(["PASS", "NEEDS_REVIEW"], {"pages_checked": 3})["verdict"]
        == "NEEDS_VERIFICATION"
    )
    assert (
        criterion_verdict(["PASS", "NOT_APPLICABLE"], {"pages_checked": 3})["verdict"]
        == "NO_ISSUES_FOUND"
    )
    assert (
        criterion_verdict(["NOT_APPLICABLE"], {"pages_checked": 3})["verdict"]
        == "NOT_APPLICABLE"
    )
    assert criterion_verdict([], {"pages_checked": 3})["verdict"] == "NOT_TESTED"
    met = criterion_verdict(["FAIL"], {"pages_checked": 3}, {"verdict": "MET_CONFIRMED"})
    assert met["verdict"] == "MET_CONFIRMED"
    inc = criterion_verdict(["PASS"], {"pages_checked": 8, "pages_skipped": 23})
    assert inc["incomplete"] is True
    assert "23 page(s) skipped" in inc["incomplete_summary"]


def test_b4_b6_b10_55_criterion_cards_and_fix_plan(tmp_path: Path):
    """Report retains all 55 criteria, detailed actionable fixes, and single-card findings."""
    assert len(load_criteria_catalogue()) == 55
    with init_db(tmp_path / "audit.db") as conn:
        scan_id = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page_id = repo.create_page(conn, scan_id, "https://public.example/")
        conn.execute(
            "UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (page_id,)
        )
        import json as _json

        cr_id = repo.add_check_result(
            conn,
            page_id=page_id,
            rule_id="pause-stop-hide",
            criterion="2.2.2",
            result="FAIL",
            detail=_json.dumps(
                {
                    "title": "Autoplaying video lacks pause control",
                    "selector": "html > body > main#main-content > div.hero > video",
                }
            ),
        )
        repo.add_finding(
            conn,
            check_result_id=cr_id,
            fingerprint="fp-222",
            wcag_criterion="2.2.2",
            severity="MEDIUM",
            title="Hero video autoplays and loops with no pause control",
            description="Video starts automatically and loops without a pause button.",
            recommendation=(
                "Manual fix required: Update 'video' to satisfy requirements for pause-stop-hide."
            ),
        )
        from a11y_audit.report.builder import _finding_data

        conn.commit()
        findings_data, inconclusive, _, _ = _finding_data(conn, scan_id)
        context = _report_context(conn, scan_id, findings_data, inconclusive)

    assert len(context["criterion_results"]) == 55
    assert context["verdict_grid_counts"]["NOT_MET"] == 1
    assert len(context["fix_plan"]) == 1
    fix = context["fix_plan"][0]
    cr_222 = next(cr for cr in context["criterion_results"] if cr["sc"] == "2.2.2")
    assert "to satisfy requirements for" not in cr_222["findings"][0]["fix"]["specific"]
    assert fix["done_when"]

    html = _render_report_context(context)
    assert html.count('class="criterion-card"') == 1
    assert "55 selected criteria" in html
    assert "What needs to be done" in html
    assert "What the WCAG rule says" in html
    assert "How to verify the repair" in html
    rc_id = context["findings"][0]["root_cause_id"]
    assert html.count(f'aria-labelledby="finding-{rc_id}"') == 1
