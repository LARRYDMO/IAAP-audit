"""Rendered regressions for PREAUDIT C02/C03/C06 and H06."""

import base64
import io
import random

import pytest
from PIL import Image
from playwright.sync_api import sync_playwright

from a11y_audit.checks.contrast import check_contextual_contrast, qualify_contrast_target
from a11y_audit.evidence.packet import capture_padded_screenshot_b64
from a11y_audit.remediation.colors import contrast_ratio
from a11y_audit.remediation.selectors import generate_most_specific_selector
from a11y_audit.remediation.templates import generate_rule_fix, validate_rule_fix_in_playwright
from a11y_audit.remediation.validated_fix import contrast_ratio as preview_ratio


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    page = browser.new_page(viewport={"width": 800, "height": 600})
    yield page
    page.close()


def test_hidden_announcer_excluded_without_tool_attributes(page):
    page.set_content('<body style="background:white"><div id="svelte-announcer" '
                     'style="position:absolute;clip:rect(0,0,0,0);clip-path:inset(50%);'
                     'width:1px;height:1px;color:#eee">Announcement</div></body>')
    assert not any(r.get("selector") == "#svelte-announcer"
                   for r in check_contextual_contrast(page))
    assert page.locator('[data-a11y-contrast-index]').count() == 0


def test_only_hidden_announcer_is_not_applicable_without_a_finding(page):
    page.set_content('<div id="announcer" style="position:absolute;left:-9999px;'
                     'width:1px;height:1px;color:#eee;background:white">Announcement</div>')
    rows = check_contextual_contrast(page)
    assert len(rows) == 1 and rows[0]["result"] == "NOT_APPLICABLE"
    assert not rows[0].get("selector")
    assert rows[0]["detail"]["visible_candidates"] == 0


