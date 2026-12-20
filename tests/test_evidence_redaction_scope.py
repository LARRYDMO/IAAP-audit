"""Privacy masks must never become the colors measured by subsequent checks."""
from __future__ import annotations

import base64
import hashlib
import io
import json

import pytest
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright

from a11y_audit.checks._common import persist_result
from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.evidence.capture import capture_page, temporary_evidence_redaction
from a11y_audit.evidence.image import capture_element_pixels
from a11y_audit.evidence.packet import (
    capture_padded_screenshot_b64,
    enrich_page_findings_evidence,
)
from a11y_audit.remediation.colors import contrast_color_proposal

_STYLE = """el => {
    const s=getComputedStyle(el);
    return {color:s.color,background:s.backgroundColor,filter:s.filter,
            shadow:s.textShadow,html:el.outerHTML,
            temporary_styles:document.querySelectorAll(
              'style[id^="a11y-evidence-redaction-"]').length,
            has_flag:Object.prototype.hasOwnProperty.call(window,'__a11y_evidence_redacted')};
}"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


@pytest.fixture()
def page(browser):
    image = Image.new("RGB", (80, 60), "white")
    ImageDraw.Draw(image).rectangle((12, 12, 40, 40), fill="#336699")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    data = base64.b64encode(buffer.getvalue()).decode()
    context = browser.new_context(viewport={"width": 800, "height": 600})
    context.route("https://public.example/**", lambda route: route.fulfill(
        content_type="text/html", body='<!doctype html><html lang="en"><title>Control</title>'
        '<style>main{padding:40px}input{color:#336699;background:#fefefe;width:280px;'
        'height:42px;filter:none;text-shadow:none;font:18px Arial}</style><main><h1>Control</h1>'
        '<label for="private">Email</label><input id="private" value="public@example.test">'
        f'<img id="icon" alt="Blue rectangle" src="data:image/png;base64,{data}">'
        '<p id="editable" contenteditable="true" style="font-size:16px;color:#707070;'
        'background:white;width:450px;height:64px">Editable visitor information</p></main></html>',
    ))
    instance = context.new_page()
    instance.goto("https://public.example/")
    yield instance
    context.close()


def _database(tmp_path, page):
    conn = init_db(tmp_path / "audit.db")
    scan = repo.create_scan(conn, [page.url], {"wcag_level": "AAA"}, str(tmp_path))
    page_id = repo.create_page(conn, scan, page.url)
    return conn, scan, page_id


@pytest.mark.parametrize("entrypoint", ["page", "padded", "image"])
def test_every_capture_entrypoint_restores_original_input_styles(page, tmp_path, entrypoint):
    before = page.locator("#private").evaluate(_STYLE)
    assert before["color"] == "rgb(51, 102, 153)"
    assert before["background"] == "rgb(254, 254, 254)"
    assert before["filter"] == "none" and not before["has_flag"]
    if entrypoint == "page":
        conn, scan, page_id = _database(tmp_path, page)
        with conn:
            finding = persist_result(
                conn, page_id, rule_id="label", result="FAIL", criterion="3.3.2",
                selector="#private", dom_snippet=before["html"], detail={"selector": "#private"},
            )
            capture_page(page, tmp_path, scan, page_id, conn, flagged_elements=[{
                "finding_id": finding["finding_id"], "selector": "#private",
            }], include_page_artifacts=False)
            raw = conn.execute(
                "SELECT file_path FROM evidence WHERE evidence_type='viewport_screenshot'",
            ).fetchone()[0]
            box = page.locator("#private").bounding_box()
            with Image.open(raw) as screenshot:
                pixel = screenshot.convert("RGB").getpixel(
                    (int(box["x"] + box["width"] - 30), int(box["y"] + box["height"] / 2)),
                )
                assert max(pixel) < 90  # Actual captured privacy background remains dark.
        conn.close()
    elif entrypoint == "padded":
        encoded = capture_padded_screenshot_b64(page, "#private", padding=8)
        assert encoded
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as screenshot:
            pixel = screenshot.convert("RGB").getpixel(
                (screenshot.width - 38, screenshot.height // 2),
            )
            assert max(pixel) < 90
    else:
        result = capture_element_pixels(page, "#icon")
        assert result.pixels_captured and result.crop_b64
    assert page.locator("#private").evaluate(_STYLE) == before


def test_nested_exception_removes_only_owned_mask_and_restores_original_flag(page):
    page.evaluate("""() => {
        const original={marker:'original'};
        window.original_redaction_flag=original;
        Object.defineProperty(window,'__a11y_evidence_redacted',
          {value:original,writable:false,enumerable:false,configurable:true});
        const style=document.createElement('style');
        style.id='a11y-evidence-redaction'; style.textContent='h1{font-weight:700}';
        document.head.appendChild(style);
    }""")
    before = page.locator("#private").evaluate(_STYLE)
    with (pytest.raises(RuntimeError, match="controlled nested failure"),
          temporary_evidence_redaction(page)):
        assert page.locator("#private").evaluate(_STYLE)["temporary_styles"] == 1
        with temporary_evidence_redaction(page):
            assert page.locator("#private").evaluate(_STYLE)["temporary_styles"] == 1
        assert page.locator("#private").evaluate(_STYLE)["color"] == "rgba(0, 0, 0, 0)"
        raise RuntimeError("controlled nested failure")
    assert page.locator("#private").evaluate(_STYLE) == before
    assert page.locator("#a11y-evidence-redaction").count() == 1
    assert page.evaluate("""() => {
        const d=Object.getOwnPropertyDescriptor(window,'__a11y_evidence_redacted');
        return d.value===window.original_redaction_flag && !d.writable &&
               !d.enumerable && d.configurable;
    }""")


def test_capture_exception_restores_styles_before_error_escapes(page, tmp_path, monkeypatch):
    before = page.locator("#private").evaluate(_STYLE)
    conn, scan, page_id = _database(tmp_path, page)
    try:
        def fail_content():
            assert page.locator("#private").evaluate(_STYLE)["color"] == "rgba(0, 0, 0, 0)"
            raise RuntimeError("controlled snapshot failure")

        monkeypatch.setattr(page, "content", fail_content)
        with pytest.raises(RuntimeError, match="controlled snapshot failure"):
            capture_page(page, tmp_path, scan, page_id, conn)
        assert page.locator("#private").evaluate(_STYLE) == before
    finally:
        conn.close()


def test_default_focus_frame_masks_all_sensitive_fields_without_style_mutation(page):
    from a11y_audit.checks.keyboard import _capture_focus_frame

    page.locator("#private").evaluate(
        "el => el.setAttribute('style','width:280px;height:42px')",
    )
    page.evaluate("""() => {
        const textarea=document.createElement('textarea');
        textarea.id='message'; textarea.value='Synthetic confidential message';
        document.querySelector('main').appendChild(textarea);
    }""")
    page.locator("#private").focus()
    selectors = ("#private", "#editable", "#message")
    before = {selector:page.locator(selector).evaluate(_STYLE) for selector in selectors}
    frame = _capture_focus_frame(page)
    assert frame
    with Image.open(io.BytesIO(frame)) as screenshot:
        pixels = screenshot.convert("RGB")
        for selector in selectors:
            box = page.locator(selector).bounding_box()
            point = (int(box["x"] + box["width"] / 2), int(box["y"] + box["height"] / 2))
            assert pixels.getpixel(point) == (255, 0, 255)  # Real Playwright privacy mask.
    assert {selector:page.locator(selector).evaluate(_STYLE) for selector in selectors} == before


def test_actual_contenteditable_aaa_proposal_survives_private_capture(page, tmp_path):
    from a11y_audit.checks.accessible_name import evaluate_with_names

    conn, scan, page_id = _database(tmp_path, page)
    try:
        evaluate_with_names(page, """() => {
            return {nameInfo:a11yName(document.querySelector('#editable'))};
        }""")
        assert page.locator("#editable").get_attribute("data-a11y-name-index") is not None
        run_axe(page, conn, page_id, wcag_level="AAA")
        before = page.locator("#editable").evaluate(_STYLE)
        finding = conn.execute(
            "SELECT fo.finding_id,fo.check_result_id FROM finding_occurrences fo "
            "JOIN check_results cr ON cr.id=fo.check_result_id "
            "WHERE fo.selector='#editable' AND cr.rule_id='color-contrast-enhanced'",
        ).fetchone()
        assert finding is not None  # Real axe, not a synthetic color-only failure.
        capture_page(page, tmp_path, scan, page_id, conn, flagged_elements=[{
            "finding_id": finding["finding_id"], "selector": "#editable", "html": before["html"],
        }], include_page_artifacts=False)
        assert page.locator("#editable").evaluate(_STYLE) == before
        enrich_page_findings_evidence(page, conn, page_id)
        assert page.locator("#editable").evaluate(_STYLE) == before
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["fix_eligible"] is True
        proposal = contrast_color_proposal("color-contrast-enhanced", "#editable", detail)
        assert proposal and proposal["required_ratio"] == 7
        assert proposal["current_foreground"].lower() == "#707070"
        assert proposal["current_background"].lower() == "#ffffff"
        assert proposal["achieved_ratio"] >= 7
    finally:
        conn.close()


@pytest.mark.parametrize("target", ["editable", "input-descendant"])
def test_original_contrast_measurement_pixels_are_sampled_but_never_persisted(
    page, tmp_path, monkeypatch, target,
):
    from playwright.sync_api import Locator

    from a11y_audit.checks.contrast import _pixel_range

    if target == "editable":
        selector = "#editable"
        page.locator(selector).evaluate(
            "el => el.style.backgroundImage='linear-gradient(90deg,white,#ddd)'",
        )
    else:
        selector = "#measurement-parent"
        page.evaluate("""() => {
            const parent=document.createElement('div');
            parent.id='measurement-parent';
            parent.style.cssText='color:#707070;background:linear-gradient(white,#ddd);' +
                                 'width:450px;height:80px';
            parent.innerHTML='Recorded text <input value="Synthetic private field">';
            document.querySelector('main').appendChild(parent);
        }""")
    captured = []
    actual_screenshot = Locator.screenshot

    def remember_pixels(locator, *args, **kwargs):
        pixels = actual_screenshot(locator, *args, **kwargs)
        captured.append(pixels)
        return pixels

    monkeypatch.setattr(Locator, "screenshot", remember_pixels)
    conn, _, page_id = _database(tmp_path, page)
    try:
        result = _pixel_range(page, selector, "#707070", conn=conn, page_id=page_id)
        assert result["status"] == "sampled" and len(captured) == 1
        with Image.open(io.BytesIO(captured[0])) as image:
            rgb = list(image.convert("RGB").getdata())
        assert any(min(pixel) > 240 for pixel in rgb)  # Actual original gradient, not a mask.
        assert (255, 0, 255) not in rgb
        samples = [pixel for pixel in rgb if max(abs(channel - 112) for channel in pixel) > 64]

        def luminance(pixel):
            channels = [channel / 255 for channel in pixel]
            linear = [channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4
                      for channel in channels]
            return sum(value * weight for value, weight in zip(linear, (.2126, .7152, .0722),
                                                               strict=True))

        foreground = luminance((112, 112, 112))
        luminances = [luminance(pixel) for pixel in samples]
        ratios = [(max(value, foreground) + .05) / (min(value, foreground) + .05)
                  for value in luminances]
        assert result["sample_count"] == len(samples)
        assert result["min"] == pytest.approx(min(luminances))
        assert result["max"] == pytest.approx(max(luminances))
        assert result["worst_case_ratio"] == pytest.approx(min(ratios))
        assert result["best_case_ratio"] == pytest.approx(max(ratios))
        rows = conn.execute("SELECT evidence_type,content FROM evidence").fetchall()
        assert len(rows) == 1 and rows[0]["evidence_type"] == "capture_attempt"
        ledger = json.loads(rows[0]["content"])
        assert ledger["status"] == "CAPTURED" and ledger["attempted"] is True
        assert ledger["sha256"] == hashlib.sha256(captured[0]).hexdigest()
        assert ledger["retention"] == "MEMORY_ONLY" and "not retained" in ledger["retention_reason"]
        assert "inline_evidence_id" not in ledger and not ledger["artifact_path"]
        assert "data:image" not in rows[0]["content"]
        assert base64.b64encode(captured[0]).decode() not in rows[0]["content"]
        assert "Synthetic private field" not in rows[0]["content"]
    finally:
        conn.close()


def test_capture_ledger_default_still_retains_supplied_frame(page, tmp_path):
    from a11y_audit.evidence.screenshot_ledger import record_capture

    image = Image.new("RGB", (16, 16), "#336699")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    pixels = buffer.getvalue()
    conn, _, page_id = _database(tmp_path, page)
    try:
        record_capture(conn, page_id, page=page, purpose="default_retention_regression",
                       status="CAPTURED", attempted=True, data=pixels)
        ledger = json.loads(conn.execute(
            "SELECT content FROM evidence WHERE evidence_type='capture_attempt'",
        ).fetchone()[0])
        frame = conn.execute(
            "SELECT id,content,sha256 FROM evidence WHERE evidence_type='screenshot_frame'",
        ).fetchone()
        assert frame["id"] == ledger["inline_evidence_id"]
        assert frame["content"] == "data:image/png;base64," + base64.b64encode(pixels).decode()
        assert frame["sha256"] == hashlib.sha256(pixels).hexdigest()
        assert "retention" not in ledger
    finally:
        conn.close()
