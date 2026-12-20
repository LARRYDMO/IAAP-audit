"""Tests for image pipeline, pHash, SQLite cache deduplication, and calibration."""

from __future__ import annotations

import base64
import io
import json
import math
from unittest.mock import MagicMock

from PIL import Image

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.decorative import (
    classify_image_purpose,
    classify_review_queue_images,
)
from a11y_audit.ai.manual_review import log_human_decision
from a11y_audit.ai.triage import triage_finding
from a11y_audit.config import AppConfig
from a11y_audit.db.models import init_db
from a11y_audit.evidence.image import compute_phash, is_sufficient_image_crop, resize_image_crop
from a11y_audit.evidence.packet import (
    ComputedProperties,
    EvidencePacket,
    compute_image_cache_key,
    compute_image_context_hash,
)
from a11y_audit.report.builder import render_report_html


def _create_sample_png(
    width: int = 100,
    height: int = 100,
    color: tuple[int, int, int] = (120, 60, 200),
) -> str:
    """Generate a test image as a base64 PNG string."""
    img = Image.new("RGB", (width, height), color=color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_image_cache_key_preserves_semantically_distinct_context() -> None:
    """Identical pixels with different surrounding text require separate assessment."""
    context_a = compute_image_context_hash(
        alt_text="Neo Group logo",
        aria_label="",
        link_parent="Home|content",
        surrounding_text="page one surrounding text",
    )
    context_b = compute_image_context_hash(
        alt_text="Neo Group logo",
        aria_label="",
        link_parent="Home|content",
        surrounding_text="page two surrounding text",
    )
    assert context_a != context_b
    key_a = compute_image_cache_key(
        model="qwen2.5vl:7b",
        prompt_version="image-purpose-v1",
        phash="abc123",
        context_hash=context_a,
        task_type="image-purpose",
    )
    key_b = compute_image_cache_key(
        model="different-model",
        prompt_version="image-purpose-v1",
        phash="abc123",
        context_hash=context_b,
        task_type="image-purpose",
    )
    assert key_a != key_b


def test_image_resizing_and_phash():
    """Images exceeding 1024 longest side are scaled down and yield stable pHash."""
    large_b64 = _create_sample_png(width=1600, height=1200, color=(100, 150, 200))
    resized_b64, w, h = resize_image_crop(large_b64, max_longest_side=1024)

    assert max(w, h) <= 1024
    assert w == 1024
    assert h == 768
    assert is_sufficient_image_crop(resized_b64)

    phash1 = compute_phash(large_b64)
    phash2 = compute_phash(resized_b64)
    assert len(phash1) == 16
    # pHash should be identical or near-identical across scale
    assert phash1 == phash2


def test_optimized_image_hash_matches_original_dct() -> None:
    """Compare both near-zero coefficients and a nonuniform crop to the original formula."""
    for pixels in ([125] * 1024, [(i * 37 + i // 9) % 256 for i in range(1024)]):
        image = Image.frombytes("L", (32, 32), bytes(pixels))
        coefficients = []
        for u in range(8):
            for v in range(8):
                total = 0.0
                for x in range(32):
                    for y in range(32):
                        cx = math.cos((2 * x + 1) * u * math.pi / 64.0)
                        cy = math.cos((2 * y + 1) * v * math.pi / 64.0)
                        total += pixels[y * 32 + x] * cx * cy
                coefficients.append(total)
        median = sorted(coefficients[1:])[31]
        reference = sum(1 << (63 - i) for i, value in enumerate(coefficients) if value > median)
        assert compute_phash(image) == f"{reference:016x}"


def test_unobtainable_pixels_marks_review_without_calling_model(tmp_path):
    """If image pixels cannot be obtained, do NOT call model; mark 'no pixels captured'."""
    db_conn = init_db(tmp_path / "test.db")
    caller = AICallWrapper(conn=db_conn)
    mock_ask = MagicMock()
    caller.ask = mock_ask

    # 1. Test classify_image_purpose with missing/invalid crop
    decision = classify_image_purpose(
        caller=caller,
        html="<img src='broken.jpg'>",
        crop_b64=None,
        rule_id="alt-text-quality",
        context="Sample context",
    )
    assert decision.classification == "needs_human"
    assert decision.confidence is None
    assert decision.ai_status in {"BLOCKED", "ERROR"}
    assert "no pixels captured" in decision.reason.lower()
    mock_ask.assert_not_called()

    # 2. Test triage_finding with image-dependent rule and no crop
    packet = EvidencePacket(
        finding_id="F-IMG-01",
        wcag="1.1.1",
        rule="alt-text-quality",
        page_url="https://example.com/test",
        target_html="<img src='missing.png'>",
        ancestor_chain=["main", "body", "html"],
        surrounding_text="Surrounding context text",
        computed=ComputedProperties(
            accessible_name="",
            role="img",
            text_decoration="none",
            color="#111",
            parent_text_color="#fff",
        ),
        screenshot_crop_b64=None,
    )
    triage_res = triage_finding(caller, packet)
    assert triage_res.verdict == "needs_human"
    assert triage_res.confidence is None
    assert triage_res.ai_status == "BLOCKED"
    assert "no pixels captured" in (triage_res.reason or "").lower()
    mock_ask.assert_not_called()


def test_cache_deduplication_and_run2_cache_hits(tmp_path):
    """Identical page/image evidence is reused across fresh wrappers and scan IDs."""
    db_path = tmp_path / "cache_test.db"
    db_conn = init_db(db_path)

    # Insert a scan record
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com/1", "https://example.com/2"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, "https://example.com/1"))
    page_id = cur.lastrowid

    # Create 17 identical logo review items (e.g. repeated site header logo)
    logo_b64 = _create_sample_png(width=120, height=40, color=(10, 80, 160))
    for i in range(17):
        cur.execute(
            """INSERT INTO check_results (page_id, rule_id, result, criterion, detail)
               VALUES (?, ?, ?, ?, ?)""",
            (
                page_id,
                "alt-text-quality",
                "NEEDS_REVIEW",
                "1.1.1",
                json.dumps(
                    {
                        "html": f"<img src='/assets/brand-logo.png' data-a11y-name-index='{i}'>",
                        "screenshot_crop_b64": logo_b64,
                        "alt": "",
                        "heading_text": "Company Portal",
                        "surrounding_text": "Header navigation bar",
                        "parent_text": "Home link",
                        "parent_accessible_name": "Home",
                    }
                ),
            ),
        )
    db_conn.commit()

    # Setup caller with mock vision model returning ImageAnalysisVerdict
    mock_caller = AICallWrapper(conn=db_conn, scan_id=scan_id)
    mock_caller.model = "qwen2.5vl:7b"
    mock_config = AppConfig()
    mock_config.vision_model = "qwen2.5vl:7b"
    mock_config.use_hosted_vision = False
    mock_caller.config = mock_config

    def custom_inference(system, user_text, image_b64, schema_cls):
        # Returns informative verdict for the brand logo
        return json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Company Logo",
                "reason": "Graphic represents the official brand logo.",
                "uses_visible_evidence": True,
            }
        )

    mock_caller.set_custom_caller(custom_inference)

    # RUN 1: Classify all 17 logos
    classify_review_queue_images(db_conn, scan_id, mock_caller)

    # One model query supports 16 explicitly counted grouped reuses, without cache lookups.
    assert mock_caller.calls_made == 1
    assert mock_caller.cache_hits == 0
    assert mock_caller.grouped_reuse_count == 16
    assert mock_caller.cache_misses == 1
    assert mock_caller.cache_lookups == 1
    assert mock_caller.cache_hit_ratio == 0.0

    # RUN 2: Re-run on a second scan with the same database
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com/1"]), "{}", str(tmp_path)),
    )
    scan_id_2 = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id_2, "https://example.com/1"))
    page_id_2 = cur.lastrowid
    cur.execute(
        """INSERT INTO check_results (page_id, rule_id, result, criterion, detail)
           VALUES (?, ?, ?, ?, ?)""",
        (
            page_id_2,
            "alt-text-quality",
            "NEEDS_REVIEW",
            "1.1.1",
            json.dumps(
                {
                    "html": "<img src='/assets/brand-logo.png' data-a11y-name-index='99'>",
                    "screenshot_crop_b64": logo_b64,
                    "alt": "",
                    "heading_text": "Company Portal",
                    "surrounding_text": "Header navigation bar",
                    "parent_text": "Home link",
                    "parent_accessible_name": "Home",
                }
            ),
        ),
    )
    db_conn.commit()

    caller_run2 = AICallWrapper(conn=db_conn, scan_id=scan_id_2)
    caller_run2.model = "qwen2.5vl:7b"
    caller_run2.config = mock_config
    caller_run2.set_custom_caller(custom_inference)

    classify_review_queue_images(db_conn, scan_id_2, caller_run2)

    # Run 2 on the same image must hit SQLite cache with 100% hits (> 80%)
    assert caller_run2.calls_made == 0
    assert caller_run2.cache_hits == 1
    assert caller_run2.cache_misses == 0
    assert caller_run2.cache_hit_ratio == 1.0


