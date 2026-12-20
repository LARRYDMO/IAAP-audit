"""Target-bound captures and report proposals must retain actual observed facts."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import re
from html import unescape
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _enrich_report_occurrences, _load_evidence
from a11y_audit.report.catalogue import resolve_finding_fix
from a11y_audit.report.readable import select_print_images


def _png() -> bytes:
    image = Image.new("RGB", (80, 60), "white")
    ImageDraw.Draw(image).rectangle((12, 12, 40, 40), fill="#4c566a")
    data = io.BytesIO()
    image.save(data, format="PNG")
    return data.getvalue()


def test_print_images_choose_context_and_close_up_with_raw_context_fallback():
    images = [{"kind": kind, "url": kind} for kind in (
        "viewport_highlight_screenshot", "viewport_screenshot", "element_screenshot",
        "screenshot_crop",
    )]
    selected = select_print_images(images)
    assert [image["kind"] for image in selected] == [
        "viewport_highlight_screenshot", "element_screenshot",
    ]
    fallback = select_print_images(images[1:])
    assert [image["kind"] for image in fallback] == ["viewport_screenshot", "element_screenshot"]
    assert len(images) == 4  # Full inventory is retained independently of print selection.
    focus = select_print_images(
        images + [{"kind": "focused_state_screenshot", "url": "focused"}], "focus-visible",
    )
    assert [image["kind"] for image in focus] == [
        "viewport_highlight_screenshot", "focused_state_screenshot",
    ]


@pytest.mark.parametrize("mode", ["single", "multiple", "legacy"])
def test_printed_card_keeps_each_target_patch_once_and_legacy_fallback(mode):
    """Count visible code blocks within a card, independent of any JSON export."""
    from jinja2 import Environment

    source = (Path(__file__).parents[1] / "src/a11y_audit/report/templates/report_readable.html"
              ).read_text(encoding="utf-8")
    macro = source[source.index("{% macro image_caption(f, location, image) %}"):
                   source.index("{% macro review_task(item) %}")]
    patch = '<label for="email">Email</label><input id="email">'
    second_patch = '<label for="phone">Phone</label><input id="phone">'
    locations = [] if mode == "legacy" else [{
        "selector": "#email", "source_change": patch, "images": [], "print_images": [],
    }]
    if mode == "multiple":
        locations.append({"selector": "#phone", "source_change": second_patch,
                          "images": [], "print_images": []})
    finding = {
        "root_cause_id": "A11Y-label", "title": "Field label missing", "rule_id": "label",
        "priority": "P3", "severity": "LOW", "occurrence_count": len(locations) or 1,
        "in_scope": True, "selector": "#email", "description": "A field has no label",
        "after_code": patch, "fix": {"specific": "Add a field label", "after": patch},
        "rubric_factors": {}, "ai_distribution": {}, "occurrences": [],
    }
    rendered = Environment(autoescape=True).from_string(
        macro + "{{ finding_card(f) }}",
    ).render(f=finding, readable_report={
        "action_guides": {} if mode == "legacy" else {
            finding["root_cause_id"]: {"locations": locations}},
        "targets": {}, "locations": {},
    })
    visible_code = [unescape(code) for code in re.findall(
        r"<pre><code>(.*?)</code></pre>", rendered, re.S,
    )]
    assert visible_code.count(patch) == 1
    assert ("Suggested Accessible Implementation" in rendered) == (mode == "legacy")
    for location in locations:
        own_section = next(section for section in re.findall(
            r'<section class="target-evidence".*?</section>', rendered, re.S,
        ) if location["selector"] in section)
        own_code = [unescape(code) for code in re.findall(
            r"<pre><code>(.*?)</code></pre>", own_section, re.S,
        )]
        assert own_code == [location["source_change"]]


@pytest.mark.parametrize("mode", ["single", "single-empty", "legacy", "multiple"])
def test_printed_card_displays_actual_single_target_guidance_and_preserves_fallbacks(mode):
    """The printed card must expose shared rule guidance, not hide it in JSON."""
    from jinja2 import Environment

    from a11y_audit.report.readable import readable_report_sections

    selectors = ["#contact-email", "#contact-phone"] if mode == "multiple" else ["#contact-email"]
    finding = {
        "root_cause_id": "A11Y-label", "title": "Field label missing", "rule_id": "label",
        "wcag_criterion": "3.3.2", "priority": "P3", "severity": "LOW",
        "occurrence_count": len(selectors), "in_scope": True, "selector": selectors[0],
        "description": "A recorded field has no accessible label", "after_code": "",
        "fix": {"specific": "No element-specific fix generated; follow general criterion guidance.",
                "general": "Legacy general criterion guidance.", "after": "",
                "done_when": "The matching label check passes for each recorded target."},
        "reproduction_steps": "Inspect the recorded field and confirm its missing accessible name.",
        "rubric_factors": {}, "ai_distribution": {}, "occurrences": [
            {"page_id": 1, "page_url": "https://public.example/", "selector": selector,
             "rule_id": "label", "html": f'<input id="{selector[1:]}" name="{selector[1:]}">',
             "detail": {"selector": selector, "observed_condition": "Accessible label missing"}}
            for selector in selectors
        ],
    }
    sections = readable_report_sections([], [finding])
    guide = sections["action_guides"][finding["root_cause_id"]]
    assert all(location["repair_steps"] and location["verification_steps"]
               for location in guide["locations"])
    if mode in {"single-empty", "legacy"}:
        guide["repair_steps"], guide["verification_steps"] = [], []
        if mode == "legacy":
            guide["locations"] = []
    source = (Path(__file__).parents[1] / "src/a11y_audit/report/templates/report_readable.html"
              ).read_text(encoding="utf-8")
    macro = source[source.index("{% macro image_caption(f, location, image) %}"):
                   source.index("{% macro review_task(item) %}")]
    rendered = Environment(autoescape=True).from_string(
        macro + "{{ finding_card(f) }}",
    ).render(f=finding, readable_report=sections)

    def visible_text(markup):
        return " ".join(unescape(re.sub(r"<[^>]*>", "", markup)).split())

    def paragraphs(class_name):
        section = re.search(rf'<div class="{class_name}">(.*?)</div>', rendered, re.S)
        return [visible_text(value) for value in re.findall(r"<p>(.*?)</p>", section[1], re.S)] \
            if section else []

    if mode == "single":
        assert paragraphs("repair-steps") == guide["repair_steps"]
        assert paragraphs("verification-steps") == guide["verification_steps"]
        assert finding["fix"]["specific"] not in rendered
        assert finding["fix"]["general"] not in rendered
        assert "Target repair:" not in rendered and "Target verification:" not in rendered
    else:
        assert not paragraphs("repair-steps") and not paragraphs("verification-steps")
        assert finding["fix"]["specific"] in rendered
        assert finding["fix"]["general"] in rendered
    # The concise outcome and distinct reproduction context still aid a retest.
    assert rendered.count(finding["fix"]["done_when"]) == 1
    assert rendered.count(finding["reproduction_steps"]) == 1
    if mode == "multiple":
        panels = re.findall(r'<section class="target-evidence".*?</section>', rendered, re.S)
        for panel, location in zip(panels, guide["locations"], strict=True):
            text = visible_text(panel)
            assert location["selector"] in text
            assert all(step in text for step in location["repair_steps"])
            assert all(step in text for step in location["verification_steps"])


def test_capture_inventory_expands_only_scoped_same_page_occurrences(tmp_path):
    from a11y_audit.decision.occurrences import record_finding_occurrences
    from a11y_audit.evidence.capture import _capture_targets

    first_html = '<button id="first">First</button>'
    second_html = '<button id="second">Second</button>'
    with init_db(tmp_path / "expanded.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        other = repo.create_page(conn, scan, "https://public.example/other")
        check = repo.add_check_result(
            conn, page_id=page, rule_id="focus-visible", criterion="2.4.7", result="FAIL",
            detail=json.dumps({
                "selector": "#first", "html": first_html, "focus_occurrences": [
                    {"selector": "#first", "html": first_html,
                     "observed_condition": "First target focus indicator missing"},
                    {"selector": "#second", "html": second_html,
                     "observed_condition": "Second target focus indicator missing"},
                    {"selector": "#unscoped"},
                ],
            }),
        )
        finding = repo.add_finding(
            conn, fingerprint="focus", title="Missing focus", rule_id="focus-visible",
            selector="#first", check_result_id=check,
        )
        record_finding_occurrences(
            conn, finding, check_result_id=check, selector="#first", html=first_html,
            detail=json.loads(conn.execute(
                "SELECT detail FROM check_results WHERE id=?", (check,),
            ).fetchone()[0]),
        )
        record_finding_occurrences(
            conn, finding, page_id=other, page_url="https://public.example/other",
            selector="#foreign", html='<button id="foreign">Foreign</button>',
            detail={"selector": "#foreign"},
        )
        targets = _capture_targets(conn, page, [{
            "finding_id": finding, "selector": "#first", "html": first_html,
        }])
        assert {target["selector"] for target in targets} == {"#first", "#second"}
        second = next(target for target in targets if target["selector"] == "#second")
        assert second["html"] == second_html


def test_report_retains_context_crop_and_own_execution_without_borrowed_pixels(tmp_path):
    """Same-root siblings keep distinct screenshots and packet qualifications."""
    with init_db(tmp_path / "evidence.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        checks = [
            repo.add_check_result(conn, page_id=page, rule_id="color-contrast", result="FAIL",
                                  criterion="1.4.3", detail=json.dumps({
                                      "selector": selector, "packet_marker": selector,
                                      "fix_eligible": eligible,
                                  }))
            for selector, eligible in [("#first", True), ("#second", False)]
        ]
        finding = repo.add_finding(conn, fingerprint="contrast", title="Contrast issue",
                                   check_result_id=checks[0], rule_id="color-contrast")
        image_ids = []
        image_bytes = _png()
        for kind in ["element_screenshot", "viewport_screenshot", "viewport_highlight_screenshot"]:
            image_ids.append(repo.add_evidence(
                conn, evidence_type=kind, page_id=page, finding_id=finding,
                content="data:image/png;base64," + base64.b64encode(image_bytes).decode(),
                sha256=hashlib.sha256(image_bytes).hexdigest(),
            ))
        repo.add_evidence(conn, evidence_type="screenshot_target_metadata", page_id=page,
                          finding_id=finding, content=json.dumps({
                              "selector": "#first", "images": [{"evidence_id": image_ids[0]}],
                              "target_bounds": {"x": 12, "y": 12, "width": 28, "height": 28},
                          }))
        evidence, total = _load_evidence(conn, finding, scan, str(tmp_path))
        assert total == 4 and sum(bool(entry.get("data_uri")) for entry in evidence) == 3
        raw = [dict(row) for row in conn.execute(
            "SELECT * FROM evidence WHERE finding_id=?", (finding,),
        )]
        item = {"all_evidence": raw, "occurrences": [
            {"check_result_id": checks[0], "page_id": page, "rule_id": "color-contrast",
             "selector": "#first", "detail": {"original": "first"},
             "evidence": [raw[0], raw[1], raw[2]]},
            {"check_result_id": checks[1], "page_id": page, "rule_id": "color-contrast",
             "selector": "#second", "detail": {"original": "second"}, "evidence": []},
            {"check_result_id": checks[0], "page_id": page, "rule_id": "color-contrast",
             "selector": "#different", "detail": {"original": "different"}, "evidence": []},
        ]}
        original_rows = [dict(row) for row in conn.execute("SELECT * FROM check_results")]
        _enrich_report_occurrences(conn, item, evidence)
        first, second, unrelated = item["occurrences"]
        assert first["detail"] == {"original": "first", "selector": "#first",
                                    "packet_marker": "#first", "fix_eligible": True}
        assert second["detail"]["packet_marker"] == "#second"
        assert not second["detail"]["fix_eligible"]
        assert unrelated["detail"] == {"original": "different"}
        assert len(first["screenshots"]) == 3 and not second["screenshots"]
        assert first["screenshots"][0]["metadata"]["selector"] == "#first"
        assert [dict(row) for row in conn.execute("SELECT * FROM check_results")] == original_rows


def test_catalogue_never_invents_an_exact_colour_from_prose_or_stale_code():
    finding = {
        "rule_id": "color-contrast", "selector": "#text", "wcag_criterion": "1.4.3",
        "description": "text (#aaaaaa), background (#ffffff), ratio 2.32:1",
        "after_code": "#text { color: #000000; }", "before_code": '<p id="text">Text</p>',
        "detail": {"suggested_fg": "#123456", "new_color": "#123456"},
    }
    fix = resolve_finding_fix(finding)
    assert fix["after"] == ""
    assert "cannot be calculated" in fix["specific"]
    assert "#1f2937" not in fix["specific"] and "#123456" not in fix["specific"]


def test_catalogue_aaa_threshold_and_unknown_image_surface_do_not_invent_repairs():
    enhanced = resolve_finding_fix({
        "rule_id": "color-contrast-enhanced", "selector": "#text", "wcag_criterion": "1.4.6",
    })
    assert "AAA" in enhanced["title"]
    assert "7:1" in enhanced["general"] and "4.5:1" in enhanced["general"]
    assert "3:1" not in enhanced["general"] and enhanced["after"] == ""
    image = resolve_finding_fix({
        "rule_id": "contextual-contrast", "selector": "#hero", "wcag_criterion": "1.4.3",
        "detail": {"background_kind": "IMAGE"},
    })
    assert image["after"] == ""
    assert "No exact overlay colour or opacity" in image["specific"]
    assert "0.55" not in image["specific"] and "#ffffff" not in image["specific"]


def test_printable_guide_keeps_each_target_colour_and_unavailable_pixels(tmp_path):
    """A grouped report must not replace two measured colours with one generic fix."""
    from a11y_audit.checks._common import persist_result
    from a11y_audit.remediation.colors import contrast_color_proposal
    from a11y_audit.report.builder import render_report_html

    with init_db(tmp_path / "printable.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {"wcag_level": "AAA"},
                                str(tmp_path))
        page_id = repo.create_page(conn, scan, "https://public.example/")
        expected = []
        for selector, foreground, large in [("#normal", "#999999", False),
                                            ("#large", "#aaaaaa", True)]:
            detail = {
                "selector": selector, "html": f'<p id="{selector[1:]}">Recorded text</p>',
                "selector_match_count": 1, "visible": True, "fix_eligible": True,
                "background_kind": "SOLID", "fg_color": foreground, "bg_color": "#ffffff",
                "is_large_text": large, "required_ratio": 4.5 if large else 7.0,
                "hit_test": {"sampled": 9, "blocked": 0, "outside_viewport": 0},
                "screenshot_capture": {}, "description": f"Recorded contrast at {selector}",
            }
            expected.append(contrast_color_proposal("color-contrast-enhanced", selector, detail))
            persist_result(conn, page_id, rule_id="color-contrast-enhanced", result="FAIL",
                           criterion="1.4.6", selector=selector, dom_snippet=detail["html"],
                           detail=detail)
        rendered = render_report_html(conn, scan)
        assert rendered.count('class="target-evidence"') == 2
        assert "Current</th><th>Required</th><th>Proposed" in rendered
        for selector, proposal in zip(["#normal", "#large"], expected, strict=True):
            assert proposal is not None
            assert selector in rendered and proposal["proposed_foreground"] in rendered
            assert proposal["current_foreground"] in rendered
            displayed = math.floor(proposal["observed_ratio"] * 1000) / 1000
            assert f"{displayed:.3f}:1" in rendered
            assert "Source not changed" in rendered
        assert "Screenshot unavailable:" in rendered
        assert "No screenshot is associated with this recorded occurrence." in rendered
        assert "no pixel location is inferred" in rendered
        assert "86 success criteria" in rendered


@pytest.mark.parametrize("below_fold", [False, True])
def test_new_capture_keeps_original_view_and_binds_exact_occurrence(tmp_path, below_fold):
    """A real browser capture gives context/crop and a border without recolouring text."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks._common import persist_result
    from a11y_audit.evidence.capture import capture_page

    with init_db(tmp_path / "capture.db") as conn, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 800, "height": 600})
            page.route("https://public.example/**", lambda route: route.fulfill(
                body=('<div style="height:1500px" aria-hidden="true"></div>' if below_fold else '')
                     + '<main><h1>Account</h1><p id="text" style="margin:40px;width:220px;'
                     'height:80px;background:#eee;color:#aaa">Recorded text</p></main>',
                content_type="text/html",
            ))
            page.goto("https://public.example/")
            scan = repo.create_scan(conn, [page.url], {}, str(tmp_path))
            page_id = repo.create_page(conn, scan, page.url)
            persisted = persist_result(
                conn, page_id, rule_id="color-contrast", result="FAIL", criterion="1.4.3",
                selector="#text", dom_snippet='<p id="text">Recorded text</p>',
                detail={"selector": "#text", "description": "Measured low contrast"},
            )
            capture_page(page, tmp_path / "captures", scan, page_id, conn,
                         flagged_elements=[{
                             "selector": "#text", "finding_id": persisted["finding_id"],
                         }],
                         include_page_artifacts=False, redact_evidence=False)
            rows = [dict(row) for row in conn.execute("SELECT * FROM evidence ORDER BY id")]
            images = {row["evidence_type"]: row for row in rows if row["evidence_type"] in {
                "element_screenshot", "viewport_screenshot", "viewport_highlight_screenshot",
            }}
            assert len(images) == 3
            metadata = json.loads(next(row["content"] for row in rows
                                       if row["evidence_type"] == "screenshot_target_metadata"))
            assert metadata["selector"] == "#text" and metadata["page_url"] == page.url
            assert metadata["coordinate_space"] == "viewport CSS pixels"
            assert metadata["viewport"] == {"width": 800, "height": 600}
            if below_fold:
                assert metadata["scroll"]["y"] > 0
            bound_ids = json.loads(conn.execute(
                "SELECT evidence_ids FROM finding_occurrences WHERE finding_id=?",
                (persisted["finding_id"],),
            ).fetchone()[0])
            assert all(row["id"] in bound_ids for row in images.values())
            raw = Image.open(images["viewport_screenshot"]["file_path"])
            marked = Image.open(images["viewport_highlight_screenshot"]["file_path"])
            box = metadata["target_bounds"]
            point = (int(box["x"] + 100), int(box["y"] + 50))
            assert raw.getpixel(point) == marked.getpixel(point)
            assert raw.tobytes() != marked.tobytes()
            assert page.locator("#__a11y_highlight__").count() == 0
        finally:
            browser.close()


