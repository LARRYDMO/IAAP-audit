"""Readable render projection must retain the exact complete public HTML."""

from __future__ import annotations

import base64
import copy
import io
import json

import pytest
from jinja2 import DictLoader, Environment, nodes
from PIL import Image

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder, privacy, readable_projection
from a11y_audit.report.readable import readable_report_sections


def _png(colour):
    stream = io.BytesIO()
    Image.new("RGB", (8, 8), colour).save(stream, format="PNG")
    return "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")


def _presentation(tmp_path, mode):
    url = "https://public.example/recorded?token=must-redact"
    with init_db(tmp_path / f"{mode}.db") as conn:
        scan = repo.create_scan(conn, [url], {"wcag_level": "AAA"}, str(tmp_path))
        page = repo.create_page(conn, scan, url)
        failed = repo.add_check_result(
            conn, page_id=page, rule_id="image-alt", criterion="1.1.1", result="FAIL",
            detail=json.dumps({"selector": "img#map", "html": '<img id="map" src="map.png">'}),
        )
        repo.add_finding(
            conn, check_result_id=failed, rule_id="image-alt", selector="img#map",
            fingerprint="missing-map-alternative", wcag_criterion="1.1.1",
            title="Recorded map alternative is missing", description="Recorded source has no alt.",
            recommendation="Identify the map purpose before describing its content.",
        )
        review = repo.add_check_result(
            conn, page_id=page, rule_id="target-size-enhanced", criterion="2.5.5",
            result="NEEDS_REVIEW", detail=json.dumps({
                "description": "Recorded targets require exception verification.",
                "nodes": [{
                    "target": ["#save"], "selector_supported": True,
                    "html": '<button id="save" value="private-form-value">Save</button>',
                    "target_measurements": {"width": 32, "height": 30,
                                            "required_width": 44, "required_height": 44},
                    "observed_condition": "Recorded small target.",
                    "expected_condition": "Verify the required size or exception.",
                    "accessible_name": "Save",
                }],
            }),
        )
        assert review
        found, inconclusive, likely, manual = builder._finding_data(conn, scan)
        context = builder._report_context(
            conn, scan, found, inconclusive, likely_false_positives=likely, manual_reviews=manual,
        )
    finding = context["findings"][0]
    finding.update({
        "result": "FAIL", "status": "NEEDS_REVIEW", "priority": "P1", "severity": "High",
        "in_scope": False, "flags": ["SUSPECTED_TEST_CONTENT"] if mode == "additional" else [],
        "scope_known": True, "document_count": 2, "host_reference_count": 3,
        "rule_id": "color-contrast-enhanced" if mode == "contrast" else "pdf-image-alt",
        "display_selector": "img#map", "selector": "img#map", "url": url,
        "description": "Source '<script>unsafe()</script>' at 'img#map'.",
        "expected_condition": "Expected map equivalent at 'img#map'.",
        "observed_condition": "Recorded missing equivalent at 'img#map'.",
        "quality_warning": "Check the recorded image purpose.",
        "ai_error": {"type": "timeout", "reason": "Recorded inference timeout."},
        "capture_qualifications": [{"reason": "Recorded obstruction.", "samples": 18,
                                    "blocked_samples": 2, "limitation": "Review own target."}],
        "fix": {"specific": "Repair the recorded image equivalent.",
                "general": "Match the established purpose.",
                "before": '<img id="map">', "after": '<img id="map" alt="Office route">',
                "done_when": "Recheck the saved target and its text equivalent."},
        "duplicate_title_proposals": [{"url": url, "current_title": "Old title",
                                        "proposed_title": "Recorded office map"}],
        "before_code": '<img id="map" src="map.png">',
        "after_code": '<img id="map" src="map.png" alt="Office route">',
        "reproduction_steps": "Open the page.\nInspect 'img#map'.",
        "finding_status": "OPEN", "remediation_status": "PROPOSED",
        "verification_status": "UNVERIFIED", "preview_verification": {"status": "PASSED"},
        "rule_engine": "deterministic", "source_finding_ids": ["SOURCE-11", "SOURCE-12"],
        "severity_rationale": "Recorded task is affected at 'img#map'.",
        "rubric_factors": {"blocks_task": True, "affects": "Some users",
                           "critical_flow": False, "score": 7},
        "pixels_captured": False, "capture_method": "element",
        "capture_failure_reason": "Recorded capture unavailable for this observation.",
        "ai_distribution": {"sample_size": 1, "counts": {"ERROR": 1}, "total_occurrences": 2},
        "occurrences": [{"occurrence_id": "OCC-1", "page_url": url,
                         "display_selector": "img#map", "selector": "#raw-map",
                         "detail": {"unused_raw_detail": "Not printed on the card."},
                         "evidence": [{"kind": "dom", "content": "Canonical raw evidence."}]}],
        "detail": {"unused_raw_detail": "Retained in canonical JSON."},
        "evidence": [{"kind": "dom", "content": "Raw evidence stays canonical."}],
    })
    view = readable_report_sections(context["criterion_results"], context["findings"])
    identity = finding["root_cause_id"]
    count = 2 if mode == "multiple" else 1
    images = [{"url": _png(colour), "kind": kind, "evidence_id": index + 1,
               "caption": f"Own {kind} for recorded target (main#recorded).",
               "view_label": "Ancestor context" if index == 0 else "Target close-up",
               "caption_context_selector": "main#recorded"}
              for index, (colour, kind) in enumerate([
                  ("red", "viewport_highlight_screenshot"), ("blue", "element_screenshot"),
                  ("green", "full_page_screenshot"),
              ])]
    source_change = "" if mode == "unqualified" else '<img id="map-{index}" alt="Office route">'
    locations = [{
        "url": url, "selector": f"img#map-{index}",
        "bounds": {"x": 12, "y": 34, "width": 80, "height": 24},
        "viewport": {"width": 1280, "height": 720}, "observation": "Own observed defect.",
        "measurements": [{"label": "Contrast", "unit": "ratio", "current": "3.884",
                          "required": "7.000", "recommended": "7.123"}],
        "contrast": {"foreground": "#41545D", "background": "#A9B8BF",
                     "recommended_foreground": "#172B3A", "recommended_ratio": 7.123},
        "images": images, "print_images": images[:2] if mode != "unavailable" else [],
        "unavailable_reason": "Own screenshot could not be recorded.",
        "source_html": f'<img id="map-{index}" src="map.png">',
        "source_change": source_change.format(index=index),
        "repair_steps": [f"Repair 'img#map-{index}' using its established purpose."],
        "verification_steps": [f"Recheck 'img#map-{index}' in the accessibility tree."],
        "limitations": ["Proposal remains unverified; source not modified."],
    } for index in range(count)]
    view["action_guides"][identity] = {
        "locations": locations, "observed": "Recorded targets lack equivalents.",
        "repair_steps": ["Repair 'img#map-0' using the established purpose."],
        "verification_steps": ["Verify 'img#map-0' and run a fresh check."],
        "unused_guide_provenance": {"complete": True},
    }
    # Exercise the related-finding links and their own exact execution binding.
    action = next(row for group in view["levels"] for row in group["actions"]
                  if row["findings"])
    action["related_findings"] = [{**finding, "root_cause_id": "RELATED-1",
                                    "primary_criterion": "1.4.6"}]
    action["related_locations"] = {"RELATED-1": {
        "exact_execution_match": mode == "multiple", "locations": locations,
        "unused_execution_detail": {"raw": "Retained canonical execution evidence."},
    }}
    if mode == "legacy":
        view["action_guides"] = {}
    if mode == "additional":
        for group in view["levels"]:
            for row in group["actions"]:
                row["findings"] = []
        view["additional_findings"] = [finding]
    context["readable_report"] = view
    return context


