"""Regression tests for Scan #305 runtime and terminal error fixes."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from a11y_audit.ai.call_wrapper import AICallBudgetExceeded, AICallWrapper
from a11y_audit.ai.decorative import classify_image_purpose, classify_review_queue_images
from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket, TriageAssessment
from a11y_audit.ai.triage import triage_finding
from a11y_audit.checks.pdf_checker import (
    download_and_audit_pdf,
    summarize_third_party_pdf_skips,
)
from a11y_audit.config import AppConfig, load_config
from a11y_audit.db.models import init_db
from a11y_audit.evidence.image import _capture_element_pixels


def _make_sample_b64_png() -> str:
    """Return a valid 20x20 PNG encoded as base64."""
    import base64
    import io

    from PIL import Image

    buf = io.BytesIO()
    img = Image.new("RGB", (20, 20), color=(40, 120, 200))
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_tiny_divider_image_skips_capture_before_screenshot_or_http() -> None:
    """513x1 and 305x1 divider images must skip screenshot and HTTP capture."""
    mock_page = MagicMock()
    mock_locator = MagicMock()
    mock_locator.count.return_value = 1
    mock_locator.first = mock_locator
    mock_locator.evaluate.return_value = {
        "tag": "img",
        "src": "https://www.neo.group/divider.png",
        "bg": "none",
        "alt": "",
        "cls": "divider",
        "hidden": False,
        "ariaHidden": False,
        "width": 513.0,
        "height": 1.0,
        "naturalWidth": 513,
        "naturalHeight": 1,
        "isSvg": False,
        "isBg": False,
    }
    mock_page.locator.return_value = mock_locator

    res = _capture_element_pixels(
        mock_page,
        "img.divider",
        src="https://www.neo.group/divider.png",
        tag_name="img",
    )
    assert res.pixels_captured is False
    assert res.capture_method == "tiny_or_hidden_element"
    assert res.methods_tried == []
    mock_locator.screenshot.assert_not_called()
    mock_page.request.get.assert_not_called()


def test_classify_review_queue_counts_tiny_divider_as_auto_decorative(tmp_path: Path) -> None:
    """Tiny <=2px images in the review queue count as auto-decorative without AI calls."""
    db_path = tmp_path / "audit.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://www.neo.group"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_id, "https://www.neo.group"),
    )
    page_id = cur.lastrowid

    cur.execute(
        """
        INSERT INTO check_results (page_id, rule_id, result, criterion, detail)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            page_id,
            "alt-text-quality",
            "NEEDS_REVIEW",
            "1.1.1",
            json.dumps(
                {
                    "html": '<img class="divider" src="divider.png" alt="divider">',
                    "width": 513,
                    "height": 1,
                    "isAutoDecorative": True,
                    "capture_method": "tiny_or_hidden_element",
                    "pixels_captured": False,
                }
            ),
        ),
    )
    cur.execute(
        """
        INSERT INTO check_results (page_id, rule_id, result, criterion, detail)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            page_id,
            "images-of-text",
            "NEEDS_REVIEW",
            "1.4.5",
            json.dumps(
                {
                    "html": '<img class="spacer" src="spacer.png">',
                    "width": 305,
                    "height": 1,
                    "isAutoDecorative": True,
                    "capture_method": "tiny_or_hidden_element",
                    "pixels_captured": False,
                }
            ),
        ),
    )
    conn.commit()

    stats = classify_review_queue_images(conn, scan_id, caller=None)
    assert stats["auto_decorative"] == 1
    row_iot = conn.execute(
        "SELECT result FROM check_results WHERE rule_id = 'images-of-text'"
    ).fetchone()
    assert row_iot[0] == "NOT_APPLICABLE"


def test_budget_exceeded_breaks_loop_without_retry(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """AICallBudgetExceeded must propagate out of classify_image_purpose and break loop."""
    db_path = tmp_path / "audit.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://www.neo.group"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_id, "https://www.neo.group"),
    )
    page_id = cur.lastrowid

    crop_b64 = _make_sample_b64_png()
    for idx in range(3):
        cur.execute(
            """
            INSERT INTO check_results (page_id, rule_id, result, criterion, detail)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                page_id,
                "alt-text-quality",
                "NEEDS_REVIEW",
                "1.1.1",
                json.dumps(
                    {
                        "html": f'<img class="item-{idx}" src="pic{idx}.png" alt="photo {idx}">',
                        "alt": f"photo {idx}",
                        "width": 100,
                        "height": 100,
                        "screenshot_crop_b64": crop_b64,
                        "surrounding_text": f"Section {idx}",
                    }
                ),
            ),
        )
    conn.commit()

    cfg = AppConfig(ai_analysis_enabled=True, vision_model="qwen2.5vl:7b")
    caller = AICallWrapper(cfg, conn=conn, scan_id=scan_id, deadline=0.0)

    with pytest.raises(AICallBudgetExceeded):
        classify_image_purpose(
            caller=caller,
            html='<img src="pic.png" alt="photo">',
            crop_b64=crop_b64,
            rule_id="alt-text-quality",
            context="Hero section",
        )

    with caplog.at_level(logging.INFO):
        stats = classify_review_queue_images(conn, scan_id, caller=caller)

    assert stats["needs_human"] == 3
    assert "Image classification failed after retry" not in caplog.text
    assert "Image triage budget reached" in caplog.text