def test_missing_confidence_is_preserved_separately_from_support(tmp_path):
    """Context agreement can raise support without inventing a numeric model score."""
    db_conn = init_db(tmp_path / "calib_test.db")
    caller = AICallWrapper(conn=db_conn)
    caller.model = "qwen2.5vl:7b"
    mock_config = AppConfig()
    mock_config.vision_model = "qwen2.5vl:7b"
    caller.config = mock_config

    logo_b64 = _create_sample_png(50, 50, (200, 200, 200))

    # Case 1: Model alone classifies image as informative
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Mandala artwork",
                "reason": "Intricate circular geometric mandala design.",
                "uses_visible_evidence": True,
            }
        )
    )
    dec1 = classify_image_purpose(
        caller=caller,
        html="<img src='mandala.jpg' alt=''>",
        crop_b64=logo_b64,
        rule_id="alt-text-quality",
        context="Decorative artwork section",
    )
    assert dec1.classification == "informative"
    assert dec1.support_level == "LOW"
    assert dec1.confidence is None
    assert dec1.model_reported_confidence is None

    # Case 2: Agreement with deterministic presentational semantics
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "decorative",
                "suggested_alt": None,
                "reason": "Abstract border background decoration.",
                "uses_visible_evidence": True,
            }
        )
    )
    dec2 = classify_image_purpose(
        caller=caller,
        html="<img src='divider.png' role='presentation' alt=''>",
        crop_b64=logo_b64,
        rule_id="alt-text-quality",
        context="Divider line",
    )
    assert dec2.classification == "decorative"
    assert dec2.support_level == "MEDIUM"
    assert dec2.confidence is None
    assert dec2.model_reported_confidence is None

    # Case 3: Verify report rendered output never displays 1.00
    cur = db_conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, "https://example.com"))
    page_id = cur.lastrowid
    cur.execute(
        """INSERT INTO check_results (page_id, rule_id, result, criterion, detail, confidence)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (page_id, "alt-text-quality", "NEEDS_REVIEW", "1.1.1", "{}", 0.75),
    )
    cr_id = cur.lastrowid
    cur.execute(
        """INSERT INTO findings (public_id, check_result_id, fingerprint, title, status,
                                 severity, priority, wcag_criterion, triage_confidence)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        ("A11Y-LOGO-01", cr_id, "fp_logo", "Logo Alt", "OPEN", "MEDIUM", "P3", "1.1.1", 0.75),
    )
    # Log human decisions (Accept/Reject)
    log_human_decision(db_conn, "A11Y-LOGO-01", "ACCEPT", reviewer="Lead Auditor")
    db_conn.commit()

    html_out = render_report_html(db_conn, scan_id)
    assert "1.00" not in html_out
    assert "Confidence: 1.0" not in html_out