@pytest.mark.parametrize("mode", [
    "single", "multiple", "contrast", "unavailable", "unqualified", "legacy", "additional",
])
def test_complete_public_html_is_identical_with_rich_printed_branches(tmp_path, mode):
    context = _presentation(tmp_path, mode)
    original = copy.deepcopy(context)
    environment = builder._template_environment()
    template = environment.get_template("report_readable.html")
    expected = template.render(**builder._sanitize_secrets_in_obj(context))
    projected = readable_projection.project_readable_presentation(
        context, environment, "report_readable.html",
    )
    actual = template.render(**builder._sanitize_secrets_in_obj(projected))
    assert actual == expected
    assert context == original
    assert projected["manual_review_queue"] is context["manual_review_queue"]
    assert (projected["readable_report"]["action_guides"]
            is context["readable_report"]["action_guides"])
    assert "must-redact" not in actual and "private-form-value" not in actual
    assert "<script>unsafe()" not in actual


def test_date_guidance_copies_only_changed_review_rows() -> None:
    """Keep the original queue and evidence intact when dates need no reinterpretation."""
    name = "report_readable.html"
    env = Environment(loader=DictLoader({name: "{{ manual_review_queue }}"}))
    passage = {"evidence": {"html": "<p>Das ist Deutsch.</p>"}}
    ordinary = {"rule_id": "language-of-parts", "occurrences": [passage]}
    queue = [ordinary]
    context = {"manual_review_queue": queue}
    project = readable_projection.project_readable_presentation
    assert project(context, env, name)["manual_review_queue"] is queue

    date = {"evidence": {"html": "<p>April 8, 2025</p>"}}
    dated = {"rule_id": "language-of-parts", "occurrences": [passage, date]}
    queue.extend([dated, ordinary, dated])
    projected = project(context, env, name)["manual_review_queue"]
    assert projected is not queue
    assert projected[0] is projected[2] is ordinary
    for row in (projected[1], projected[3]):
        assert row is not dated
        assert row["occurrences"][0] is passage
        assert "date alone" in row["occurrences"][1]["evidence"]["observed_condition"]
    assert queue[1] is queue[3] is dated
    assert "observed_condition" not in date["evidence"]


