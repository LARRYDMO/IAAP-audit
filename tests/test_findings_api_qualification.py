"""API proposals require current facts from each occurrence's own execution."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import pytest
from api.main import create_app
from fastapi.testclient import TestClient

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.remediation.colors import contrast_ratio, parse_color


def _qualified(selector, foreground, required, *, large=False):
    return {
        "selector": selector,
        "html": f'<p id="{selector[1:]}">Current own target</p>',
        "description": f"Current observation for {selector}",
        "fg_color": foreground,
        "bg_color": "#ffffff",
        "required_ratio": required,
        "font_size": "24px" if large else "16px",
        "font_weight": "400",
        "is_large_text": large,
        "text_classification": "large text" if large else "normal text",
        "selector_match_count": 1,
        "visible": True,
        "fix_eligible": True,
        "background_kind": "SOLID",
        "hit_test": {"sampled": 9, "blocked": 0, "outside_viewport": 0},
        "packet_marker": "qualified-own-execution",
        "api_key": "private-key-must-not-leak",
        "local_path": "C:/private/captured-node.html",
        "nested_capture": {"access_token": "private-nested-token",
                           "download_path": "C:/private/download.html"},
    }


def _occurrence(page, check, selector, rule, *, detail=None):
    return {
        "page_id": page,
        "page_url": "https://public.example/",
        "check_result_id": check,
        "selector": selector,
        "rule_id": rule,
        "html": '<p id="stale">Initial occurrence snapshot</p>',
        "detail": detail or {"selector": selector, "fg_color": "#aaaaaa"},
        "evidence": [],
    }


def _finding(rule, occurrences):
    return {
        "root_cause_id": rule,
        "rule_id": rule,
        "selector": "#unrelated-representative",
        "finding_detail": _qualified("#unrelated-representative", "#bbbbbb", 7),
        "dom_snippet": '<p id="unrelated-representative">Wrong root HTML</p>',
        "occurrences": occurrences,
    }


def _client(db_path, context, monkeypatch):
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr("api.routes.findings.cached_recalculate", lambda *_a: context)
    return TestClient(create_app(db_path))


def test_dashboard_view_preserves_own_images_and_joins_without_raw_packet_aliases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "compact.db"
    with init_db(db_path) as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
    # A large opaque URI models file-backed bytes in the cached report context.
    duplicate = "data:image/png;base64," + "A" * 65536
    inline = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAAB"
    occurrences = []
    for index, selector in enumerate(("#first", "#second"), start=1):
        row = _occurrence(page, index, selector, "image-alt")
        evidence = [
            {"id": index, "evidence_type": "element_screenshot", "data_uri": duplicate,
             "file_path": str(tmp_path / f"own-{index}.png")},
            {"id": index + 2, "evidence_type": "screenshot_crop", "content": inline},
        ]
        row.update(id=index, evidence=evidence, screenshots=evidence)
        occurrences.append(row)
    finding = _finding("image-alt", occurrences)
    finding.update(evidence=evidence, all_evidence=evidence, priority="P1")
    context = {"findings": [finding], "fix_plan": [{"root_cause_id": "image-alt"}]}
    original = deepcopy(context)
    client = _client(db_path, context, monkeypatch)
    path = f"/api/scans/{scan}/findings"
    headers = {"X-Findings-View": "dashboard"}
    compact = client.get(path, headers=headers)
    full = client.get(path)
    assert compact.status_code == full.status_code == 200
    assert "X-Findings-View" in compact.headers["vary"]
    assert "X-Findings-View" in full.headers["vary"]
    assert duplicate in full.text and duplicate not in compact.text
    assert len(compact.content) < len(full.content) / 10
    assert compact.json()["fix_plan"] == full.json()["fix_plan"]
    item = compact.json()["findings"][0]
    assert item["action_guide"] == full.json()["findings"][0]["action_guide"]
    for number, (occ, location) in enumerate(zip(
        item["occurrences"], item["action_guide"]["locations"], strict=True,
    ), start=1):
        assert (occ["id"], occ["page_id"], occ["check_result_id"]) == (number, page, number)
        assert occ["selector"] == location["selector"]
        assert {img["url"] for img in location["images"]} == {
            inline, f"/api/scans/{scan}/screenshots/own-{number}.png",
        }
    assert client.get(path, headers=headers, params={"priority": "P3"}).json()["total"] == 0
    assert context == original


@pytest.mark.parametrize("aa_root_rule", ["color-contrast", "contextual-contrast"])
def test_api_refreshes_own_aa_and_aaa_measurements_without_mutating_cached_context(
    tmp_path, monkeypatch, aa_root_rule,
):
    db_path = tmp_path / "qualified.db"
    with init_db(db_path) as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {"wcag_level": "AAA"},
                                str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        occurrences = []
        for selector, rule, foreground, required, large in (
            ("#aa", "color-contrast", "#999999", 4.5, False),
            ("#aaa-normal", "color-contrast-enhanced", "#707070", 7.0, False),
            ("#aaa-large", "color-contrast-enhanced", "#888888", 4.5, True),
        ):
            detail = _qualified(selector, foreground, required, large=large)
            detail.update(rule_id=rule, page_url="https://public.example/")
            check = repo.add_check_result(
                conn, page_id=page, rule_id=rule, result="FAIL", detail=json.dumps(detail),
            )
            occurrences.append(_occurrence(page, check, selector, rule))
        # A later exact capture can supersede an earlier unavailable snapshot.
        occurrences[0].update(node_facts_available=False, node_facts_scoped=True)
        occurrences[0]["detail"].update(node_facts_available=False, node_facts_scoped=True)
        conn.commit()
        original_checks = [dict(row) for row in conn.execute("SELECT * FROM check_results")]
    context = {
        # Canonical deduplication may select a different primary rule while
        # retaining each related execution's own rule and qualification.
        "findings": [_finding(aa_root_rule, occurrences[:1]),
                     _finding("color-contrast-enhanced", occurrences[1:])],
        "fix_plan": [{"root_cause_id": "color-contrast-enhanced"}],
    }
    original_context = deepcopy(context)
    client = _client(db_path, context, monkeypatch)
    response = client.get(f"/api/scans/{scan}/findings")
    assert response.status_code == 200
    locations = [location for finding in response.json()["findings"]
                 for location in finding["action_guide"]["locations"]]
    assert [location["selector"] for location in locations] == [
        "#aa", "#aaa-normal", "#aaa-large",
    ]
    for location, foreground, required in zip(
        locations, ("#999999", "#707070", "#888888"), (4.5, 7.0, 4.5), strict=True,
    ):
        contrast = location["contrast"]
        assert contrast["foreground"] == foreground
        assert contrast["required_ratio"] == required
        assert contrast_ratio(parse_color(contrast["recommended_foreground"]),
                              parse_color(contrast["background"])) >= required
        assert location["selector"] in location["source_change"]
        assert location["source_html"] == (
            f'<p id="{location["selector"][1:]}">Current own target</p>'
        )
        assert location["observation"] == f'Current observation for {location["selector"]}'
        assert not location["source_applied"]
        assert location["verification_status"] == "UNVERIFIED"
    assert "private-key-must-not-leak" not in response.text
    assert "private-nested-token" not in response.text
    assert "C:/private" not in response.text
    assert "Initial occurrence snapshot" not in response.text
    assert context == original_context
    assert client.get(f"/api/scans/{scan}/findings").json() == response.json()
    assert context == original_context
    with init_db(db_path) as conn:
        assert [dict(row) for row in conn.execute("SELECT * FROM check_results")] == original_checks


@pytest.mark.parametrize("mismatch", [
    "missing_check", "missing_page", "page", "page_url", "rule",
    "selector", "conflicting_locator", "other_scan", "malformed_detail", "nonobject_detail",
    "detail_rule", "detail_page_url",
])
def test_api_never_imports_qualified_facts_from_a_mismatched_execution(
    tmp_path, monkeypatch, mismatch,
):
    db_path = tmp_path / "mismatch.db"
    with init_db(db_path) as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        other_scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        foreign_page = repo.create_page(conn, other_scan, "https://public.example/")
        detail = _qualified("#primary", "#999999", 7)
        if mismatch == "conflicting_locator":
            detail["stable_locator"] = "#sibling"
        elif mismatch == "detail_rule":
            detail["rule_id"] = "color-contrast"
        elif mismatch == "detail_page_url":
            detail["page_url"] = "https://public.example/different"
        raw_detail = json.dumps(detail)
        if mismatch == "malformed_detail":
            raw_detail = "not JSON"
        elif mismatch == "nonobject_detail":
            raw_detail = "[]"
        check = repo.add_check_result(
            conn, page_id=foreign_page if mismatch == "other_scan" else page,
            rule_id="color-contrast-enhanced", result="FAIL", detail=raw_detail,
        )
        conn.commit()
    occurrence = _occurrence(
        page, check, "#sibling", "color-contrast-enhanced",
        detail={"selector": "#primary", "html": '<p id="primary">Wrong node</p>',
                "observed_condition": "Wrong primary observation"},
    )
    if mismatch != "selector":
        occurrence["selector"] = "#primary"
    if mismatch == "missing_check":
        occurrence.pop("check_result_id")
    elif mismatch == "missing_page":
        occurrence.pop("page_id")
    elif mismatch == "page":
        occurrence["page_id"] = page + 100
    elif mismatch == "page_url":
        occurrence["page_url"] = "https://public.example/different"
    elif mismatch == "rule":
        occurrence["rule_id"] = "color-contrast"
    finding = _finding("color-contrast-enhanced", [occurrence])
    context = {"findings": [finding]}
    original = deepcopy(context)
    response = _client(db_path, context, monkeypatch).get(f"/api/scans/{scan}/findings")
    assert response.status_code == 200
    item = response.json()["findings"][0]
    location = item["action_guide"]["locations"][0]
    assert "packet_marker" not in item["occurrences"][0]["detail"]
    assert "recommended_foreground" not in (location["contrast"] or {})
    assert location["source_change"] == ""
    if mismatch == "selector":
        assert location["source_html"] == ""
        assert "Wrong primary observation" not in location["observation"]
        assert location["limitations"]
    assert context == original


@pytest.mark.parametrize("availability", ["missing_html", "unknown_background", "scoped_unknown"])
def test_api_preserves_own_unknown_limits_and_never_borrows_representative_html(
    tmp_path, monkeypatch, availability,
):
    db_path = tmp_path / "limited.db"
    with init_db(db_path) as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        detail = _qualified("#own", "#999999", 7)
        if availability == "missing_html":
            detail.pop("html")
        elif availability == "unknown_background":
            detail.update(background_kind="IMAGE", measurement_limitation="Image surface")
        else:
            detail = {"selector": "#own", "node_facts_scoped": True,
                      "node_facts_available": False,
                      "location_fact_limitations": ["Own text measurement unavailable"],
                      "aggregate_fact_provenance": {"source_selectors": ["#representative"]}}
        check = repo.add_check_result(
            conn, page_id=page, rule_id="color-contrast-enhanced", result="FAIL",
            detail=json.dumps(detail),
        )
        conn.commit()
    finding = _finding("color-contrast-enhanced", [
        _occurrence(page, check, "#own", "color-contrast-enhanced"),
    ])
    context = {"findings": [finding]}
    original = deepcopy(context)
    response = _client(db_path, context, monkeypatch).get(f"/api/scans/{scan}/findings")
    assert response.status_code == 200
    location = response.json()["findings"][0]["action_guide"]["locations"][0]
    if availability in {"missing_html", "scoped_unknown"}:
        assert location["source_html"] == ""
    if availability != "missing_html":
        assert location["source_change"] == ""
        assert "recommended_foreground" not in (location["contrast"] or {})
        assert location["limitations"]
    assert "Wrong root HTML" not in location["source_html"]
    assert "Initial occurrence snapshot" not in location["source_html"]
    assert context == original


def test_rejected_current_detail_preserves_an_existing_qualified_own_snapshot(
    tmp_path, monkeypatch,
):
    db_path = tmp_path / "preserved.db"
    with init_db(db_path) as conn:
        scan = repo.create_scan(conn, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/")
        contradictory = _qualified("#own", "#aaaaaa", 7)
        contradictory["page_url"] = "https://public.example/foreign"
        check = repo.add_check_result(
            conn, page_id=page, rule_id="color-contrast-enhanced", result="FAIL",
            detail=json.dumps(contradictory),
        )
        conn.commit()
    recorded = _qualified("#own", "#707070", 7)
    recorded["packet_marker"] = "earlier-qualified-own-capture"
    occurrence = _occurrence(page, check, "#own", "color-contrast-enhanced", detail=recorded)
    occurrence["html"] = recorded["html"]
    context = {"findings": [_finding("color-contrast-enhanced", [occurrence])]}
    original = deepcopy(context)
    response = _client(db_path, context, monkeypatch).get(f"/api/scans/{scan}/findings")
    assert response.status_code == 200
    item = response.json()["findings"][0]
    saved = item["occurrences"][0]["detail"]
    assert saved["packet_marker"] == "earlier-qualified-own-capture"
    for field in ("fix_eligible", "visible", "background_kind", "selector_match_count", "hit_test"):
        assert saved[field] == recorded[field]
    location = item["action_guide"]["locations"][0]
    assert location["source_html"] == recorded["html"]
    assert location["contrast"]["foreground"] == "#707070"
    assert location["contrast"]["recommended_foreground"]
    assert "#own" in location["source_change"]
    assert context == original
