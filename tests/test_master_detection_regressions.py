"""Independent reproductions of lost detections and unproved verification.

All browser content and database records are isolated synthetic fixtures.
No external website or historical audit is modified.
"""

from __future__ import annotations

import hashlib
import json
from unittest.mock import MagicMock

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.checks import keyboard
from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.checks.contrast import check_contextual_contrast
from a11y_audit.checks.extended import (
    check_forms_and_input_assistance,
    check_meaningful_sequence,
    check_orientation,
    check_sensory_characteristics,
)
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.lifecycle import get_finding_lifecycle, transition_finding
from a11y_audit.decision.occurrences import record_finding_occurrences
from a11y_audit.evidence.capture import capture_page
from a11y_audit.pageset import PageSet
from a11y_audit.remediation.suggest import RemediationSuggestion
from a11y_audit.report.diff import diff_scans, format_diff_report

URL = "https://fixture.test/audit"


@pytest.fixture(scope="module")
def detection_browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def page(detection_browser):
    context = detection_browser.new_context()
    context.route("**/*", lambda route: route.abort())
    yield context.new_page()
    context.close()


@pytest.fixture
def conn():
    connection = init_db(":memory:")
    yield connection
    connection.close()


def _page(conn):
    scan = repo.create_scan(conn, [URL], {}, "unused")
    return repo.create_page(conn, scan, URL)


def _html(page, body):
    page.set_content(
        '<html lang="en"><head><title>Detection fixture</title></head>'
        f'<body style="background:white"><main>{body}</main></body></html>'
    )


def test_later_evidence_capture_cannot_overwrite_another_target(page, conn, tmp_path):
    _html(page, '<button id="one">First</button><button id="two">Second</button>')
    pid = _page(conn)
    capture_page(
        page,
        tmp_path,
        1,
        pid,
        conn,
        [{"selector": "#one", "html": '<button id="one">First</button>'}],
        include_page_artifacts=False,
    )
    first = conn.execute(
        "SELECT file_path,sha256 FROM evidence WHERE evidence_type='element_snippet'"
    ).fetchone()
    capture_page(
        page,
        tmp_path,
        1,
        pid,
        conn,
        [{"selector": "#two", "html": '<button id="two">Second</button>'}],
        include_page_artifacts=False,
    )
    from pathlib import Path

    assert hashlib.sha256(Path(first["file_path"]).read_bytes()).hexdigest() == first["sha256"]


@pytest.mark.parametrize("review_cap", [0, 2, 20])
def test_review_cap_never_truncates_confirmed_axe_violations(page, conn, review_cap):
    _html(page, "".join(f'<button id="empty-{i}"></button>' for i in range(27)))
    pid = _page(conn)
    rows = run_axe(page, conn, pid, incomplete_cap=review_cap)
    failures = [row for row in rows if row["rule_id"] == "button-name" and row["result"] == "FAIL"]
    assert len(failures) == 27
    assert {row["selector"] for row in failures} == {f"#empty-{i}" for i in range(27)}
    assert all(row["finding_id"] for row in failures)
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM finding_occurrences o JOIN findings f ON f.id=o.finding_id "
            "WHERE f.rule_id='button-name'"
        ).fetchone()[0]
        == 27
    )


@pytest.mark.parametrize(
    "check",
    [
        check_meaningful_sequence,
        check_orientation,
        check_sensory_characteristics,
    ],
)
def test_failed_browser_inspection_never_becomes_a_pass(check):
    broken_page = MagicMock()
    broken_page.evaluate.side_effect = RuntimeError("Synthetic browser inspection unavailable")
    rows = check(broken_page)
    assert rows
    assert all(row["result"] in {"NEEDS_REVIEW", "NOT_TESTED"} for row in rows)
    assert any("inspection" in json.dumps(row["detail"]).lower() for row in rows)


@pytest.mark.parametrize("text", ["/01 <span>Delhi office</span>", "1", "Choose office"])
def test_numbered_or_styled_content_does_not_erase_measured_contrast(page, conn, text):
    _html(page, f'<div id="card" class="radio-card" style="color:#eee">{text}</div>')
    rows = check_contextual_contrast(page, conn, _page(conn))
    reviews = [row for row in rows if str(row["result"]) == "NEEDS_REVIEW"]
    assert reviews, "Measured contextual evidence must survive as review, with axe owning FAIL"
    assert all(row["detail"]["contrast_ratio"] < row["detail"]["required_ratio"] for row in reviews)
    assert all(row["detail"]["fix_eligible"] is False for row in reviews)
    assert all(row.get("check_result_id", 0) > 0 for row in reviews)
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0


