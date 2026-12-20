"""The UI and report must never borrow facts or fixes from another target."""

import base64
import hashlib
import io
from copy import deepcopy

from api.routes.findings import _attach_screenshot_urls, _attach_wcag_guidance
from PIL import Image

from a11y_audit.remediation.colors import contrast_ratio, parse_color
from a11y_audit.report.action_guide import build_action_guide
from a11y_audit.report.privacy import public_report_data


def qualified(foreground="#aaaaaa", background="#ffffff"):
    return {
        "fg_color": foreground,
        "bg_color": background,
        "required_ratio": 7.0,
        "contrast_ratio": contrast_ratio(parse_color(foreground), parse_color(background)),
        "fix_eligible": True,
        "visible": True,
        "selector_match_count": 1,
        "background_kind": "SOLID",
        "hit_test": {
            "sampled": 9,
            "blocked": 0,
            "outside_viewport": 0,
        },
    }


def test_each_occurrence_keeps_own_image_colors_and_source():
    finding = {
        "rule_id": "color-contrast-enhanced",
        "url": "https://example.com/one",
        "selector": "#one",
        "evidence": [
            {
                "evidence_type": "element_screenshot",
                "file_path": "wrong-root.png",
            }
        ],
        "occurrences": [
            {
                "page_url": f"https://example.com/{name}",
                "selector": f"#{name}",
                "detail": qualified(fg, bg),
                "evidence": [
                    {
                        "evidence_type": "element_screenshot",
                        "file_path": f"{name}.png",
                    }
                ],
            }
            for name, fg, bg in [("one", "#aaaaaa", "#ffffff"), ("two", "#555555", "#000000")]
        ],
    }
    original = deepcopy(finding)
    guide = build_action_guide(finding, image_url=lambda row: row["file_path"])
    assert finding == original
    assert guide["source_change"] == ""
    assert guide["contrast"] is None
    assert guide["verification_steps"] == []
    assert [row["screenshot_url"] for row in guide["locations"]] == ["one.png", "two.png"]
    for row in guide["locations"]:
        assert row["verification_steps"]
        assert all(isinstance(step, str) for step in row["verification_steps"])
        assert row["selector"] in row["source_change"]
        contrast = row["contrast"]
        achieved = contrast_ratio(
            parse_color(contrast["recommended_foreground"]), parse_color(contrast["background"])
        )
        assert achieved >= 7
        assert achieved == contrast["recommended_ratio"]
        assert row["source_applied"] is False
        assert row["verification_status"] == "UNVERIFIED"


def test_unqualified_evidence_does_not_emit_exact_color_fix():
    detail = qualified()
    detail["hit_test"]["blocked"] = 1
    guide = build_action_guide(
        {"rule_id": "color-contrast", "selector": "#blocked", "detail": detail}
    )
    assert guide["source_change"] == ""
    assert "recommended_foreground" not in guide["contrast"]
    assert guide["limitations"]


def test_context_image_is_preferred_without_reusing_other_occurrence():
    finding = {
        "rule_id": "link-name",
        "selector": "#one",
        "occurrences": [
            {
                "selector": "#one",
                "page_url": "https://example.com",
                "evidence": [
                    {"evidence_type": "element_screenshot", "file_path": "one.png"},
                    {"evidence_type": "viewport_highlight_screenshot", "file_path": "context.png"},
                ],
            },
            {"selector": "#two", "page_url": "https://example.com", "evidence": []},
        ],
    }
    _attach_screenshot_urls([finding], 42)
    guide = finding["action_guide"]
    assert finding["screenshot_url"] == "/api/scans/42/screenshots/context.png"
    assert guide["locations"][1]["screenshot_url"] == ""
    assert guide["locations"][1]["unavailable_reason"]
    assert "annotation is not a measurement" in guide["locations"][0]["images"][0]["caption"]


def test_requirement_and_document_scope_do_not_invent_pixels():
    finding = {
        "rule_id": "pdf-title",
        "wcag_criterion": "2.4.2",
        "selector": "",
        "url": "https://example.com/report.pdf",
        "detail": {},
    }
    _attach_wcag_guidance([finding], [{"sc": "2.4.2", "requires": "Provide a descriptive title."}])
    _attach_screenshot_urls([finding], 8)
    guide = finding["action_guide"]
    assert guide["requirement"] == "Provide a descriptive title."
    assert "document or page-level" in guide["locations"][0]["unavailable_reason"]
    assert "bounds" not in guide["locations"][0]
    assert guide["contrast"] is None


def test_target_measurements_preserve_units_and_exception_review():
    guide = build_action_guide(
        {
            "rule_id": "target-size-enhanced",
            "selector": "#small",
            "detail": {
                "target_measurements": {
                    "width": 32,
                    "height": 28,
                    "required_width": 44,
                    "required_height": 44,
                },
            },
        }
    )
    assert [row["current"] for row in guide["measurements"]] == ["32", "28"]
    assert all(row["unit"] == "CSS px" for row in guide["measurements"])
    assert all("exception" in row["required"] for row in guide["measurements"])