@pytest.mark.parametrize("mutation", ["replace", "move"])
def test_context_capture_mutation_cannot_publish_or_bind_target_images(tmp_path, mutation):
    """A node replacement or moving box between context frames invalidates the pair."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks._common import persist_result
    from a11y_audit.evidence.capture import capture_page

    with init_db(tmp_path / "mutating.db") as conn, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 800, "height": 600})
            page.route("https://public.example/**", lambda route: route.fulfill(
                body='<main><h1>Account</h1><p id="text" style="margin:40px;width:220px;'
                     'height:80px;background:#eee;color:#aaa">Recorded text</p></main>',
                content_type="text/html",
            ))
            page.goto("https://public.example/")
            scan = repo.create_scan(conn, [page.url], {}, str(tmp_path))
            page_id = repo.create_page(conn, scan, page.url)
            persisted = persist_result(
                conn, page_id, rule_id="color-contrast", result="FAIL", criterion="1.4.3",
                selector="#text", dom_snippet='<p id="text">Recorded text</p>',
                detail={"selector": "#text", "description": "Measured low contrast"},
            )
            before_ids = conn.execute("SELECT evidence_ids FROM finding_occurrences").fetchone()[0]
            original_screenshot = page.screenshot
            mutated = False

            def mutate_after_raw_capture(**kwargs):
                nonlocal mutated
                data = original_screenshot(**kwargs)
                if kwargs.get("full_page") is False and not mutated:
                    mutated = True
                    page.locator("#text").evaluate(
                        "el => el.replaceWith(el.cloneNode(true))" if mutation == "replace"
                        else "el => el.style.transform = 'translateX(40px)'"
                    )
                return data

            page.screenshot = mutate_after_raw_capture
            capture_page(page, tmp_path / "captures", scan, page_id, conn,
                         flagged_elements=[{
                             "selector": "#text", "finding_id": persisted["finding_id"],
                         }], include_page_artifacts=False, redact_evidence=False)
            assert mutated
            assert conn.execute(
                "SELECT count(*) FROM evidence WHERE evidence_type IN "
                "('element_screenshot','viewport_screenshot','viewport_highlight_screenshot')"
            ).fetchone()[0] == 0
            after_ids = conn.execute("SELECT evidence_ids FROM finding_occurrences").fetchone()[0]
            assert after_ids == before_ids
            unavailable = json.loads(conn.execute(
                "SELECT content FROM evidence WHERE evidence_type='element_capture_unavailable'"
            ).fetchone()[0])
            assert not unavailable["usable"]
            assert unavailable["reason_code"] in {"target_state_changed", "target_geometry_changed"}
            assert page.locator("#__a11y_highlight__").count() == 0
        finally:
            browser.close()


def test_duplicate_axe_nodes_and_later_custom_targets_get_owned_context_once(tmp_path):
    """Real multi-criterion axe observations and a later semantic check keep images."""
    from playwright.sync_api import sync_playwright

    from a11y_audit.checks.axe_runner import run_axe
    from a11y_audit.checks.semantic import check_link_button_clarity
    from a11y_audit.evidence.capture import capture_missing_finding_targets, capture_page

    with init_db(tmp_path / "postchecks.db") as conn, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 800, "height": 600})
            page.route("https://public.example/**", lambda route: route.fulfill(
                body='<!doctype html><html lang="en"><title>Account</title><main>'
                     '<h1>Account</h1><input id="contact-email" style="width:200px;height:40px">'
                     '<a id="empty-link" href="/help" '
                     'style="display:inline-block;width:80px;height:32px"></a>'
                     '<a id="generic-purpose" href="/details">Click here</a></main></html>',
                content_type="text/html",
            ))
            page.goto("https://public.example/")
            scan = repo.create_scan(conn, [page.url], {}, str(tmp_path))
            page_id = repo.create_page(conn, scan, page.url)
            axe = run_axe(page, conn, page_id)
            targets = [item for item in axe if item["rule_id"] in {"label", "link-name"}
                       and item["selector"]]
            assert {item["selector"] for item in targets} == {"#contact-email", "#empty-link"}
            input_html = page.locator("#contact-email").evaluate("el => el.outerHTML")
            capture_page(page, tmp_path / "captures", scan, page_id, conn,
                         flagged_elements=targets, include_page_artifacts=False,
                         redact_evidence=False)
            assert page.locator("#contact-email").evaluate("el => el.outerHTML") == input_html
            for selector in ("#contact-email", "#empty-link"):
                occurrences = conn.execute(
                    "SELECT * FROM finding_occurrences WHERE page_id=? AND selector=?",
                    (page_id, selector),
                ).fetchall()
                assert len(occurrences) >= 2  # Axe maps the same node to several criteria.
                for occurrence in occurrences:
                    ids = json.loads(occurrence["evidence_ids"])
                    kinds = {row[0] for row in conn.execute(
                        "SELECT evidence_type FROM evidence WHERE id IN ("
                        + ",".join("?" for _ in ids) + ")", ids,
                    )}
                    assert {"element_screenshot", "viewport_screenshot",
                            "viewport_highlight_screenshot", "screenshot_target_metadata"} <= kinds
            custom = check_link_button_clarity(page, conn, page_id)
            own = next(item for item in custom if item.get("selector") == "#generic-purpose")
            assert own["finding_id"] is not None
            capture_missing_finding_targets(
                page, tmp_path / "captures", scan, page_id, conn, redact_evidence=False,
            )
            target_metadata = conn.execute(
                "SELECT content FROM evidence WHERE finding_id=? "
                "AND evidence_type='screenshot_target_metadata'", (own["finding_id"],),
            ).fetchone()
            metadata = json.loads(target_metadata[0])
            assert metadata["selector"] == "#generic-purpose"
            own_ids = json.loads(conn.execute(
                "SELECT evidence_ids FROM finding_occurrences WHERE finding_id=?",
                (own["finding_id"],),
            ).fetchone()[0])
            assert {image["evidence_id"] for image in metadata["images"]} <= set(own_ids)
            # Previously attempted finding/selector pairs are not captured again.
            for item in targets:
                assert conn.execute(
                    "SELECT count(*) FROM evidence WHERE finding_id=? "
                    "AND evidence_type='element_snippet' AND content=?",
                    (item["finding_id"], item["selector"]),
                ).fetchone()[0] == 1
            count = conn.execute("SELECT count(*) FROM evidence").fetchone()[0]
            capture_missing_finding_targets(
                page, tmp_path / "captures", scan, page_id, conn, redact_evidence=False,
            )
            assert conn.execute("SELECT count(*) FROM evidence").fetchone()[0] == count
        finally:
            browser.close()


def test_later_capture_does_not_merge_ambiguous_observations_or_sibling(tmp_path):
    from playwright.sync_api import sync_playwright

    from a11y_audit.decision.occurrences import record_finding_occurrences
    from a11y_audit.evidence.capture import capture_page

    with init_db(tmp_path / "ambiguous.db") as conn, sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 800, "height": 600})
            page.route("https://public.example/**", lambda route: route.fulfill(
                body='<button class="target">Target</button><button id="sibling">Sibling</button>',
                content_type="text/html",
            ))
            page.goto("https://public.example/")
            scan = repo.create_scan(conn, [page.url], {}, str(tmp_path))
            page_id = repo.create_page(conn, scan, page.url)
            checks = [repo.add_check_result(conn, page_id=page_id, rule_id="label",
                                           criterion="3.3.2", result="FAIL") for _ in range(2)]
            finding = repo.add_finding(
                conn, fingerprint="ambiguous", title="Label", rule_id="label",
                check_result_id=checks[0], selector=".target",
            )
            record_finding_occurrences(conn, finding, check_result_id=checks[1], selector=".target")
            record_finding_occurrences(
                conn, finding, check_result_id=checks[1], selector="#sibling",
            )
            before = [tuple(row) for row in conn.execute(
                "SELECT id,evidence_ids FROM finding_occurrences ORDER BY id",
            )]
            capture_page(page, tmp_path / "captures", scan, page_id, conn,
                         flagged_elements=[{"finding_id": finding, "selector": ".target"}],
                         include_page_artifacts=False, redact_evidence=False)
            # Inventory also captures the separately recorded sibling, but never
            # associates its images with either ambiguous .target observation.
            after = {row["id"]: row["evidence_ids"] for row in conn.execute(
                "SELECT * FROM finding_occurrences WHERE selector='.target'",
            )}
            for occurrence_id, evidence_ids in before:
                if occurrence_id in after:
                    assert after[occurrence_id] == evidence_ids
            sibling = conn.execute(
                "SELECT evidence_ids FROM finding_occurrences WHERE selector='#sibling'",
            ).fetchone()[0]
            assert json.loads(sibling)
        finally:
            browser.close()


def test_target_budget_is_shared_across_capture_passes(tmp_path):
    from a11y_audit.evidence.capture import _capture_targets

    with init_db(tmp_path / "budget.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        for index in range(255):
            repo.add_evidence(conn, evidence_type="element_snippet", page_id=page,
                              content=f"#target-{index}")
        candidates = [{"selector": f"#target-{index}"} for index in range(257)]
        selected = _capture_targets(conn, page, candidates)
        assert [item["selector"] for item in selected] == ["#target-255"]
        skip = conn.execute(
            "SELECT content FROM evidence WHERE evidence_type='capture_attempt'",
        ).fetchone()[0]
        assert "Per-page screenshot limit 256 reached; 1 further targets" in skip