@pytest.mark.parametrize("target", [["#frame", "#inside"], [["#host", "#inside"]]])
def test_nested_axe_target_is_not_replaced_with_outer_element(conn, target):
    page = MagicMock()
    page.evaluate.return_value = {
        "violations": [
            {
                "id": "button-name",
                "help": "Button needs a name",
                "tags": ["wcag412"],
                "nodes": [{"target": target, "html": '<button id="inside"></button>'}],
            }
        ],
        "incomplete": [],
        "passes": [],
        "inapplicable": [],
    }
    rows = run_axe(page, conn, _page(conn))
    assert rows and rows[0]["result"] == "FAIL"
    assert rows[0]["selector"] == ""
    assert rows[0]["target_path"] == target
    assert rows[0]["selector_supported"] is False
    detail = json.loads(conn.execute("SELECT detail FROM check_results").fetchone()[0])
    assert detail["target_path"] == target
    assert detail["selector_match_count"] is None


@pytest.mark.parametrize(
    "attribute",
    [
        'aria-label="Email address for newsletter"',
        'aria-labelledby="newsletter-name"',
    ],
)
def test_newsletter_name_is_valid_while_unlabelled_neighbour_still_fails(page, attribute):
    _html(
        page,
        '<span id="newsletter-name" hidden>Email address for newsletter</span>'
        f'<form><input id="newsletter" {attribute}><input id="unlabelled"></form>',
    )
    labels = [r for r in check_forms_and_input_assistance(page) if r["criterion"] == "3.3.2"]
    assert {r["selector"] for r in labels if r["result"] == "FAIL"} == {"#unlabelled"}
    named = next(r for r in labels if r["selector"] == "#newsletter")
    assert named["detail"]["accessible_name"] == "Email address for newsletter"
    assert named["result"] == "NEEDS_REVIEW"  # Visible instructions remain a separate question.


def test_traversal_budget_exhaustion_is_review_not_complete_keyboard_pass(page, monkeypatch):
    _html(page, "".join(f'<button id="b{i}">Button {i}</button>' for i in range(305)))
    monkeypatch.setattr(keyboard, "_capture_focus_frame", lambda page: None)
    result = next(r for r in keyboard.check_keyboard(page) if r["rule_id"] == "keyboard-reachable")
    assert result["result"] == "NEEDS_REVIEW"
    assert result["detail"]["eligible_controls"] == 305
    assert result["detail"]["visited_controls"] < 305
    assert result["detail"]["traversal_complete"] is False


def _implementation(conn):
    pid = _page(conn)
    check = repo.add_check_result(conn, pid, "link-name", "FAIL")
    fid = repo.add_finding(
        conn,
        "original",
        "Unnamed link",
        check_result_id=check,
        rule_id="link-name",
        selector="#original",
    )
    transition_finding(
        conn,
        fid,
        remediation_status="IMPLEMENTED",
        actor="fixture",
        reason="Synthetic source change",
        implementation_reference="fixture:revision",
    )
    pid = _page(conn)
    sid = conn.execute("SELECT scan_id FROM pages WHERE id=?", (pid,)).fetchone()[0]
    return fid, pid, sid


@pytest.mark.parametrize(
    "detail",
    [
        {},
        {"selector": "#different", "selector_match_count": 1, "validation_scope": "live_page"},
        {"selector": "#original", "selector_match_count": 2, "validation_scope": "live_page"},
        {"selector": "#original", "selector_match_count": 0, "validation_scope": "live_page"},
        {
            "selector": "#original",
            "selector_match_count": 1,
            "validation_scope": "browser_snapshot",
            "source_applied": False,
        },
    ],
)
def test_aggregate_wrong_or_preview_pass_cannot_verify_source(conn, detail):
    fid, pid, sid = _implementation(conn)
    check = repo.add_check_result(conn, pid, "link-name", "PASS", detail=json.dumps(detail))
    before = conn.execute("SELECT COUNT(*) FROM finding_lifecycle_events").fetchone()[0]
    with pytest.raises(ValueError, match="target|source|preview|unique"):
        transition_finding(
            conn,
            fid,
            verification_status="PASSED",
            actor="fixture",
            reason="Unproved verification",
            verified_scan_id=sid,
            verification_check_ids=[check],
        )
    assert conn.execute("SELECT COUNT(*) FROM finding_lifecycle_events").fetchone()[0] == before
    state = get_finding_lifecycle(
        conn.execute("SELECT * FROM findings WHERE id=?", (fid,)).fetchone()
    )
    assert state["verification_status"] == "NOT_VERIFIED"
    assert state["finding_status"] == "OPEN"