def test_schema_retry_once_and_fallback_to_review(tmp_path):
    """On invalid JSON output, retry once; if still invalid, fall back to REVIEW."""
    db_conn = init_db(tmp_path / "retry_test.db")
    caller = AICallWrapper(conn=db_conn)
    caller.model = "qwen2.5vl:7b"
    mock_config = AppConfig()
    mock_config.vision_model = "qwen2.5vl:7b"
    caller.config = mock_config

    call_count = 0

    def bad_inference(system, user_text, image_b64, schema_cls):
        nonlocal call_count
        call_count += 1
        return "Not valid json response from model"

    caller.set_custom_caller(bad_inference)

    logo_b64 = _create_sample_png(60, 60, (50, 100, 150))
    decision = classify_image_purpose(
        caller=caller,
        html="<img src='test.png'>",
        crop_b64=logo_b64,
        rule_id="alt-text-quality",
        context="Main body content",
    )

    # 1 retry performed (2 total attempts)
    assert call_count == 2
    # Clean fallback to needs_human / REVIEW
    assert decision.classification == "needs_human"
    assert decision.confidence is None
    assert decision.ai_status in {"BLOCKED", "ERROR"}
    assert "fallback" in decision.reason.lower() or "invalid" in decision.reason.lower()


def test_real_verdicts_with_pixels_for_logos_and_mandalas(tmp_path):
    """Logos and mandala images receive schema-validated verdicts with real pixels."""
    db_conn = init_db(tmp_path / "pixels_test.db")
    caller = AICallWrapper(conn=db_conn)
    caller.model = "qwen2.5vl:7b"
    mock_config = AppConfig()
    mock_config.vision_model = "qwen2.5vl:7b"
    caller.config = mock_config

    # Logo test
    logo_pixels = _create_sample_png(200, 80, (20, 40, 180))
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Company Logo",
                "reason": "Visible wordmark and emblem identifying the organization.",
                "uses_visible_evidence": True,
            }
        )
    )
    logo_res = classify_image_purpose(
        caller=caller,
        html="<img src='logo.svg' alt=''>",
        crop_b64=logo_pixels,
        rule_id="alt-text-quality",
        context="Header navigation banner; Company Portal",
    )
    assert logo_res.classification == "informative"
    assert logo_res.suggested_alt == "Company Logo"
    assert logo_res.uses_visible_evidence is True
    assert logo_res.confidence is None

    # Mandala test
    mandala_pixels = _create_sample_png(300, 300, (180, 120, 60))
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "decorative",
                "suggested_alt": None,
                "reason": "Purely decorative circular geometric pattern behind card.",
                "uses_visible_evidence": True,
            }
        )
    )
    mandala_res = classify_image_purpose(
        caller=caller,
        html="<div class='mandala-pattern' style='background-image: url(mandala.png)'></div>",
        crop_b64=mandala_pixels,
        rule_id="alt-text-quality",
        context="Background decorative card element",
    )
    assert mandala_res.classification == "decorative"
    assert mandala_res.suggested_alt is None
    assert mandala_res.uses_visible_evidence is True
    assert mandala_res.confidence is None