def test_display_does_not_round_failure_to_passing_threshold():
    guide = build_action_guide(
        {
            "rule_id": "color-contrast",
            "selector": "#near",
            "detail": {
                "contrast_ratio": 4.49999,
                "required_ratio": 4.5,
            },
        }
    )
    assert guide["measurements"][0]["current"] == "4.499:1"


def test_capture_coordinates_come_from_associated_image_metadata_only():
    guide = build_action_guide(
        {
            "rule_id": "link-name",
            "selector": "#target",
            "evidence": [
                {
                    "id": 2,
                    "evidence_type": "viewport_highlight_screenshot",
                    "file_path": "target.png",
                    "metadata": {
                        "target_bounds": {"x": 12, "y": 25, "width": 30, "height": 40},
                        "viewport": {"width": 1280, "height": 720},
                        "coordinate_space": "viewport CSS pixels",
                        "capture": {"capture_state": "hover"},
                        "scroll": {"x": 0, "y": 500},
                    },
                }
            ],
        },
        image_url=lambda row: row["file_path"],
    )
    assert guide["locations"][0]["bounds"]["y"] == 25
    assert guide["locations"][0]["scroll"]["y"] == 500
    assert guide["locations"][0]["coordinate_space"] == "viewport CSS pixels"
    assert "Recorded capture state: hover" in guide["locations"][0]["images"][0]["caption"]


def test_explicit_capture_identity_mismatch_withholds_image_and_coordinates():
    for metadata, page_id in [
        ({"selector": "#other"}, 2),
        ({"page_url": "https://example.com/other"}, 2),
        ({}, 3),
        ({"page_url_key": "different-query-identity"}, 2),
    ]:
        finding = {
            "rule_id": "link-name",
            "selector": "#target",
            "page_id": 2,
            "page_url": "https://example.com/here",
            "page_url_key": "recorded-query-identity",
            "evidence": [
                {
                    "evidence_type": "element_screenshot",
                    "file_path": "wrong.png",
                    "page_id": page_id,
                    "metadata": metadata,
                }
            ],
        }
        guide = build_action_guide(finding, image_url=lambda row: row["file_path"])
        assert guide["locations"][0]["images"] == []
        assert "does not match" in guide["locations"][0]["unavailable_reason"]
        assert "bounds" not in guide["locations"][0]


def test_nested_proposed_source_and_capture_metadata_cross_public_privacy_boundary():
    private = {
        "action_guide": {
            "locations": [
                {
                    "source_change": '<input id="email" value="private@example.test">',
                    "images": [
                        {"capture": {"page_url": "https://example.test/?token=PRIVATE_TOKEN"}}
                    ],
                }
            ]
        },
    }
    public = public_report_data(private)
    assert "private@example.test" not in str(public)
    assert "PRIVATE_TOKEN" not in str(public)
    assert 'id="email"' in str(public)
    assert "private@example.test" in str(private)


def test_impossible_aaa_foreground_explains_background_dependency_without_css():
    detail = qualified("#999999", "#777777")
    guide = build_action_guide(
        {
            "rule_id": "color-contrast-enhanced",
            "selector": "#mid",
            "detail": detail,
        }
    )
    assert guide["source_change"] == ""
    assert "No foreground colour can reach 7:1" in guide["limitations"][0]
    assert "source selector" in guide["limitations"][0]


def test_equivalent_database_id_types_do_not_withhold_bound_capture():
    guide = build_action_guide(
        {
            "rule_id": "link-name",
            "selector": "#same",
            "page_id": 1,
            "evidence": [
                {"evidence_type": "element_screenshot", "file_path": "same.png", "page_id": "1"}
            ],
        },
        image_url=lambda row: row["file_path"],
    )
    assert guide["locations"][0]["screenshot_url"] == "same.png"
    assert not guide["locations"][0]["limitations"]


def test_unknown_contrast_rule_does_not_invent_a_required_threshold():
    guide = build_action_guide(
        {
            "rule_id": "custom-contrast-check",
            "selector": "#unknown",
            "detail": {"ratio": 2},
        }
    )
    assert guide["contrast"]["required_ratio"] is None
    assert guide["source_change"] == ""


def test_secondary_focus_target_never_inherits_primary_node_facts():
    finding = {
        "rule_id": "focus-visible",
        "selector": "#first",
        "observed_condition": "#first has no outline",
        "occurrences": [
            {
                "rule_id": "focus-visible",
                "selector": "#second",
                "page_url": "https://example.test/",
                "html": '<button id="first">First target</button>',
                "detail": {
                    "selector": "#first",
                    "observed_condition": "#first has no outline",
                    "focus_occurrences": [{"selector": "#first"}, {"selector": "#second"}],
                    "computed_styles": {"outlineColor": "rgb(255,0,0)"},
                    "focus_bounds": {"x": 2, "y": 3, "width": 40, "height": 30},
                },
            }
        ],
    }
    guide = build_action_guide(finding)
    location = guide["locations"][0]
    assert "#first has no outline" not in location["observation"]
    assert "#first has no outline" not in guide["observed"]
    assert location["source_html"] == ""
    assert location["source_change"] == ""
    assert location["limitations"]