def test_cross_scan_ai_cache_persists_across_config_budget_changes(tmp_path: Path) -> None:
    """Changing max_pages or AI budget limits must not invalidate ai_decision_cache."""
    db_path = tmp_path / "audit.db"
    conn = init_db(db_path)
    crop_b64 = _make_sample_b64_png()

    cfg1 = AppConfig(
        ai_analysis_enabled=True,
        vision_model="qwen2.5vl:7b",
        max_pages_per_site=10,
        ai_max_inference_calls=50,
        ai_budget_seconds=120.0,
    )
    caller1 = AICallWrapper(cfg1, conn=conn, scan_id=1)
    call_count = 0

    def fake_caller(sys_p: str, usr_p: str, img_b64: str | None, schema: object) -> str:
        nonlocal call_count
        call_count += 1
        return json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Team portrait",
                "reason": "Shows two executives in an office.",
                "uses_visible_evidence": True,
            }
        )

    caller1.set_custom_caller(fake_caller)
    dec1 = classify_image_purpose(
        caller=caller1,
        html='<img src="team.jpg" alt="team">',
        crop_b64=crop_b64,
        rule_id="alt-text-quality",
        context="About Us",
    )
    assert dec1.classification == "informative"
    assert call_count == 1

    # Second scan with different crawler/budget settings should hit SQLite cache
    cfg2 = AppConfig(
        ai_analysis_enabled=True,
        vision_model="qwen2.5vl:7b",
        max_pages_per_site=25,
        ai_max_inference_calls=250,
        ai_budget_seconds=600.0,
    )
    caller2 = AICallWrapper(cfg2, conn=conn, scan_id=2)
    caller2.set_custom_caller(fake_caller)
    dec2 = classify_image_purpose(
        caller=caller2,
        html='<img src="team.jpg" alt="team">',
        crop_b64=crop_b64,
        rule_id="alt-text-quality",
        context="About Us",
    )
    assert dec2.classification == "informative"
    assert call_count == 1
    assert caller2.cache_hits == 1


def test_env_vars_configure_ai_max_calls_and_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    """AI_MAX_CALLS and AI_DEADLINE_SECONDS env vars override defaults."""
    monkeypatch.setenv("AI_MAX_CALLS", "75")
    monkeypatch.setenv("AI_DEADLINE_SECONDS", "180.5")
    cfg = load_config("nonexistent_config_for_test.yaml")
    assert cfg.ai_max_inference_calls == 75
    assert cfg.ai_budget_seconds == 180.5


def test_triage_assessment_normalizes_nested_computed_evidence_refs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Nested refs like computed.color must not force false escalation to needs_human."""
    assessment = TriageAssessment(
        verdict="CONFIRMED",
        confidence=0.92,
        reasoning="Link inside paragraph differs only by color without underline or border.",
        evidence_used=["target_html", "computed.color", "computed.text_decoration"],
        manual_review_required=False,
        wcag_relevance="SC 1.4.1 Use of Color",
    )
    legacy = assessment.to_legacy({"target_html", "ancestor_chain", "surrounding_text", "computed"})
    assert legacy.verdict == "confirmed"
    assert legacy.confidence == 0.92

    cfg = AppConfig(ai_analysis_enabled=True)
    caller = AICallWrapper(cfg)
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "FALSE_POSITIVE",
                "confidence": 0.91,
                "reasoning": "Link has a visible bottom border distinguishing it from prose.",
                "evidence_used": ["target_html", "computed.border_bottom", "surrounding_text"],
                "false_positive_reason": "Visible border-bottom cue present.",
                "manual_review_required": False,
                "wcag_relevance": "SC 1.4.1 Use of Color",
            }
        )
    )
    pkt = EvidencePacket(
        finding_id="f-141",
        rule="color-alone",
        wcag="1.4.1",
        page_url="https://www.neo.group/insights",
        selector="p > a.read-more",
        target_html='<a class="read-more" href="/post">Read more</a>',
        surrounding_text="Read our latest market outlook Read more for details.",
        ancestor_chain=["body", "main", "p"],
        computed=ComputedProperties(
            color="rgb(0, 102, 204)",
            background_color="rgb(255, 255, 255)",
            parent_text_color="rgb(34, 34, 34)",
            role="link",
            text_decoration="none",
            border_bottom="1px solid rgb(0, 102, 204)",
            in_text_block=True,
        ),
    )
    with caplog.at_level(logging.DEBUG):
        res = triage_finding(caller, pkt)
    assert res.verdict == "likely_false_positive"
    assert "Heuristic triage f-141 (color-alone): verdict=likely_false_positive" in caplog.text


def test_third_party_pdf_viewer_skips_aggregate_by_domain(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Third-party viewer skips log at DEBUG per URL and aggregate into one summary per domain."""
    with caplog.at_level(logging.WARNING):
        res = download_and_audit_pdf(
            "https://docsend.com/view/abc123",
            authorized={"www.neo.group"},
            host_page_url="https://www.neo.group/resources",
        )
    assert res["summary"]["retrieval_status"] == "NOT_RETRIEVABLE"
    assert "PDF download not tested" not in caplog.text

    db_path = tmp_path / "audit.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://www.neo.group"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_id, "https://www.neo.group"),
    )
    page_id = cur.lastrowid

    for idx in range(3):
        url = f"https://docsend.com/view/doc{idx}"
        cur.execute(
            """
            INSERT INTO document_audits (scan_id, page_id, url, file_name, raw_details)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                scan_id,
                page_id,
                url,
                f"doc{idx}",
                json.dumps(
                    {
                        "summary": {
                            "url": url,
                            "retrieval_status": "NOT_RETRIEVABLE",
                            "error": "could not fetch: NOT_RETRIEVABLE (third-party viewer); "
                            "raw PDF link required",
                        }
                    }
                ),
            ),
        )
    conn.commit()

    lines = summarize_third_party_pdf_skips(conn, scan_id)
    assert lines == [
        "documents: skipped 3 third-party viewer links (docsend.com) — raw PDF link required"
    ]