def test_projection_drops_only_unused_duplicate_inventories(tmp_path):
    context = _presentation(tmp_path, "multiple")
    projected = readable_projection.project_readable_presentation(
        context, builder._template_environment(), "report_readable.html",
    )
    assert "findings" not in projected and "coverage_matrix" not in projected
    assert all(set(row) == {"sc"} for row in projected["criterion_results"])
    assert len(projected["criterion_results"]) == 86
    view = projected["readable_report"]
    assert "targets" not in view
    card = next(row for group in view["levels"] for action in group["actions"]
                for row in action["findings"])
    assert "detail" not in card and "evidence" not in card
    assert set(card["occurrences"][0]) == {
        "occurrence_id", "page_url", "display_selector", "selector",
    }
    related = next(row for group in view["levels"] for action in group["actions"]
                   for row in action.get("related_findings", []))
    assert set(related) == {"root_cause_id", "title", "primary_criterion"}
    assert sum(len(group["criteria"]) for group in view["levels"]) == 86
    assert len(view["action_guides"][card["root_cause_id"]]["locations"]) == 2
    assert all(len(row["images"]) == 3 for row in
               view["action_guides"][card["root_cause_id"]]["locations"])
    assert context["findings"][0]["detail"] and context["findings"][0]["evidence"]


def test_card_field_contract_matches_every_current_direct_template_read():
    environment = builder._template_environment()
    source, _, _ = environment.loader.get_source(environment, "report_readable.html")
    syntax = environment.parse(source)
    macro = next(node for node in syntax.find_all(nodes.Macro) if node.name == "finding_card")
    required = {node.attr for node in macro.find_all(nodes.Getattr)
                if isinstance(node.node, nodes.Name) and node.node.name == "f"}
    assert required == readable_projection._CARD_FIELDS


def test_unused_raw_inventories_do_not_enter_readable_privacy_traversal(monkeypatch, tmp_path):
    context = _presentation(tmp_path, "multiple")
    environment = builder._template_environment()
    template = environment.get_template("report_readable.html")
    projected = readable_projection.project_readable_presentation(
        context, environment, "report_readable.html",
    )
    original = privacy.sanitize_text
    visits = []

    def count_visit(value):
        visits.append(value)
        return original(value)

    monkeypatch.setattr(privacy, "sanitize_text", count_visit)
    expected = template.render(**builder._sanitize_secrets_in_obj(context))
    full_visits = len(visits)
    assert "Raw evidence stays canonical." in visits
    visits.clear()
    actual = template.render(**builder._sanitize_secrets_in_obj(projected))
    assert actual == expected
    assert len(visits) < full_visits
    assert "Raw evidence stays canonical." not in visits
    # Complete canonical source remains available for the separate export boundary.
    assert context["findings"][0]["evidence"][0]["content"] == "Raw evidence stays canonical."


@pytest.mark.parametrize("dependency", [
    "{% include 'child.html' %}", "{% extends 'child.html' %}",
    "{% import 'child.html' as child %}", "{% from 'child.html' import child %}",
])
def test_template_dependencies_retain_full_context(dependency):
    environment = Environment(loader=DictLoader({"report_readable.html": dependency}))
    context = {"findings": [{"detail": {"retained": True}}], "extra": "retained"}
    projected = readable_projection.project_readable_presentation(
        context, environment, "report_readable.html",
    )
    assert projected == context and projected["findings"] is context["findings"]


def test_technical_detail_never_uses_readable_projection(monkeypatch, tmp_path):
    context = _presentation(tmp_path, "single")
    context.pop("readable_report")
    environment = builder._template_environment()
    presentation = {**context, "readable_report": readable_report_sections(
        context["criterion_results"], context["findings"],
    )}
    expected = environment.get_template("report.html").render(
        **builder._sanitize_secrets_in_obj(presentation),
    )
    original = builder.project_readable_presentation
    calls = []

    def record(*args):
        calls.append(args[2])
        return original(*args)

    monkeypatch.setattr(builder, "project_readable_presentation", record)
    # Capture the existing render tail's input to verify the untouched technical path.
    class Captured(Exception):
        pass

    def stop_after_render(value):
        assert value == expected
        raise Captured

    monkeypatch.setattr(builder, "normalize_wcag_references", stop_after_render)
    with pytest.raises(Captured):
        builder._render_report_context(context, report_detail="technical")
    assert calls == []
