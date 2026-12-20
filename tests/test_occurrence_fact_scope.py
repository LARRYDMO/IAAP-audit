"""Expanded targets must never inherit a representative sibling's measurements."""

import json
from copy import deepcopy
from itertools import cycle
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from a11y_audit.checks._common import persist_result
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.occurrences import record_finding_occurrences, scope_occurrence_facts


def _aggregate():
    return {
        "selector": "#first", "stable_locator": "#first",
        "html": '<button id="first">Open</button>',
        "observed_condition": "First target has no visible focus indicator.",
        "computed_styles": {"outlineColor": "rgb(12,34,56)", "outlineStyle": "none"},
        "focus_bounds": {"x": 10, "y": 20, "width": 60, "height": 32},
        "focus_state_screenshot_b64": "FIRST_PIXELS",
        "expected_condition": "Keyboard focus must be visible.",
        "focus_occurrences": [
            {"selector": "#first", "keyboard_reached": True, "visible_focus_indicator": False},
            {"selector": "#second", "keyboard_reached": True, "visible_focus_indicator": False},
        ],
    }


def test_secondary_target_without_local_facts_never_borrows_first_node_data():
    source = {"selector": "#second", "html": '<button id="first">Open</button>',
              "observed_condition": "First target has no visible focus indicator.",
              "after_code": "#first {outline:2px solid red}", "detail": _aggregate()}
    before = deepcopy(source)
    scoped = scope_occurrence_facts(source)
    assert source == before
    assert scoped["node_facts_available"] is False
    assert scoped["html"] == ""
    assert "Location-specific observation unavailable" in scoped["observed_condition"]
    assert "after_code" not in scoped
    for field in ("computed_styles", "focus_bounds", "focus_state_screenshot_b64"):
        assert field not in scoped["detail"]
    assert scoped["detail"]["expected_condition"] == "Keyboard focus must be visible."
    assert scoped["location_fact_limitations"]
    assert scoped["aggregate_fact_provenance"]["source_detail"] == before["detail"]
    assert scope_occurrence_facts(scoped) == scoped


def test_explicit_matching_location_uses_only_its_own_facts():
    aggregate = _aggregate()
    second = {
        "selector": "#second", "html": '<button id="second">Close</button>',
        "observed_condition": "Second target's focus indicator was not visible.",
        "computed_styles": {"outlineColor": "rgb(90,80,70)", "outlineStyle": "none"},
        "focus_bounds": {"x": 150, "y": 200, "width": 80, "height": 40},
        "focus_state_screenshot_b64": "SECOND_PIXELS",
    }
    aggregate["focus_occurrences"][1]["detail"] = second
    source = {"selector": "#second", "html": aggregate["html"], "detail": aggregate}
    before = deepcopy(source)
    scoped = scope_occurrence_facts(source)
    assert scoped["node_facts_available"] is True
    assert scoped["html"] == second["html"]
    for key in ("computed_styles", "focus_bounds", "focus_state_screenshot_b64",
                "observed_condition"):
        assert scoped["detail"][key] == second[key]
    assert source == before
    scoped["detail"]["computed_styles"]["outlineColor"] = "changed copy"
    assert source == before


def test_known_matching_representative_can_retain_its_own_legacy_facts():
    scoped = scope_occurrence_facts({"selector": "#first", "detail": _aggregate()})
    assert scoped["node_facts_available"] is True
    assert scoped["html"] == '<button id="first">Open</button>'
    assert scoped["detail"]["focus_bounds"]["width"] == 60


def test_unknown_aggregate_parent_cannot_assign_representative_to_any_sibling():
    detail = _aggregate()
    detail.pop("selector")
    detail.pop("stable_locator")
    scoped = scope_occurrence_facts({"selector": "#second", "detail": detail})
    assert scoped["node_facts_available"] is False
    assert scoped["html"] == ""


@pytest.mark.parametrize("detail_key", ["detail", "finding_detail", "check_detail"])
def test_json_and_mapping_detail_are_scoped_consistently(detail_key):
    scoped = scope_occurrence_facts({"selector": "#second", detail_key: json.dumps(_aggregate())})
    assert scoped["node_facts_available"] is False
    assert scoped["detail"]["selector"] == "#second"


def test_normal_unqualified_legacy_finding_remains_unchanged_without_invented_flags():
    source = {"selector": "#only", "html": '<button id="only">Open</button>',
              "detail": {"observed_condition": "Recorded observation."}}
    assert scope_occurrence_facts(source) == source
    assert "node_facts_available" not in scope_occurrence_facts(source)


def test_aggregate_with_no_matching_entry_or_conflicting_nested_detail_is_unavailable():
    detail = _aggregate()
    detail["focus_occurrences"][1]["detail"] = {
        "selector": "#first", "html": '<button id="first">Open</button>',
    }
    assert scope_occurrence_facts({"selector": "#second", "detail": detail})["html"] == ""
    assert scope_occurrence_facts({"selector": "#third", "detail": detail})["html"] == ""


