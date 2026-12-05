"""Tests for Max-Accuracy AI Pipeline (RTX 5050 8 GB VRAM)."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from a11y_audit.ai.call_wrapper import (
    AICallError,
    AICallWrapper,
    _extract_json_text,
    ai_phase_budget,
)
from a11y_audit.ai.decorative import classify_review_queue_images
from a11y_audit.ai.schemas import ComputedProperties, EvidencePacket
from a11y_audit.ai.triage import triage_finding
from a11y_audit.checks.semantic import check_alt_text_quality
from a11y_audit.config import AppConfig, load_config
from a11y_audit.db.models import init_db
from a11y_audit.evidence.image import is_sufficient_image_crop, resize_image_crop


def _make_png_b64(
    width: int = 24, height: int = 24, color: tuple[int, int, int] = (20, 90, 160)
) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def test_unified_model_vram_options_and_768_downscale(monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify qwen3-vl:8b defaults, keep_alive=10m, num_ctx=4096, format schema, and 768px cap."""
    cfg = load_config("config/default.yaml")
    assert cfg.model == "qwen3-vl:8b-instruct"
    assert cfg.vision_model == "qwen3-vl:8b-instruct"
    assert cfg.ai_max_inference_calls == 500
    assert cfg.ai_budget_seconds == 3600.0
    assert cfg.ai_wall_budget_fraction is None
    assert cfg.ai_max_output_tokens == 1024
    assert ai_phase_budget(cfg, 450.0, inspected_pages=24) == 3600.0

    monkeypatch.setenv("OLLAMA_MODEL", "qwen3-vl:4b")
    monkeypatch.setenv("OLLAMA_VISION_MODEL", "qwen3-vl:4b")
    cfg_env = load_config("nonexistent.yaml")
    assert cfg_env.model == "qwen3-vl:4b"
    assert cfg_env.vision_model == "qwen3-vl:4b"

    # Verify Ollama payload includes keep_alive=10m, num_ctx=4096, temperature=0, seed=42, format
    captured_payloads: list[dict] = []
    mock_transport = MagicMock()
    mock_transport._loaded_models = {"qwen3-vl:8b-instruct"}
    mock_transport.last_usage = None

    def fake_request_content(payload: dict, timeout: float | None = None) -> str:
        captured_payloads.append(payload)
        return json.dumps(
            {
                "verdict": "FALSE_POSITIVE",
                "confidence": 0.9,
                "reasoning": "Link has visible underline.",
                "evidence_used": ["target_html", "computed"],
                "manual_review_required": False,
                "wcag_relevance": "SC 1.4.1",
            }
        )

    mock_transport.request_content.side_effect = fake_request_content
    wrapper = AICallWrapper(AppConfig(ai_analysis_enabled=True))
    wrapper._transport = mock_transport

    pkt = EvidencePacket(
        finding_id="f-1",
        rule="color-alone",
        wcag="1.4.1",
        page_url="https://example.com",
        selector="p > a",
        target_html='<a href="/about">About</a>',
        surrounding_text="Read About us.",
        ancestor_chain=["body", "p"],
        computed=ComputedProperties(
            color="rgb(0,0,255)",
            background_color="rgb(255,255,255)",
            parent_text_color="rgb(0,0,0)",
            role="link",
            text_decoration="underline",
            in_text_block=True,
        ),
    )
    triage_finding(wrapper, pkt)
    assert len(captured_payloads) == 1
    payload = captured_payloads[0]
    assert payload["model"] == "qwen3-vl:8b-instruct"
    assert payload["keep_alive"] == "10m"
    assert payload["options"]["num_ctx"] == 4096
    assert payload["options"]["num_predict"] == 1024
    assert payload["options"]["temperature"] == 0
    assert payload["options"]["seed"] == 42
    assert isinstance(payload["format"], dict)

    # Verify 768px downscale default
    large_b64 = _make_png_b64(1600, 1200)
    _resized_b64, w, h = resize_image_crop(large_b64)
    assert max(w, h) == 768
    assert (w, h) == (768, 576)