def test_newer_exact_unique_live_target_can_verify_source(conn):
    fid, pid, sid = _implementation(conn)
    check = repo.add_check_result(
        conn,
        pid,
        "link-name",
        "PASS",
        detail=json.dumps(
            {
                "selector": "#original",
                "selector_match_count": 1,
                "validation_scope": "live_page",
            }
        ),
    )
    state = transition_finding(
        conn,
        fid,
        verification_status="PASSED",
        actor="fixture",
        reason="Exact target PASS",
        verified_scan_id=sid,
        verification_check_ids=[check],
    )
    assert state["finding_status"] == "RESOLVED"


@pytest.mark.parametrize("second_outcome", ["OMITTED", "FAIL", "PREVIEW", "PASS"])
def test_one_passing_page_cannot_resolve_a_group_with_unverified_occurrences(conn, second_outcome):
    other = URL + "/other"
    original = repo.create_scan(conn, [URL, other], {}, "unused")
    first = repo.create_page(conn, original, URL)
    second = repo.create_page(conn, original, other)
    first_check = repo.add_check_result(conn, first, "link-name", "FAIL")
    second_check = repo.add_check_result(conn, second, "link-name", "FAIL")
    fid = repo.add_finding(
        conn,
        "shared",
        "Shared missing name",
        check_result_id=first_check,
        rule_id="link-name",
        selector="#original",
    )
    record_finding_occurrences(conn, fid, check_result_id=second_check, selector="#original")
    transition_finding(
        conn,
        fid,
        remediation_status="IMPLEMENTED",
        actor="fixture",
        reason="Synthetic shared component change",
        implementation_reference="fixture:shared-revision",
    )
    current = repo.create_scan(conn, [URL, other], {}, "unused")
    page_id = repo.create_page(conn, current, URL)
    positive = repo.add_check_result(
        conn,
        page_id,
        "link-name",
        "PASS",
        detail=json.dumps(
            {"selector": "#original", "selector_match_count": 1, "validation_scope": "live_page"}
        ),
    )
    if second_outcome != "OMITTED":
        second_page = repo.create_page(conn, current, other)
        repo.add_check_result(
            conn,
            second_page,
            "link-name",
            "FAIL" if second_outcome == "FAIL" else "PASS",
            detail=json.dumps(
                {
                    "selector": "#original",
                    "selector_match_count": 1,
                    "validation_scope": (
                        "live_page" if second_outcome == "PASS" else "browser_snapshot"
                    ),
                }
            ),
        )
    from a11y_audit.decision.verification import recheck_prior_scan_findings

    observed = recheck_prior_scan_findings(conn, current)
    if second_outcome == "PASS":
        assert observed["passed"] == 1
        assert (
            conn.execute("SELECT finding_status FROM findings WHERE id=?", (fid,)).fetchone()[0]
            == "RESOLVED"
        )
        return
    assert observed["passed"] == 0
    with pytest.raises(ValueError, match="occurrence|target|page"):
        transition_finding(
            conn,
            fid,
            verification_status="PASSED",
            actor="fixture",
            reason="Only representative target passed",
            verified_scan_id=current,
            verification_check_ids=[positive],
        )
    assert (
        conn.execute("SELECT finding_status FROM findings WHERE id=?", (fid,)).fetchone()[0]
        == "OPEN"
    )


def _suggestion():
    return RemediationSuggestion(
        root_cause="Error message lacks an associated label",
        recommended_change="Associate the visible label with the field",
        before_code="<input>",
        after_code='<label for="email">Email</label><input id="email">',
        implementation_instructions="Update the source form component",
        validation_criteria=["Verify the visible and programmatic names"],
    ).model_dump_json()