def test_unknown_or_wrong_target_images_are_withheld_but_exact_images_survive():
    evidence = [
        {"id": 1, "evidence_type": "focused_state_screenshot", "content": "FIRST_PIXELS"},
        {"id": 2, "evidence_type": "element_screenshot", "metadata": {"selector": "#first"}},
        {"id": 3, "evidence_type": "element_screenshot", "metadata": {"selector": "#second"}},
        {"id": 4, "evidence_type": "check_detail", "content": json.dumps(_aggregate())},
    ]
    source = {"selector": "#second", "detail": _aggregate(), "evidence": evidence,
              "screenshots": evidence[:3], "evidence_ids": [1, 2, 3, 4]}
    scoped = scope_occurrence_facts(source)
    assert [item["id"] for item in scoped["evidence"]] == [3, 4]
    assert [item["id"] for item in scoped["screenshots"]] == [3]
    assert scoped["evidence_ids"] == [3, 4]
    assert scoped["aggregate_fact_provenance"]["excluded_images"]["evidence"] == evidence[:2]
    assert source["evidence"] == evidence


def test_future_occurrence_persistence_scopes_facts_and_clears_known_borrowed_html(tmp_path: Path):
    conn = init_db(tmp_path / "occurrences.db")
    try:
        url = "https://example.invalid/contact"
        scan_id = repo.create_scan(conn, [url], {}, str(tmp_path))
        page_id = repo.create_page(conn, scan_id, url)
        detail = _aggregate()
        row = persist_result(conn, page_id, rule_id="focus-visible", result="FAIL",
                             criterion="2.4.7",
                             selector="#first", dom_snippet=detail["html"], detail=detail)
        finding_id = conn.execute("SELECT id FROM findings").fetchone()[0]
        rows = {row["selector"]: dict(row) for row in conn.execute(
            "SELECT * FROM finding_occurrences ORDER BY selector")}
        assert rows["#first"]["html"] == detail["html"]
        assert rows["#second"]["html"] == ""
        second_detail = json.loads(rows["#second"]["detail"])
        assert second_detail["node_facts_available"] is False
        assert "computed_styles" not in second_detail
        assert second_detail["aggregate_fact_provenance"]["source_detail"]["html"] == detail["html"]
        readback = scope_occurrence_facts(rows["#second"])
        assert readback["node_facts_available"] is False
        assert readback["location_fact_limitations"]
        assert isinstance(readback["detail"], dict)
        # The shared check screenshot can be attached after row persistence.
        readback["evidence"] = [{"id": 25, "evidence_type": "focused_state_screenshot"}]
        assert scope_occurrence_facts(readback)["evidence"] == []
        conn.execute("UPDATE finding_occurrences SET html=? WHERE selector='#second'",
                     (detail["html"],))
        record_finding_occurrences(conn, finding_id, check_result_id=row["check_result_id"],
                                   selector="#first", html=detail["html"], detail=detail)
        saved = conn.execute("SELECT html FROM finding_occurrences WHERE selector='#second'")
        assert saved.fetchone()[0] == ""
    finally:
        conn.close()


def test_keyboard_aggregate_keeps_each_already_measured_state(monkeypatch):
    import a11y_audit.checks.keyboard as keyboard

    page = MagicMock()
    page.url = "https://example.invalid/contact"
    page.evaluate.return_value = [
        {"index": 0, "selector": "#first", "tag": "button", "name": "Open"},
        {"index": 1, "selector": "#second", "tag": "button", "name": "Close"},
    ]
    states = [
        {"selector": selector, "findex": str(index), "tag": "button", "visible": False,
         "html": f'<button id="{selector[1:]}">{name}</button>',
         "computed_styles": {"outlineStyle": "none", "outlineColor": color},
         "bounding_box": {"x": x, "y": 20, "width": 60, "height": 32}}
        for index, (selector, name, color, x) in enumerate([
            ("#first", "Open", "rgb(12,34,56)", 10),
            ("#second", "Close", "rgb(90,80,70)", 150),
        ])
    ]
    state_cycle = cycle(states)
    monkeypatch.setattr(keyboard, "_focus_state", lambda _page: deepcopy(next(state_cycle)))
    page.screenshot.return_value = b"png"
    result = next(row for row in keyboard.check_keyboard(page) if row["rule_id"] == "focus-visible")
    locations = {entry["selector"]: entry for entry in result["detail"]["focus_occurrences"]}
    for state in states:
        actual = locations[state["selector"]]
        assert actual["html"] == state["html"]
        assert actual["computed_styles"] == state["computed_styles"]
        assert actual["focus_bounds"] == state["bounding_box"]
        assert state["selector"] in actual["observed_condition"]