def test_sha256_pixel_deduplication_fans_out_across_pages(tmp_path: Path) -> None:
    """Identical (sha256, alt, role) visuals across pages run vision AI once and fan out."""
    conn = init_db(tmp_path / "audit.db")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://www.neo.group"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid

    crop_b64 = _make_png_b64(120, 60, (10, 80, 140))
    for p_idx in range(1, 3):
        cur.execute(
            "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
            (scan_id, f"https://www.neo.group/page-{p_idx}"),
        )
        page_id = cur.lastrowid
        for _ in range(2):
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
                            "html": '<img src="/logo.png" alt="Neo Group Logo">',
                            "alt": "Neo Group Logo",
                            "width": 120,
                            "height": 60,
                            "screenshot_crop_b64": crop_b64,
                            "surrounding_text": "Header navigation",
                        }
                    ),
                ),
            )
    conn.commit()

    calls = 0

    def fake_vision(sys_p: str, usr_p: str, img_b64: str | None, schema: object) -> str:
        nonlocal calls
        calls += 1
        return json.dumps(
            {
                "verdict": "informative",
                "suggested_alt": "Neo Group",
                "reason": "Corporate wordmark logo.",
                "uses_visible_evidence": True,
            }
        )

    wrapper = AICallWrapper(
        AppConfig(ai_analysis_enabled=True, vision_model="qwen3-vl:8b"),
        conn=conn,
        scan_id=scan_id,
    )
    wrapper.set_custom_caller(fake_vision)

    stats = classify_review_queue_images(conn, scan_id, wrapper)
    assert calls == 1
    assert stats["queued_images"] == 4
    assert stats["unique_visuals"] == 1
    assert stats["vision_classified"] == 4
    assert stats["budget_reached"] == 0


def test_rule_specific_triage_prompts_for_sc141_and_sc222() -> None:
    """SC 1.4.1 and SC 2.2.2 route to rule-specific prompts without image instructions."""
    prompts_seen: list[tuple[str, str]] = []
    wrapper = AICallWrapper(AppConfig(ai_analysis_enabled=True))

    def fake_triage(sys_p: str, usr_p: str, img_b64: str | None, schema: object) -> str:
        prompts_seen.append((sys_p, usr_p))
        return json.dumps(
            {
                "verdict": "CONFIRMED",
                "confidence": 0.91,
                "reasoning": "Missing non-color cue and controls.",
                "evidence_used": ["target_html", "computed"],
                "manual_review_required": False,
                "wcag_relevance": "SC 1.4.1 / 2.2.2",
            }
        )

    wrapper.set_custom_caller(fake_triage)

    pkt_141 = EvidencePacket(
        finding_id="f-141",
        rule="color-alone",
        wcag="1.4.1",
        page_url="https://example.com",
        selector="p > a",
        target_html='<a href="/docs">Read docs</a>',
        surrounding_text="For details Read docs here.",
        ancestor_chain=["body", "p"],
        computed=ComputedProperties(
            color="rgb(0,102,204)",
            background_color="rgb(255,255,255)",
            parent_text_color="rgb(34,34,34)",
            role="link",
            text_decoration="none",
            in_text_block=True,
        ),
    )
    triage_finding(wrapper, pkt_141)
    assert "Do NOT look for images or alt text" in prompts_seen[-1][1]
    assert "<3:1" in prompts_seen[-1][1]

    pkt_222 = EvidencePacket(
        finding_id="f-222",
        rule="pause-stop-hide",
        wcag="2.2.2",
        page_url="https://example.com",
        selector="video.hero",
        target_html='<video class="hero" autoplay loop muted src="hero.mp4"></video>',
        surrounding_text="Hero banner without pause or stop button",
        ancestor_chain=["body", "section"],
        computed=ComputedProperties(role="video"),
    )
    triage_finding(wrapper, pkt_222)
    assert "SC 2.2.2 (Pause, Stop, Hide)" in prompts_seen[-1][1]
    assert "autoplay, loop, muted, controls" in prompts_seen[-1][1]