def test_multi_method_real_pixel_capture_and_phash():
    """Pixel capture handles <img> (request/data), <svg>, and CSS background."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.evidence.image import capture_element_pixels

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        # Create HTML with img (data url), svg, and css background
        img_data = _create_sample_png(40, 40, (255, 0, 0))
        html = f"""<!DOCTYPE html>
        <html>
        <body>
          <h1>Gallery Header</h1>
          <img id="img-target" src="data:image/png;base64,{img_data}"
               alt="logo" style="width:40px;height:40px;">
          <svg id="svg-target" width="50" height="50" viewBox="0 0 50 50">
            <rect width="50" height="50" fill="blue"/>
          </svg>
          <div id="bg-target"
               style="width:60px;height:60px;background-image:url('data:image/png;base64,{img_data}');">
          </div>
          <div id="broken-target" style="width:0px;height:0px;display:none;"></div>
        </body>
        </html>"""
        page.set_content(html)

        # 1. <img> via data URL
        res_img = capture_element_pixels(page, "#img-target", tag_name="img")
        assert res_img.pixels_captured is True
        assert res_img.crop_b64 is not None
        assert len(res_img.phash) == 16
        assert res_img.capture_method in ("data_url", "locator.screenshot", "canvas_extract")

        # 2. <svg> via svg screenshot
        res_svg = capture_element_pixels(page, "#svg-target", tag_name="svg", is_svg=True)
        assert res_svg.pixels_captured is True
        assert res_svg.crop_b64 is not None
        assert len(res_svg.phash) == 16
        assert res_svg.capture_method in ("svg_screenshot", "locator.screenshot")

        # 3. CSS background
        res_bg = capture_element_pixels(page, "#bg-target", tag_name="div", is_bg=True)
        assert res_bg.pixels_captured is True
        assert res_bg.crop_b64 is not None
        assert len(res_bg.phash) == 16

        # 4. Broken / unobtainable pixels
        res_broken = capture_element_pixels(page, "#broken-target")
        assert res_broken.pixels_captured is False
        assert res_broken.failure_reason != ""

        browser.close()


def test_logo_alt_check_captures_pixels_and_receives_ai_verdict(tmp_path):
    """Generic alt 'logo' captures real pixels, context, and receives AI suggestion."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.semantic import check_alt_text_quality

    db_path = tmp_path / "logo_audit.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, "https://example.com"))
    page_id = cur.lastrowid
    conn.commit()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        logo_data = _create_sample_png(80, 80, (0, 128, 255))
        html = f"""<!DOCTYPE html>
        <html>
        <head><title>Arvesta Finance</title></head>
        <body>
          <header>
            <h2>Arvesta Corporate Portal</h2>
            <img id="site-logo" src="data:image/png;base64,{logo_data}" alt="logo">
          </header>
        </body>
        </html>"""
        page.set_content(html)

        # Run semantic alt text quality check
        check_alt_text_quality(page, conn=conn, page_id=page_id)
        browser.close()

    # Verify check_results row
    row = conn.execute(
        """SELECT result, detail FROM check_results
           WHERE page_id = ? AND rule_id = 'alt-text-quality'""",
        (page_id,),
    ).fetchone()
    assert row is not None
    assert row[0] == "NEEDS_REVIEW"
    det = json.loads(row[1])
    assert det["pixels_captured"] is True
    assert det["screenshot_crop_b64"] is not None
    assert len(det["phash"]) == 16
    assert "Arvesta Corporate Portal" in (det.get("heading_text") or det.get("surrounding_text"))

    # Now run AI classification on this review item
    caller = AICallWrapper(conn=conn, scan_id=scan_id)
    caller.model = "qwen2.5vl:7b"
    mock_config = AppConfig()
    mock_config.vision_model = "qwen2.5vl:7b"
    caller.config = mock_config
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Arvesta Logo",
                "reason": "Emblem identifying Arvesta Finance brand.",
                "uses_visible_evidence": True,
            }
        )
    )

    classify_review_queue_images(conn, scan_id, caller)

    # Verify updated row
    updated_row = conn.execute(
        "SELECT result, confidence, detail FROM check_results WHERE page_id = ?",
        (page_id,),
    ).fetchone()
    assert updated_row[0] == "NEEDS_REVIEW"
    up_det = json.loads(updated_row[2])
    assert up_det["ai_classification"] == "informative"
    assert up_det["suggested_alt"] == "Arvesta Logo"
    assert up_det["requires_human_accept"] is True
    assert up_det["confidence"] is None
    assert up_det["model_reported_confidence"] is None