def _caller(conn, seed=42, model="fixture-model"):
    caller = AICallWrapper(
        AppConfig(model=model, ollama_seed=seed, ai_model_preflight=False),
        conn=conn,
        provider="ollama",
    )
    caller.set_custom_caller(lambda *args: _suggestion())
    return caller


def _ask(caller):
    return caller.ask(
        "Explain the observed error",
        "Same bounded fixture evidence",
        schema_cls=RemediationSuggestion,
        prompt_version="fixture-v1",
    )


def test_persisted_cache_accepts_valid_recommendation_containing_error_word(conn):
    first = _caller(conn)
    _ask(first)
    second = _caller(conn)
    result = _ask(second)
    assert result.cached is True
    assert second.cache_hits == 1
    assert second.requests_sent_to_provider == 0


def test_cache_includes_result_affecting_generation_seed(conn):
    first, second = _caller(conn, seed=1), _caller(conn, seed=2)
    a, b = _ask(first), _ask(second)
    assert a.input_hash != b.input_hash
    assert second.requests_sent_to_provider == 1


def test_failed_and_pending_pages_are_not_claimed_inspectable(conn):
    sid = repo.create_scan(conn, [URL], {}, "unused")
    pending = repo.create_page(conn, sid, URL + "/pending")
    failed = repo.create_page(conn, sid, URL + "/failed", render_quality="BLOCKED_ERROR")
    conn.execute("UPDATE pages SET status='error' WHERE id=?", (failed,))
    page_set = PageSet.from_db(conn, sid)
    assert pending not in {p["id"] for p in page_set.sampled}
    assert failed not in {p["id"] for p in page_set.inspectable}


def _report(findings, urls=(URL,)):
    return {
        "scan": {"config_json": json.dumps({"execution_mode": "deterministic"})},
        "comparison_provenance": {
            "identity_version": 1,
            "engine_fingerprint": "engine",
            "rule_fingerprint": "rules",
            "browser_fingerprint": "browser",
        },
        "crawl_ledger": {
            "items": [
                {"url": u, "url_key": hashlib.sha256(u.encode()).hexdigest(), "state": "INSPECTED"}
                for u in urls
            ]
        },
        "findings": findings,
    }


def _finding(identity=1, selector="#target", url=URL):
    return {
        "id": identity,
        "public_id": f"A11Y-{identity}",
        "rule_id": "link-name",
        "selector": selector,
        "url": url,
        "page_url_key": hashlib.sha256(url.encode()).hexdigest(),
        "frame_context": "top",
        "severity": "HIGH",
    }


def _diff(tmp_path, a, b):
    left, right = tmp_path / "a.json", tmp_path / "b.json"
    left.write_text(json.dumps(a), encoding="utf-8")
    right.write_text(json.dumps(b), encoding="utf-8")
    return diff_scans(left, right)


def test_omitted_page_is_not_a_fixed_finding(tmp_path):
    result = _diff(tmp_path, _report([_finding()]), _report([], urls=()))
    assert result["counts"]["fixed"] == 0
    assert len(result["removed_unverified"]) == 1
    assert result["comparison"]["status"] != "COMPARABLE"
    assert "repair unverified" in format_diff_report(result).lower()


def test_database_ids_do_not_match_unrelated_findings(tmp_path):
    result = _diff(tmp_path, _report([_finding(1, "#old")]), _report([_finding(1, "#new")]))
    assert result["counts"]["unchanged"] == 0
    assert result["counts"]["fixed"] == 0
    assert len(result["new"]) == len(result["removed_unverified"]) == 1


def test_same_target_matches_despite_different_database_ids(tmp_path):
    result = _diff(tmp_path, _report([_finding(1)]), _report([_finding(77)]))
    assert result["counts"]["unchanged"] == 1
    assert result["counts"]["new"] == result["counts"]["fixed"] == 0


def test_changed_severity_is_not_called_unchanged(tmp_path):
    a, b = _finding(), {**_finding(), "severity": "MEDIUM"}
    result = _diff(tmp_path, _report([a]), _report([b]))
    assert len(result["changed"]) == 1
    assert result["counts"]["unchanged"] == 0


def test_duplicate_observations_are_preserved_as_ambiguous(tmp_path):
    result = _diff(tmp_path, _report([_finding(), _finding()]), _report([_finding()]))
    assert len(result["identity_unknown"]) == 3
    assert result["counts"]["fixed"] == 0
    assert result["diagnostics"]