def test_aria_hidden_image_inside_unnamed_control_remains_flagged(tmp_path: Path) -> None:
    """aria-hidden='true' img as sole child of unnamed <a>/<button> must NOT be auto-decorative."""
    conn = init_db(tmp_path / "audit.db")
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(["https://example.com"]), "{}", str(tmp_path)),
    )
    scan_id = cur.lastrowid
    cur.execute(
        "INSERT INTO pages (scan_id, url) VALUES (?, ?)",
        (scan_id, "https://example.com"),
    )
    page_id = cur.lastrowid

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(
            """
            <html><body>
              <a href="/next"><img src="arrow.png" width="24" height="24" aria-hidden="true"></a>
              <button aria-label="Close">
                <img src="x.png" width="24" height="24" aria-hidden="true">
              </button>
            </body></html>
            """
        )
        results = check_alt_text_quality(page, conn, page_id)
        browser.close()

    fails = [r for r in results if r.get("result") == "FAIL"]
    assert len(fails) == 1
    assert "lacks alternative text" in fails[0]["detail"]["title"]


def test_defensive_think_strip_and_raw_failure_logging(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Strip <think> blocks and fences; log raw_output[:500] on schema failure."""
    raw = '<think>internal reasoning</think>\n```json\n{"ok": true}\n```'
    assert _extract_json_text(raw) == '{"ok": true}'

    wrapper = AICallWrapper(AppConfig(ai_analysis_enabled=True))
    wrapper.set_custom_caller(lambda *args: "<think>oops</think> not-valid-json")
    with caplog.at_level("WARNING"), pytest.raises(AICallError):
        wrapper.ask(
            system="sys",
            user_text="usr",
            schema_cls=None,
            prompt_version="v1",
            task_name="test_bad_json",
        )
    assert "raw_output[:500]=" in caplog.text
    assert "not-valid-json" in caplog.text


def test_banner_crop_768x12_is_sufficient_and_pdf_404_www_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """768x12 downscaled border SVG passes crop check; apex 404 PDF falls back to www."""
    banner_b64 = _make_png_b64(1440, 22)
    resized_b64, w, h = resize_image_crop(banner_b64)
    assert (w, h) == (768, 12)
    assert is_sufficient_image_crop(resized_b64) is True

    from types import SimpleNamespace

    from a11y_audit.checks.pdf_checker import download_and_audit_pdf
    from a11y_audit.crawler.safe_fetch import FetchError

    seen_urls: list[str] = []

    def fake_fetch(url: str, *args: object, **kwargs: object) -> object:
        seen_urls.append(url)
        if url.startswith("https://neowealthpartners.com/"):
            raise FetchError("HTTP 404", url=url)
        return SimpleNamespace(
            content=b"%PDF-1.4\n%%EOF\n",
            content_type="application/pdf",
            final_url=url,
            redirect_count=0,
        )

    monkeypatch.setattr("a11y_audit.crawler.safe_fetch.fetch_bytes", fake_fetch)
    monkeypatch.setattr("a11y_audit.checks.pdf_checker.validate_url", lambda *a, **kw: None)
    monkeypatch.setattr(
        "a11y_audit.checks.pdf_checker.audit_pdf",
        lambda content, url, **kw: {
            "summary": {"url": url, "file_name": "Investor_Charter.pdf", "status": "PASS"},
            "findings": [],
        },
    )

    res = download_and_audit_pdf(
        "https://neowealthpartners.com/Investor_Charter.pdf",
        authorized={"www.neo.group", "neowealthpartners.com", "www.neowealthpartners.com"},
        host_page_url="https://www.neo.group/nwp_regulatory_notice",
        allowed_document_hosts=["neowealthpartners.com", "www.neowealthpartners.com"],
    )
    assert seen_urls == [
        "https://neowealthpartners.com/Investor_Charter.pdf",
        "https://www.neowealthpartners.com/Investor_Charter.pdf",
    ]
    assert res["summary"]["fetch_status"] == "COMPLETED"
    assert res["summary"]["final_url"] == "https://www.neowealthpartners.com/Investor_Charter.pdf"