def test_images_of_text_capture_and_countable_report_summary(tmp_path):
    """check_images_of_text captures pixels and report tracks countable pixel summary."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.semantic import check_images_of_text
    from a11y_audit.report.builder import _finding_data, _report_context, render_report_html

    db_path = tmp_path / "imgtext.db"
    conn = init_db(db_path)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, "https://example.com"))
    page_id = cur.lastrowid
    conn.commit()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        valid_img = _create_sample_png(120, 40, (10, 20, 30))
        html = f"""<!DOCTYPE html>
        <html>
        <body>
          <main>
            <h1>Product Features</h1>
            <img id="img-valid" src="data:image/png;base64,{valid_img}" alt="banner">
            <svg id="svg-valid" width="60" height="30"><text x="10" y="20">Save</text></svg>
          </main>
        </body>
        </html>"""
        page.set_content(html)
        check_images_of_text(page, conn=conn, page_id=page_id)
        browser.close()

    # Verify check_results
    rows = conn.execute(
        "SELECT detail FROM check_results WHERE page_id = ? AND rule_id = 'images-of-text'",
        (page_id,),
    ).fetchall()
    assert len(rows) >= 1
    det = json.loads(rows[0][0])
    assert det["pixels_captured"] is True
    assert det["screenshot_crop_b64"] is not None

    # Test report builder includes countable pixel summary
    findings, inconclusive, *_ = _finding_data(conn, scan_id)
    rep_data = _report_context(conn, scan_id, findings, inconclusive)
    summary = rep_data.get("image_pixel_summary")
    assert summary is not None
    assert summary["total"] >= 1
    assert summary["pixels_captured"] >= 1
    assert summary["no_pixels_captured"] == 0

    html = render_report_html(conn, scan_id)
    assert "Image Assessment Status" in html
    assert "Pixels: Captured" in html


def test_ai_cache_only_stores_valid_schema_verdicts_never_errors_or_failures(tmp_path):
    """AICallWrapper must never cache 'no pixels', 'no context', needs_human, or errors."""
    from a11y_audit.ai.schemas import ImageAnalysisVerdict

    db_path = tmp_path / "cache_purity.db"
    conn = init_db(db_path)
    caller = AICallWrapper(conn=conn, model="qwen2.5vl:7b")

    # 1. Non-valid verdict (needs_human / no pixels)
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "unknown",
                "reason": "Visual assessment was unavailable: no pixels captured.",
                "uses_visible_evidence": False,
            }
        )
    )
    res1 = caller.ask(
        system="test",
        user_text="test",
        schema_cls=ImageAnalysisVerdict,
        cache_key_override="bad-cache-key-1",
    )
    assert res1.data.verdict == "unknown"

    # Verify NOT in memory cache and NOT in SQLite cache
    assert "bad-cache-key-1" not in caller._memory_cache
    row = conn.execute(
        "SELECT decision_json FROM ai_decision_cache WHERE cache_key = 'bad-cache-key-1'"
    ).fetchone()
    assert row is None

    # 2. Valid schema verdict (informative / decorative)
    caller.set_custom_caller(
        lambda s, u, img, schema: json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Arvesta Brand Mark",
                "reason": "Logo identifying the organization.",
                "uses_visible_evidence": True,
            }
        )
    )
    res2 = caller.ask(
        system="test",
        user_text="test",
        schema_cls=ImageAnalysisVerdict,
        cache_key_override="good-cache-key-1",
    )
    assert res2.data.verdict == "informative"
    assert res2.input_hash in caller._memory_cache
    row_good = conn.execute(
        "SELECT decision_json FROM ai_decision_cache WHERE cache_key = ?", (res2.input_hash,)
    ).fetchone()
    assert row_good is not None
    assert "informative" in row_good[0]


def test_resize_1296_and_non_blank_detection():
    """Images sized 1296x1296 scale to 1024; non-blank flags transparent vs valid crops."""
    from a11y_audit.evidence.image import is_crop_non_blank

    # 1296x1296 image
    img_1296 = _create_sample_png(1296, 1296, (120, 80, 240))
    resized_b64, w, h = resize_image_crop(img_1296, max_longest_side=1024)
    assert w == 1024
    assert h == 1024
    assert max(w, h) <= 1024
    assert is_crop_non_blank(img_1296) is True

    # Fully transparent image is blank
    img_trans = Image.new("RGBA", (50, 50), (0, 0, 0, 0))
    buf = io.BytesIO()
    img_trans.save(buf, format="PNG")
    trans_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    assert is_crop_non_blank(trans_b64) is False


def test_prompt_version_bumped_to_v4():
    """Context-grounded image assessments must be isolated from earlier cached responses."""
    from a11y_audit.ai.decorative import IMAGE_TRIAGE_PROMPT_VERSION

    assert IMAGE_TRIAGE_PROMPT_VERSION == "image-triage-v4.0"
