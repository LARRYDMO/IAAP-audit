"""Local regressions preventing arbitrary-first evidence for ambiguous selectors."""

import json
from unittest.mock import Mock

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks._common import persist_result
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.evidence.capture import capture_page
from a11y_audit.evidence.packet import (
    COMPUTED_EVAL_SCRIPT,
    build_evidence_packet,
    capture_padded_screenshot_b64,
    enrich_page_findings_evidence,
    validate_evidence_preflight,
)


@pytest.fixture(scope="module")
def local_browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(local_browser):
    context = local_browser.new_context(
        viewport={"width": 640, "height": 480}, service_workers="block",
    )
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    page.set_content(
        '<button id="prior">Previously focused</button><main>'
        '<button class="target" id="first">Unrelated first target</button>'
        '<button class="target" id="second">Second intended target</button></main>'
    )
    yield page
    context.close()


def test_computed_collector_rejects_multiple_matches_without_first_node_context(page):
    data = page.evaluate(COMPUTED_EVAL_SCRIPT, ".target")
    assert set(data) == {"target_resolution"}
    assessment = data["target_resolution"]
    assert assessment["selector_match_count"] == 2
    assert assessment["reason_code"] == "ambiguous_selector"
    assert "exactly one" in assessment["reason"]
    assert not assessment["usable"]


@pytest.mark.parametrize(("selector", "count", "reason_code"), [
    (".target", 2, "ambiguous_selector"),
    ("#missing", 0, "selector_not_found"),
])
def test_unresolved_packet_keeps_detector_html_without_fabricated_live_context(
    page, selector, count, reason_code,
):
    original = '<button class="target" data-occurrence="second">Original detector evidence</button>'
    packet = build_evidence_packet(
        page, "F1", "1.4.3", "color-contrast", selector, fallback_html=original,
    )
    assert packet.target_html == original
    assert packet.ancestor_chain == []
    assert packet.surrounding_text == ""
    assert packet.computed.accessible_name == ""
    assert packet.computed.color == ""
    assert packet.screenshot_crop_b64 is None
    assert packet.screenshot_capture["selector_match_count"] == count
    assert packet.screenshot_capture["reason_code"] == reason_code
    assert packet.screenshot_capture["status"] == "unavailable"
    complete, missing = validate_evidence_preflight(packet)
    assert not complete
    assert "unique_target_selector" in missing


def test_ambiguous_crop_does_not_focus_or_capture_first_match(page, monkeypatch):
    page.locator("#prior").focus()
    screenshot = Mock(side_effect=AssertionError("An ambiguous target must not be captured"))
    monkeypatch.setattr(page, "screenshot", screenshot)
    metadata = {}
    assert capture_padded_screenshot_b64(page, ".target", capture_metadata=metadata) is None
    assert metadata["reason_code"] == "ambiguous_selector"
    assert metadata["selector_match_count"] == 2
    assert page.evaluate("document.activeElement.id") == "prior"
    assert page.locator(".target[data-a11y-orig-pad]").count() == 0
    screenshot.assert_not_called()


def test_ambiguous_enrichment_preserves_failure_occurrence_and_original_evidence(page, tmp_path):
    conn = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    original = '<button class="target" id="second">Second intended target</button>'
    measured = {"title": "Measured contrast failure", "contrast_ratio": 2.32,
                "fg_color": "#aaa", "bg_color": "#fff", "html": original}
    persisted = persist_result(
        conn, page_id, rule_id="color-contrast", result="FAIL", criterion="1.4.3",
        selector=".target", dom_snippet=original, detail=measured,
    )
    occurrence_before = dict(conn.execute("SELECT * FROM finding_occurrences").fetchone())
    original_evidence = conn.execute(
        "SELECT content FROM evidence WHERE id = ?", (persisted["evidence_ids"][0],),
    ).fetchone()[0]
    capture_page(
        page, tmp_path / "evidence", scan_id, page_id, conn, include_page_artifacts=False,
        flagged_elements=[{"selector": ".target", "html": original,
                           "finding_id": persisted["finding_id"]}],
    )
    assert enrich_page_findings_evidence(page, conn, page_id) == 1
    row = conn.execute(
        "SELECT * FROM check_results WHERE id = ?", (persisted["check_result_id"],),
    ).fetchone()
    detail = json.loads(row["detail"])
    assert row["result"] == "FAIL"
    assert detail["contrast_ratio"] == 2.32
    assert detail["html"] == original
    assert detail["evidence_packet"]["target_html"] == original
    assert detail["evidence_packet"]["computed"]["accessible_name"] == ""
    assert detail["screenshot_capture"]["reason_code"] == "ambiguous_selector"
    assert dict(conn.execute("SELECT * FROM finding_occurrences").fetchone()) == occurrence_before
    finding = conn.execute("SELECT * FROM findings").fetchone()
    assert finding["dom_snippet"] == original
    assert finding["status"] == "OPEN"
    assert conn.execute(
        "SELECT content FROM evidence WHERE id = ?", (persisted["evidence_ids"][0],),
    ).fetchone()[0] == original_evidence
    unavailable = conn.execute(
        "SELECT content FROM evidence WHERE evidence_type = 'element_capture_unavailable'",
    ).fetchone()
    assert json.loads(unavailable[0])["selector_match_count"] == 2
    assert conn.execute(
        "SELECT COUNT(*) FROM evidence WHERE evidence_type IN "
        "('element_screenshot','viewport_highlight_screenshot','screenshot_crop')",
    ).fetchone()[0] == 0
    assert not list((tmp_path / "evidence").rglob("*.png"))
    conn.close()


def test_exact_unique_selector_still_collects_intended_second_target(page):
    packet = build_evidence_packet(page, "F1", "1.4.3", "color-contrast", "#second")
    assert packet.computed.accessible_name == "Second intended target"
    assert 'id="second"' in packet.target_html
    assert packet.screenshot_crop_b64
    assert packet.screenshot_capture["status"] == "captured"


def test_selector_becoming_ambiguous_during_capture_discards_context_and_pixels(page, monkeypatch):
    page.locator("#first").evaluate("el => el.remove()")
    screenshot = page.screenshot

    def duplicate_during_capture(**kwargs):
        page.locator("#second").evaluate("el => el.after(el.cloneNode(true))")
        return screenshot(**kwargs)

    monkeypatch.setattr(page, "screenshot", duplicate_during_capture)
    packet = build_evidence_packet(
        page, "F1", "1.4.3", "color-contrast", ".target", fallback_html="Original occurrence",
    )
    assert packet.screenshot_crop_b64 is None
    assert packet.screenshot_capture["reason_code"] == "ambiguous_selector"
    assert packet.screenshot_capture["selector_match_count"] == 2
    assert packet.computed.accessible_name == ""
    assert packet.ancestor_chain == []
    assert packet.target_html == "Original occurrence"