def test_positioned_image_behind_text_is_review_with_pixel_range(page):
    svg = base64.b64encode(b'<svg xmlns="http://www.w3.org/2000/svg" width="800" '
                           b'height="100"><rect width="800" height="100" fill="#000"/></svg>')
    page.set_content('<body style="background:white"><section style="position:relative">'
                     '<img alt="" style="position:absolute;inset:0;width:100%;height:100%" '
                     f'src="data:image/svg+xml;base64,{svg.decode()}">'
                     '<h2 id="target" style="position:relative;color:white">Hero title</h2>'
                     '</section></body>')
    target = next(r for r in check_contextual_contrast(page) if r.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["background_kind"] == "IMAGE"
    pixels = target["detail"]["sampled_luminance_range"]
    assert pixels["status"] == "sampled"
    assert pixels["min"] == 0
    assert target["detail"]["contrast_ratio"] is None
    assert not generate_rule_fix("contextual-contrast", "#target", "", target["detail"]).after_code


def test_one_obstructed_point_prevents_failure_and_css_preview(page):
    page.set_content('<body style="background:white"><p id="target" '
                     'style="position:absolute;top:100px;left:100px;width:300px;height:100px;'
                     'color:#eee;background:white">Dim text</p><div style="position:absolute;'
                     'left:150px;top:125px;width:20px;height:20px;z-index:9"></div></body>')
    target = next(r for r in check_contextual_contrast(page) if r.get("selector") == "#target")
    assert target["result"] == "NEEDS_REVIEW"
    assert target["detail"]["hit_test"]["blocked"] > 0
    fix = generate_rule_fix("contextual-contrast", "#target", "", target["detail"])
    assert not fix.after_code
    preview = validate_rule_fix_in_playwright(page, "contextual-contrast", "#target", "", fix,
                                        target["detail"])
    assert preview["status"] != "PASS"


def test_fifty_selectors_resolve_unique_without_framework_or_injected_tokens(page):
    page.set_content('<main id="content">' + ''.join(
        f'<section><span class="svelte-hash css-123 sc-a jsx-q">Item {i}</span></section>'
        for i in range(50)) + '</main>')
    for index in range(50):
        hint = f'#content > section:nth-of-type({index + 1}) > span'
        selector, count = generate_most_specific_selector(selector_hint=hint, page=page)
        assert count == page.locator(selector).count() == 1
        assert " > " in selector
        assert not any(token in selector for token in
                       ("svelte-", "css-", "sc-", "jsx-", "data-a11y-"))


def test_static_snippet_never_claims_measured_unique_count():
    _, count = generate_most_specific_selector('<span>Words</span>')
    assert count == 0
    fix = generate_rule_fix("color-contrast", "#text", '<p id="text">Text</p>',
                            {"fg_color": "#eee", "bg_color": "white"})
    assert not fix.after_code


def test_solid_fix_uses_actual_live_eligibility_and_exact_recheck(page):
    page.set_content('<p id="target" style="color:#eee;background:#fffbf2">Readable goal</p>')
    measured = qualify_contrast_target(page, "#target")
    assert measured["fix_eligible"]
    fix = generate_rule_fix("color-contrast", "#target", page.locator("#target").inner_html(),
                            measured)
    assert "#target" in fix.after_code
    preview = validate_rule_fix_in_playwright(page, "color-contrast", "#target", "", fix, measured)
    assert preview["status"] == "PASS"
    assert preview["claimed_ratio"] == preview["recheck_ratio"]


def test_one_hundred_colour_pairs_use_identical_unrounded_ratio():
    rng = random.Random(20261115)
    for _ in range(100):
        foreground, background = (tuple(rng.randrange(256) for _ in range(3)) for _ in range(2))
        assert preview_ratio(foreground, background) == contrast_ratio(foreground, background)


@pytest.mark.parametrize("device_scale_factor", [1, 2])
def test_small_empty_link_uses_explicit_ancestor_context_with_same_target(
    browser, device_scale_factor,
):
    page = browser.new_page(
        viewport={"width": 800, "height": 600}, device_scale_factor=device_scale_factor,
    )
    try:
        page.set_content('<main id="card" style="position:relative;width:240px;'
                         'height:160px;background:#ddd">'
                         '<a id="tiny" href="/person" style="position:absolute;left:80px;'
                         'top:60px;display:block;width:10px;height:10px;background:#aaa">'
                         '</a></main>')
        metadata = {}
        crop = capture_padded_screenshot_b64(page, "#tiny", padding=0, capture_metadata=metadata)
        assert crop, metadata
        assert metadata["capture_method"] == "ancestor_context_highlight"
        assert metadata["target_selector"] == "#tiny"
        assert metadata["context_selector"] == "#card"
        assert metadata["fallback_reason"] == "small_or_uniform_target_crop"
        assert metadata["evidence_scope"] == "ancestor_context"
        assert page.locator("#tiny").evaluate("el => el.outerHTML") == (
            '<a id="tiny" href="/person" style="position:absolute;left:80px;'
            'top:60px;display:block;width:10px;height:10px;background:#aaa"></a>'
        )
        image = Image.open(io.BytesIO(base64.b64decode(crop))).convert("RGB")
        red = [(x, y) for y in range(image.height) for x in range(image.width)
               if image.getpixel((x, y)) == (225, 29, 72)]
        assert red, metadata
        assert image.size == (240 * device_scale_factor, 160 * device_scale_factor)
        assert (min(x for x, _ in red), min(y for _, y in red),
                max(x for x, _ in red), max(y for _, y in red)) == (
            80 * device_scale_factor, 60 * device_scale_factor,
            90 * device_scale_factor, 70 * device_scale_factor,
        )
        assert image.getpixel((85 * device_scale_factor, 65 * device_scale_factor)) == (
            170, 170, 170,
        )
    finally:
        page.close()


def test_two_hundred_qualifications_use_one_targeted_evaluation_each(page, monkeypatch):
    page.set_content('<main style="background:white">' + ''.join(
        f'<p id="text-{index}" style="color:#777">Target {index}</p>' for index in range(200))
        + '</main>')
    original = page.evaluate
    calls = []

    def measured_evaluate(script, arg=None):
        calls.append(arg)
        return original(script, arg)

    monkeypatch.setattr(page, "evaluate", measured_evaluate)
    for index in range(200):
        result = qualify_contrast_target(page, f"#text-{index}")
        assert result["selector_match_count"] == 1
    assert calls == [f"#text-{index}" for index in range(200)]


@pytest.mark.parametrize("rule", ["focus-visible", "color-alone", "target-size",
                                 "focus-not-obscured", "reflow", "resize-text", "text-spacing"])
def test_every_css_rule_suppresses_unmeasured_static_selector(rule):
    fix = generate_rule_fix(rule, "span:nth-of-type(1)", "<span>Observed text</span>")
    assert not fix.after_code
    assert "matches 1 element" not in fix.recommended_change
    assert "unmeasured" in fix.implementation_instructions


def test_axe_contrast_failure_remains_the_only_canonical_failure(page, tmp_path):
    from a11y_audit.checks.axe_runner import run_axe
    from a11y_audit.db.models import init_db
    from a11y_audit.db.repo import create_page, create_scan

    page.set_content('<main><p id="target" style="color:white;background:#fffbf2">'
                     'Insufficient contrast in a confirmed solid pair</p></main>')
    conn = init_db(tmp_path / "contrast.db")
    try:
        scan = create_scan(conn, ["https://fixture.example"], {}, str(tmp_path))
        page_id = create_page(conn, scan, "https://fixture.example")
        axe = run_axe(page, conn, page_id)
        assert any(row["rule_id"] == "color-contrast" and row["result"] == "FAIL" for row in axe)
        contextual = check_contextual_contrast(page, conn, page_id)
        assert not any(row["result"] == "FAIL" for row in contextual)
        count = conn.execute(
            "SELECT COUNT(*) FROM findings WHERE rule_id='color-contrast'").fetchone()[0]
        assert count > 0
    finally:
        conn.close()


def test_parent_without_independent_text_does_not_duplicate_nested_contrast(page):
    page.set_content('<div id="wrapper" style="color:#aaa;background:white">'
                     '<span id="inner">Only one painted text source</span></div>')
    rows = check_contextual_contrast(page)
    reviews = [row for row in rows if row["result"] == "NEEDS_REVIEW"]
    assert len(reviews) == 1 and reviews[0]["selector"] == "#inner"
    assert reviews[0]["detail"]["contrast_ratio"] < 4.5
    assert reviews[0]["detail"]["fix_eligible"] is False


def test_images_of_text_collapses_an_empty_role_image_wrapper(page):
    import io

    from PIL import Image

    from a11y_audit.checks.semantic import check_images_of_text

    buffer = io.BytesIO()
    Image.new("RGB", (100, 100), "blue").save(buffer, format="PNG")
    encoded = base64.b64encode(buffer.getvalue()).decode()
    page.set_content('<div id="wrapper" role="img" style="width:100px;height:100px">'
                     f'<img id="inner" alt="Chart" src="data:image/png;base64,{encoded}"></div>')
    rows = check_images_of_text(page)
    targets = [row["selector"] for row in rows if row["result"] == "NEEDS_REVIEW"]
    assert targets == ["#inner"]


def test_ambiguous_duplicate_image_id_cannot_select_first_asset(page):
    import io

    from PIL import Image

    from a11y_audit.evidence.image import capture_element_pixels

    assets = []
    for colour in ("red", "blue"):
        buffer = io.BytesIO()
        Image.new("RGB", (100, 100), colour).save(buffer, format="PNG")
        assets.append("data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode())
    page.set_content(f'<img id="logo" alt="First" src="{assets[0]}">'
                     f'<img id="logo" alt="Second" src="{assets[1]}">')
    # Production image checks currently synthesize #id for both duplicate IDs.
    # The second candidate's source must never acquire the first image's pixels.
    result = capture_element_pixels(page, "#logo", src=assets[1])
    assert result.pixels_captured is False
    assert result.crop_b64 is None
    assert "2" in result.failure_reason and "exactly one" in result.failure_reason


def test_axe_aliases_use_same_unique_node_and_preserve_first_verdict(page):
    import json

    from a11y_audit.checks.contrast import _axe_verdicts

    page.set_content('<p id="target" class="named">Target</p><p id="other">Other</p>'
                     '<span class="duplicate">One</span><span class="duplicate">Two</span>')

    class Connection:
        def execute(self, *args):
            return self

        def fetchall(self):
            return [
                {"result": "PASS", "detail": json.dumps({"nodes": [{"target": ["p.named"]}]})},
                {"result": "FAIL", "detail": json.dumps({"nodes": [
                    {"target": ["#target"]}, {"target": ["#other"]},
                    {"target": [".duplicate"]}, {"target": ["["]},
                    {"target": [["iframe", "#target"]]},
                ]})},
            ]

    selectors = ["#target", "p.named", "#other", ".duplicate", "[", "#missing"]
    assert _axe_verdicts(Connection(), 1, page, selectors) == {
        "#target": "PASS", "p.named": "PASS", "#other": "FAIL"}


def test_fifty_axe_candidates_use_two_browser_evaluations(page, tmp_path, monkeypatch):
    from a11y_audit.checks.axe_runner import run_axe
    from a11y_audit.db.models import init_db
    from a11y_audit.db.repo import create_page, create_scan

    page.set_viewport_size({"width": 800, "height": 2200})
    page.set_content('<body style="color:black;background:white">' + ''.join(
        f'<p id="text-{index}">Visible text {index}</p>' for index in range(50)) + '</body>')
    conn = init_db(tmp_path / "fifty.db")
    try:
        scan = create_scan(conn, ["https://fixture.example"], {}, str(tmp_path))
        page_id = create_page(conn, scan, "https://fixture.example")
        run_axe(page, conn, page_id)
        original = page.evaluate
        calls = []

        def observed(script, arg=None):
            calls.append(arg)
            return original(script, arg)

        monkeypatch.setattr(page, "evaluate", observed)
        rows = check_contextual_contrast(page, conn, page_id)
        assert all(row["result"] == "PASS" for row in rows)
        assert len(calls) == 2
        assert calls[0] is None
        assert len(calls[1]["candidates"]) == 50
    finally:
        conn.close()


@pytest.fixture()
def measurement_observation(page, tmp_path):
    import json

    from a11y_audit.crawler.execution import url_identity
    from a11y_audit.db.models import init_db
    from a11y_audit.db.repo import add_evidence, create_page, create_scan

    page.set_content('<h2 id="target" style="color:white;width:300px;height:60px;'
                     'background:linear-gradient(black,black)">Measured background</h2>')
    conn = init_db(tmp_path / "measurements.db")
    scan = create_scan(conn, ["https://fixture.example"], {}, str(tmp_path))
    page_id = create_page(conn, scan, "https://fixture.example")
    add_evidence(conn, "page_execution", page_id=page_id, content=json.dumps({
        "accepted_final_url_hash": url_identity(page.url),
        "accepted_document_epoch": page.evaluate("() => performance.timeOrigin"),
    }))
    yield conn, scan, page_id
    conn.close()


def test_contrast_measurement_keeps_real_pixels_in_memory_with_exact_association(
    page, measurement_observation, monkeypatch,
):
    import hashlib
    import io
    import json
    from functools import wraps
    from inspect import signature

    from PIL import Image
    from playwright.sync_api import Locator

    from a11y_audit.crawler.execution import url_identity
    from a11y_audit.evidence.screenshot_ledger import load_capture_accounting

    conn, scan, page_id = measurement_observation
    original = page.locator("#target").evaluate("el => el.outerHTML")
    real_screenshot = Locator.screenshot
    observed_frames = []

    @wraps(real_screenshot)
    def observe_screenshot(locator, *args, **kwargs):
        data = real_screenshot(locator, *args, **kwargs)
        observed_frames.append((locator, data))
        return data

    assert signature(observe_screenshot) == signature(real_screenshot)
    monkeypatch.setattr(Locator, "screenshot", observe_screenshot)
    rows = check_contextual_contrast(page, conn, page_id)
    measured = rows[0]["detail"]["sampled_luminance_range"]
    assert measured["status"] == "sampled"
    assert measured["sample_count"] > 0 and measured["min"] == 0
    totals = load_capture_accounting(conn, scan)
    assert totals["reconciles"] and totals["attempted"] == totals["captured"] == 1
    assert totals["failed_attempts"] == totals["not_attempted"] == 0
    assert totals["record_count"] == 1
    capture = totals["records"][0]
    assert capture["purpose"] == "contrast_measurement" and capture["selector"] == "#target"
    assert capture["scan_id"] == scan and capture["page_id"] == page_id
    assert capture["status"] == "CAPTURED" and capture["attempted"] is True
    assert measured["capture_attempt_id"] is not None
    attempt_row = conn.execute("SELECT * FROM evidence WHERE id=?",
                               (measured["capture_attempt_id"],)).fetchone()
    assert attempt_row is not None and attempt_row["evidence_type"] == "capture_attempt"
    assert attempt_row["page_id"] == page_id and attempt_row["file_path"] is None
    assert json.loads(attempt_row["content"]) == capture
    accepted = json.loads(conn.execute(
        "SELECT content FROM evidence WHERE page_id=? AND evidence_type='page_execution'",
        (page_id,),
    ).fetchone()[0])
    assert capture["observed_url_hash"] == accepted["accepted_final_url_hash"]
    assert capture["observed_url_hash"] == url_identity(page.url)

    assert len(observed_frames) == 1
    actual_locator, data = observed_frames[0]
    assert actual_locator.count() == 1
    assert actual_locator.evaluate("el => el === document.querySelector('#target')")
    assert isinstance(data, bytes) and data
    assert hashlib.sha256(data).hexdigest() == capture["sha256"]
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "PNG"
        image.verify()
    assert capture["retention"] == "MEMORY_ONLY"
    assert "inline_evidence_id" not in capture and capture["artifact_path"] is None
    assert conn.execute(
        "SELECT COUNT(*) FROM evidence WHERE evidence_type='screenshot_frame'",
    ).fetchone()[0] == 0
    encoded_pixels = base64.b64encode(data).decode("ascii")
    assert all(encoded_pixels not in str(row[0] or "")
               for row in conn.execute("SELECT content FROM evidence"))
    assert page.locator("#target").evaluate("el => el.outerHTML") == original


def test_failed_contrast_measurement_is_a_failed_real_attempt_without_pixels(
    page, measurement_observation, monkeypatch,
):
    from playwright.sync_api import Locator

    from a11y_audit.evidence.screenshot_ledger import load_capture_accounting

    def unavailable(*args, **kwargs):
        raise TimeoutError("deterministic measurement capture timeout")

    monkeypatch.setattr(Locator, "screenshot", unavailable)
    conn, scan, page_id = measurement_observation
    rows = check_contextual_contrast(page, conn, page_id)
    assert rows[0]["detail"]["sampled_luminance_range"]["status"] == "unavailable"
    totals = load_capture_accounting(conn, scan)
    assert totals["reconciles"] and totals["attempted"] == totals["failed_attempts"] == 1
    assert totals["captured"] == 0
    assert totals["records"][0]["status"] == "TIMED_OUT"
    assert "timeout" in totals["records"][0]["reason"]
    inline = conn.execute(
        "SELECT 1 FROM evidence WHERE evidence_type='screenshot_frame'").fetchone()
    assert inline is None


@pytest.mark.parametrize("when", ["before", "during"])
def test_changed_audit_document_cannot_return_measured_pixels(
    page, measurement_observation, monkeypatch, when,
):
    from playwright.sync_api import Locator

    from a11y_audit.checks.contrast import _pixel_range
    from a11y_audit.evidence.screenshot_ledger import load_capture_accounting

    replacement = "data:text/html,<h2 id=target>Different audit document</h2>"
    if when == "before":
        page.goto(replacement)
    else:
        original = Locator.screenshot

        def change_document(locator, *args, **kwargs):
            data = original(locator, *args, **kwargs)
            page.goto(replacement)
            return data

        monkeypatch.setattr(Locator, "screenshot", change_document)
    conn, scan, page_id = measurement_observation
    result = _pixel_range(page, "#target", "white", conn=conn, page_id=page_id)
    assert result["status"] == "unavailable" and "changed" in result["reason"].lower()
    totals = load_capture_accounting(conn, scan)
    assert totals["reconciles"] and totals["captured"] == 0
    assert totals["attempted"] == (1 if when == "during" else 0)
    assert totals["not_attempted"] == (0 if when == "during" else 1)
    assert totals["records"][0]["status"] == ("FAILED" if when == "during" else "SKIPPED")


def test_failed_visible_target_crop_reports_actual_io_failures(page, monkeypatch):
    from playwright.sync_api import Locator

    from a11y_audit.evidence.capture import require_target_capture

    page.set_content(
        '<main><div id="capture-target" style="position:absolute;left:80px;top:80px;'
        'width:120px;height:80px;background:#ddd">Visible target</div></main>'
    )
    locator = page.locator("#capture-target")
    assert require_target_capture(locator)["usable"] is True
    original_html = locator.evaluate("el => el.outerHTML")
    metadata = {}
    observations = []
    page_failure = (
        "controlled page screenshot I/O failure " + "x" * 260
        + "\nCall log:\n  data:image/png;base64," + "A" * 128
    )
    locator_failure = (
        "controlled locator screenshot I/O failure"
        "\nCall log:\n  controlled locator screenshot details"
    )

    def fail_page_screenshot(*args, **kwargs):
        raise RuntimeError(page_failure)

    def fail_locator_screenshot(_locator, *args, **kwargs):
        raise OSError(locator_failure)

    monkeypatch.setattr(page, "screenshot", fail_page_screenshot)
    monkeypatch.setattr(Locator, "screenshot", fail_locator_screenshot)
    crop = capture_padded_screenshot_b64(
        page, "#capture-target", padding=0, capture_metadata=metadata,
        capture_observer=lambda *observation: observations.append(observation),
    )

    assert crop is None
    assert metadata["status"] == "unavailable"
    assert metadata["usable"] is False
    assert metadata["capture_failures"] == [
        {"strategy": "padded_viewport_clip", "exception_type": "RuntimeError",
         "reason": page_failure},
        {"strategy": "locator_screenshot", "exception_type": "OSError",
         "reason": locator_failure},
    ]
    summaries = metadata["reason"].split("; ")
    assert len(summaries) == 2
    assert summaries[0].startswith(
        "Padded target screenshot: RuntimeError: controlled page screenshot I/O failure "
    )
    assert summaries[0].endswith("...")
    assert all(len(summary) <= 240 for summary in summaries)
    assert summaries[1] == (
        "Target screenshot: OSError: controlled locator screenshot I/O failure"
    )
    assert "Call log:" not in metadata["reason"]
    assert "data:image/png;base64," not in metadata["reason"]
    assert "\n" not in metadata["reason"]
    assert "Target is visible at all sampled hit-test points" not in metadata["reason"]
    assert observations == [
        ("padded_viewport_clip", "FAILED", True, f"RuntimeError: {page_failure}", None),
        ("locator_screenshot", "FAILED", True, f"OSError: {locator_failure}", None),
    ]
    assert require_target_capture(locator)["usable"] is True
    assert locator.evaluate("el => el.outerHTML") == original_html