def test_scoped_focused_frames_keep_actual_pixels_and_field_provenance():
    def frame(colour):
        stream = io.BytesIO()
        Image.new("RGB", (8, 8), colour).save(stream, format="PNG")
        return base64.b64encode(stream.getvalue()).decode()

    first, second = frame("blue"), frame("green")
    parent = {
        "selector": "#first",
        "focus_state_screenshot_b64": first,
        "focus_occurrences": [
            {
                "selector": "#first",
                "focus_state_screenshot_b64": first,
                "html": '<button id="first">First</button>',
            },
            {
                "selector": "#second",
                "focus_state_screenshot_b64": second,
                "html": '<button id="second">Second</button>',
            },
        ],
    }
    finding = {
        "rule_id": "focus-visible",
        "occurrences": [
            {"id": name, "selector": f"#{name}", "detail": parent} for name in ("first", "second")
        ],
    }
    original = deepcopy(finding)
    guide = build_action_guide(finding)
    assert finding == original
    for location, encoded in zip(guide["locations"], (first, second), strict=True):
        image = next(
            image for image in location["images"] if image["kind"] == "focused_state_screenshot"
        )
        assert image["url"] == f"data:image/png;base64,{encoded}"
        assert image["evidence_id"] is None
        assert (
            image["source_reference"]["sha256"]
            == hashlib.sha256(base64.b64decode(encoded)).hexdigest()
        )
        assert image["source_reference"]["field"] == "detail.focus_state_screenshot_b64"


def test_malformed_focused_frame_is_unavailable_without_crashing():
    for encoded in (
        "not base64!",
        base64.b64encode(b"not a PNG").decode(),
        base64.b64encode(b"\x89PNG\r\n\x1a\ntruncated").decode(),
    ):
        guide = build_action_guide(
            {
                "rule_id": "focus-visible",
                "selector": "#bad",
                "detail": {
                    "selector": "#bad",
                    "focus_state_screenshot_b64": encoded,
                },
            }
        )
        assert guide["locations"][0]["images"] == []


def test_recorded_unsupported_target_context_never_suggests_exact_source_patch():
    guide = build_action_guide(
        {
            "rule_id": "color-contrast",
            "selector": "#frame-target",
            "detail": qualified(),
            "frame_context": {"unsupported_target_path": None},
        }
    )
    assert guide["source_change"] == ""
    assert "recommended_foreground" not in guide["contrast"]
    assert any("frame or shadow" in reason for reason in guide["limitations"])


def test_ancestor_context_labels_are_bound_to_the_recorded_image_and_occurrence():
    capture = {
        "evidence_scope": "ancestor_context", "context_selector": "#card",
        "capture_state": "hover", "target_selector": "#tiny",
        "target_bounds": {"x": 80, "y": 60, "width": 10, "height": 10},
    }
    png = io.BytesIO()
    Image.new("RGB", (12, 12), "#dddddd").save(png, format="PNG")
    encoded = base64.b64encode(png.getvalue()).decode()
    inline = f"data:image/png;base64,{encoded}"
    finding = {
        "rule_id": "link-name",
        "occurrences": [{
            "selector": "#tiny", "page_url": "https://example.com/one",
            "detail": {"screenshot_capture": capture, "screenshot_crop_b64": encoded},
            "evidence": [
                {"evidence_type": "viewport_highlight_screenshot", "content": "context"},
                {"evidence_type": "element_screenshot", "content": "element",
                 "metadata": {"selector": "#tiny", "capture": capture,
                              "target_bounds": capture["target_bounds"]}},
                {"evidence_type": "screenshot_crop", "content": inline},
                {"evidence_type": "screenshot_crop", "content": "different recorded crop"},
            ],
        }, {
            "selector": "#sibling", "page_url": "https://example.com/one",
            "detail": {},
            "evidence": [{"evidence_type": "element_screenshot", "content": "sibling"}],
        }],
    }
    original = deepcopy(finding)
    guide = build_action_guide(finding, image_url=lambda row: row["content"])
    assert finding == original
    target, sibling = guide["locations"]
    assert target["images"][0]["kind"] == "viewport_highlight_screenshot"
    assert target["bounds"] == capture["target_bounds"]
    for image in target["images"]:
        if image["url"] in {"element", inline}:
            assert image["view_label"] == "Ancestor context"
            assert "Ancestor context (#card)" in image["caption"]
            assert "annotation is not a measurement" in image["caption"]
            assert "Recorded capture state: hover" in image["caption"]
        else:
            assert "view_label" not in image
    assert "view_label" not in sibling["images"][0]
    assert "Ancestor context" not in sibling["images"][0]["caption"]
