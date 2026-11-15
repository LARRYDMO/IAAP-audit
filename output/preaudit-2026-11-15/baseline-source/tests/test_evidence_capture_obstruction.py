"""Local browser regressions for qualifying target crops without altering detector facts."""

import base64
import io
import json

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.evidence.capture import capture_page
from a11y_audit.evidence.packet import (
    build_evidence_packet,
    capture_padded_screenshot_b64,
    enrich_page_findings_evidence,
    finding_to_evidence_packet,
)


@pytest.fixture()
def page():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 640, "height": 480})
        yield page
        browser.close()


def _content(page, *, covered):
    page.set_content(
        "<style>body{margin:0;background:white}h2{position:absolute;left:100px;top:150px;"
        "width:300px;height:80px;margin:0;color:#aaa;background:white}"
        "#warning{position:fixed;inset:0;background:#222;color:white;z-index:9999}</style>"
        '<main><h2 class="dogood">Target contrast text</h2></main>'
        + ('<div id="warning">Fraud warning overlay</div>' if covered else "")
    )


def test_overlay_is_not_promoted_to_target_evidence(page, tmp_path):
    _content(page, covered=True)
    conn = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    capture_page(
        page,
        tmp_path / "evidence",
        scan_id,
        page_id,
        conn,
        flagged_elements=[{"selector": "h2.dogood", "html": '<h2 class="dogood">Target</h2>'}],
        include_page_artifacts=False,
    )
    rows = conn.execute("SELECT * FROM evidence ORDER BY id").fetchall()
    assert [row["evidence_type"] for row in rows if row["evidence_type"] != "capture_attempt"] == [
        "element_snippet",
        "element_capture_unavailable",
    ]
    attempts = [
        json.loads(row["content"]) for row in rows if row["evidence_type"] == "capture_attempt"
    ]
    assert attempts and all(attempt["status"] != "CAPTURED" for attempt in attempts)
    assessment = json.loads(
        next(
            row["content"] for row in rows if row["evidence_type"] == "element_capture_unavailable"
        )
    )
    assert not assessment["usable"]
    assert assessment["blocked_samples"] == 9
    assert "obstructed" in assessment["reason"]
    assert rows[1]["file_path"] is None


def test_enrichment_retains_dom_failure_and_original_evidence_when_crop_obstructed(page, tmp_path):
    _content(page, covered=True)
    conn = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    measured = {
        "contrast_ratio": 2.32,
        "fg_color": "#aaa",
        "bg_color": "#fff",
        "screenshot_crop_b64": "previous-evidence",
    }
    check_id = conn.execute(
        "INSERT INTO check_results (page_id, rule_id, criterion, result, detail) "
        "VALUES (?, 'color-contrast', '1.4.3', 'FAIL', ?)",
        (page_id, json.dumps(measured)),
    ).lastrowid
    finding_id = conn.execute(
        "INSERT INTO findings (public_id, check_result_id, fingerprint, title, rule_id, "
        "wcag_criterion, selector) VALUES ('F1', ?, 'contrast', 'Contrast', "
        "'color-contrast', '1.4.3', 'h2.dogood')",
        (check_id,),
    ).lastrowid
    conn.execute(
        "INSERT INTO evidence (finding_id, page_id, evidence_type, content) "
        "VALUES (?, ?, 'historical_screenshot', 'original-artifact')",
        (finding_id, page_id),
    )
    assert enrich_page_findings_evidence(page, conn, page_id) == 1
    row = conn.execute("SELECT * FROM check_results WHERE id = ?", (check_id,)).fetchone()
    detail = json.loads(row["detail"])
    assert row["result"] == "FAIL"
    assert detail["contrast_ratio"] == measured["contrast_ratio"]
    assert detail["fg_color"] == measured["fg_color"]
    assert detail["bg_color"] == measured["bg_color"]
    assert detail["screenshot_crop_b64"] is None
    assert detail["prior_screenshot_crop_b64"] == "previous-evidence"
    assert detail["evidence_packet"]["screenshot_crop_b64"] is None
    assert detail["screenshot_capture"]["status"] == "unavailable"
    assert "obstructed" in detail["capture_failure_reason"]
    original = conn.execute(
        "SELECT content FROM evidence WHERE evidence_type = 'historical_screenshot'"
    ).fetchone()
    assert original["content"] == "original-artifact"
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE evidence_type = 'screenshot_crop'"
        ).fetchone()[0]
        == 0
    )
    packet = finding_to_evidence_packet(
        {
            "public_id": "F1",
            "rule_id": "color-contrast",
            "detail": detail,
        }
    )
    assert packet.screenshot_crop_b64 is None


def test_unobstructed_packet_has_qualified_target_crop(page):
    _content(page, covered=False)
    packet = build_evidence_packet(page, "F1", "1.4.3", "color-contrast", "h2.dogood")
    assert packet.screenshot_crop_b64
    assert packet.screenshot_capture["status"] == "captured"
    assert packet.screenshot_capture["usable"]
    assert packet.screenshot_capture["blocked_samples"] == 0
    assert "Target contrast text" in packet.target_html


def test_scrolled_target_crop_matches_target_pixels(page):
    page.set_content(
        "<style>body{margin:0;height:3000px;background:red}"
        "#target{position:absolute;left:100px;top:2000px;width:100px;height:80px;"
        'background:blue}</style><div id="target"></div>'
    )
    metadata = {}
    crop = capture_padded_screenshot_b64(page, "#target", padding=0, capture_metadata=metadata)
    assert crop and metadata["status"] == "captured"
    with Image.open(io.BytesIO(base64.b64decode(crop))) as image:
        assert image.getpixel((image.width // 2, image.height // 2))[:3] == (0, 0, 255)


def test_hidden_target_does_not_use_visible_parent_pixels(page):
    page.set_content(
        '<div style="background:red;width:300px;height:100px">'
        '<span id="hidden" hidden>Hidden target</span></div>'
    )
    metadata = {}
    assert capture_padded_screenshot_b64(page, "#hidden", capture_metadata=metadata) is None
    assert metadata["status"] == "unavailable"


def test_wide_target_is_not_silently_cut_at_eight_hundred_pixels(page):
    page.set_viewport_size({"width": 1200, "height": 480})
    page.set_content(
        '<div id="target" style="position:absolute;left:100px;top:100px;'
        'width:1000px;height:80px;background:linear-gradient(to right,red 90%,blue 90%)"></div>'
    )
    crop = capture_padded_screenshot_b64(page, "#target", padding=0)
    assert crop
    with Image.open(io.BytesIO(base64.b64decode(crop))) as image:
        assert image.width == 1000
        assert image.getpixel((950, 40))[:3] == (0, 0, 255)
