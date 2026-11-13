"""Tests for expanded deterministic WCAG 2.2 checks, Jira CSV, and Manual Review Queue."""

import csv
import json
import sqlite3
from unittest.mock import MagicMock

import pytest

from a11y_audit.checks.extended import (
    check_bypass_blocks,
    check_forms_and_input_assistance,
    check_meaningful_sequence,
    check_sensory_characteristics,
)
from a11y_audit.checks.keyboard import check_focus_order
from a11y_audit.checks.rules import (
    ERROR_PREVENTION_TRANSACTIONAL,
    FOCUS_ORDER,
    FORM_ERROR_IDENTIFICATION,
    MEANINGFUL_SEQUENCE,
    SENSORY_CHARACTERISTICS,
    SKIP_LINK,
)
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.report.builder import (
    build_manual_review_queue,
    export_jira_csv,
)


@pytest.fixture
def mem_db(tmp_path):
    conn = init_db(tmp_path / "test.db")
    scan_id = create_scan(conn, ["https://example.com"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.com")
    return conn, scan_id, page_id


def test_focus_order_positive_tabindex(mem_db):
    conn, scan_id, page_id = mem_db
    expected = [
        {"selector": "#submit", "tabIndex": 2, "html": "<button tabindex='2'>Submit</button>"},
        {"selector": "#cancel", "tabIndex": 0, "html": "<button>Cancel</button>"},
    ]
    focus_trace = []
    res = check_focus_order(focus_trace, expected, conn=conn, page_id=page_id)
    assert res["rule_id"] == FOCUS_ORDER
    assert res["result"] == "FAIL"
    assert res["criterion"] == "2.4.3"
    assert "Positive tabindex" in res["detail"]["title"]


def test_focus_order_visual_jump_needs_review(mem_db):
    conn, scan_id, page_id = mem_db
    expected = [
        {"selector": "#a", "tabIndex": 0},
        {"selector": "#b", "tabIndex": 0},
    ]
    focus_trace = [
        {"path": "#a", "bounding_box": {"x": 50, "y": 600, "width": 100, "height": 30}},
        {"path": "#b", "bounding_box": {"x": 50, "y": 100, "width": 100, "height": 30}},
    ]
    res = check_focus_order(focus_trace, expected, conn=conn, page_id=page_id)
    assert res["rule_id"] == FOCUS_ORDER
    assert res["result"] == "NEEDS_REVIEW"
    assert "jump" in res["detail"]["title"].lower()


def test_focus_order_normal_pass(mem_db):
    conn, scan_id, page_id = mem_db
    expected = [{"selector": "#a", "tabIndex": 0}, {"selector": "#b", "tabIndex": 0}]
    focus_trace = [
        {"path": "#a", "bounding_box": {"x": 50, "y": 100, "width": 100, "height": 30}},
        {"path": "#b", "bounding_box": {"x": 50, "y": 150, "width": 100, "height": 30}},
    ]
    res = check_focus_order(focus_trace, expected, conn=conn, page_id=page_id)
    assert res["rule_id"] == FOCUS_ORDER
    assert res["result"] == "PASS"


def test_meaningful_sequence_detected(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "hasReorderedElements": True,
        "reorderedCount": 2,
        "snippets": [".item-2", ".item-1"],
    }
    results = check_meaningful_sequence(mock_page, conn=conn, page_id=page_id)
    assert len(results) == 1
    assert results[0]["rule_id"] == MEANINGFUL_SEQUENCE
    assert results[0]["result"] == "NEEDS_REVIEW"
    assert results[0]["criterion"] == "1.3.2"


def test_sensory_characteristics_detected(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "matches": [
            {
                "phrase": "click the red button",
                "tag": "p",
                "snippet": "Please click the red button to continue.",
            }
        ]
    }
    results = check_sensory_characteristics(mock_page, conn=conn, page_id=page_id)
    assert len(results) == 1
    assert results[0]["rule_id"] == SENSORY_CHARACTERISTICS
    assert results[0]["result"] == "NEEDS_REVIEW"
    assert results[0]["criterion"] == "1.3.3"


def test_forms_assistance_transactional(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "formCount": 1,
        "inputCount": 4,
        "hasTransactional": True,
        "transactionalKeywords": ["checkout", "payment"],
        "forms": [{"action": "/checkout", "method": "post"}],
    }
    results = check_forms_and_input_assistance(mock_page, conn=conn, page_id=page_id)
    rule_results = {r["rule_id"]: r["result"] for r in results}
    assert rule_results[ERROR_PREVENTION_TRANSACTIONAL] == "NEEDS_REVIEW"
    assert rule_results[FORM_ERROR_IDENTIFICATION] == "NEEDS_REVIEW"


def test_forms_assistance_no_forms_auto_na(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "formCount": 0,
        "inputCount": 0,
        "hasTransactional": False,
        "transactionalKeywords": [],
        "forms": [],
    }
    results = check_forms_and_input_assistance(mock_page, conn=conn, page_id=page_id)
    rule_results = {r["rule_id"]: r["result"] for r in results}
    assert rule_results[ERROR_PREVENTION_TRANSACTIONAL] == "NOT_APPLICABLE"
    assert rule_results[FORM_ERROR_IDENTIFICATION] == "NOT_APPLICABLE"


def test_bypass_blocks_skip_link_pass(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "hasSkipLink": True,
        "skipLinkHtml": "<a href='#main' class='skip-link'>Skip to content</a>",
        "hasMain": True,
        "hasNav": True,
        "hasH1": True,
    }
    results = check_bypass_blocks(mock_page, conn=conn, page_id=page_id)
    assert len(results) == 1
    assert results[0]["rule_id"] == SKIP_LINK
    assert results[0]["result"] == "PASS"
    assert results[0]["criterion"] == "2.4.1"


def test_bypass_blocks_missing_fail(mem_db):
    conn, scan_id, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "hasSkipLink": False,
        "skipLinkHtml": "",
        "hasMain": False,
        "hasNav": False,
        "hasH1": False,
    }
    results = check_bypass_blocks(mock_page, conn=conn, page_id=page_id)
    assert len(results) == 1
    assert results[0]["rule_id"] == SKIP_LINK
    assert results[0]["result"] == "FAIL"


def test_bypass_blocks_browser_failure_is_persisted_without_false_result(
    mem_db: tuple[sqlite3.Connection, int, int],
) -> None:
    """A failed browser inspection records uncertainty without inventing evidence."""
    conn, _, page_id = mem_db
    mock_page = MagicMock()
    error_detail = "synthetic-sensitive-browser-error-detail"
    mock_page.evaluate.side_effect = RuntimeError(error_detail)

    results = check_bypass_blocks(mock_page, conn=conn, page_id=page_id)

    assert len(results) == 1
    assert results[0]["result"] == "INCONCLUSIVE"
    assert results[0]["selector"] == ""
    assert results[0]["evidence_ids"] == []
    assert "finding_id" not in results[0]
    row = conn.execute(
        "SELECT rule_id, criterion, result, confidence, detail FROM check_results "
        "WHERE page_id = ?",
        (page_id,),
    ).fetchone()
    assert row["rule_id"] == SKIP_LINK
    assert row["criterion"] == "2.4.1"
    assert row["result"] == "NEEDS_REVIEW"
    assert row["confidence"] is None
    assert "Manual verification" in json.loads(row["detail"])["description"]
    assert error_detail not in row["detail"]
    assert error_detail not in json.dumps(results)
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        [],
        "unexpected browser result",
        {"interactiveCount": 0},
        {
            "hasSkipLink": False,
            "hasMain": False,
            "hasNav": False,
            "hasH1": False,
            "hasHeader": False,
            "interactiveCount": -1,
        },
        {
            "hasSkipLink": False,
            "hasMain": False,
            "hasNav": False,
            "hasH1": False,
            "hasHeader": False,
            "interactiveCount": False,
        },
        {
            "hasSkipLink": False,
            "hasMain": False,
            "hasNav": False,
            "hasH1": False,
            "interactiveCount": 0,
        },
    ],
    ids=[
        "missing",
        "empty-mapping",
        "list",
        "text",
        "missing-observations",
        "negative-count",
        "boolean-count",
        "missing-header-observation",
    ],
)
def test_bypass_blocks_unusable_payload_is_inconclusive(
    mem_db: tuple[sqlite3.Connection, int, int], payload: object
) -> None:
    """Absent or malformed observations cannot establish a pass or failure."""
    conn, _, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = payload

    results = check_bypass_blocks(mock_page, conn=conn, page_id=page_id)

    assert results[0]["result"] == "INCONCLUSIVE"
    rows = conn.execute(
        "SELECT result FROM check_results WHERE page_id = ?", (page_id,)
    ).fetchall()
    assert [row["result"] for row in rows] == ["NEEDS_REVIEW"]
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0


def test_bypass_blocks_observed_minimal_page_still_passes(
    mem_db: tuple[sqlite3.Connection, int, int],
) -> None:
    """A successful empty-page observation remains distinct from inspection failure."""
    conn, _, page_id = mem_db
    mock_page = MagicMock()
    mock_page.evaluate.return_value = {
        "hasSkipLink": False,
        "skipLinkHtml": "",
        "hasMain": False,
        "hasNav": False,
        "hasHeader": False,
        "hasH1": False,
        "interactiveCount": 0,
    }

    results = check_bypass_blocks(mock_page, conn=conn, page_id=page_id)

    assert results[0]["result"] == "PASS"
    assert "No repeated navigation" in results[0]["detail"]["description"]
    row = conn.execute(
        "SELECT result, confidence FROM check_results WHERE page_id = ?", (page_id,)
    ).fetchone()
    assert row["result"] == "PASS"
    assert row["confidence"] == 1.0
    assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0


def test_export_jira_csv(tmp_path):
    csv_file = tmp_path / "jira_export.csv"
    findings = [
        {
            "public_id": "A11Y-1234567890",
            "wcag_criterion": "1.1.1",
            "priority": "P1",
            "url": "https://example.com/page?token=secret",
            "selector": "img.hero",
            "remediation_code": '<img class="hero" alt="Company Logo">',
            "verification_status": "VERIFIED",
        },
        {
            "id": "A11Y-abcdef1234",
            "wcag_criterion": "2.4.7",
            "priority": "P2",
            "url": "https://example.com/checkout",
            "selector": "button#submit",
            "suggested_fix": "Add visible focus ring: button:focus { outline: 2px solid #000; }",
            "verification_status": "OPEN",
        },
    ]
    out_path = export_jira_csv(findings, csv_file)
    assert out_path.is_file()

    with csv_file.open("r", encoding="utf-8") as f:
        reader = list(csv.DictReader(f))
        assert len(reader) == 2
        assert reader[0]["id"] == "A11Y-1234567890"
        assert reader[0]["criterion"] == "1.1.1"
        assert reader[0]["priority"] == "P1"
        assert "token" not in reader[0]["URL(sanitized)"]
        assert reader[0]["selector"] == "img.hero"
        assert reader[0]["fix"] == '<img class="hero" alt="Company Logo">'
        assert reader[0]["verification"] == "VERIFIED"


def test_build_manual_review_queue_risk_sorted():
    inconclusive = [
        {
            "criterion": "2.4.3",
            "rule_id": "focus-order",
            "priority": "P3",
            "severity": "MEDIUM",
            "title": "Visual focus jump",
            "observed_condition": "Focus jumped 500px backwards",
            "selector": "#jump-link",
        },
        {
            "criterion": "2.1.2",
            "rule_id": "keyboard-trap",
            "priority": "P1",
            "severity": "CRITICAL",
            "title": "Potential keyboard trap",
            "observed_condition": "Focus cycles indefinitely inside widget",
            "selector": ".modal-widget",
        },
    ]
    matrix = [
        {
            "criterion": "1.3.3",
            "audit_outcome": "NEEDS_REVIEW",
            "manual_steps": ["Verify sensory text"],
        },
        {"criterion": "1.1.1", "audit_outcome": "PASS"},
    ]
    queue = build_manual_review_queue(inconclusive, matrix)
    assert len(queue) == 3
    # P1/CRITICAL must be first (HIGH)
    assert queue[0]["risk"] == "HIGH"
    assert queue[0]["criterion"] == "2.1.2"
    # MEDIUM must be next
    assert queue[1]["risk"] == "MEDIUM"
    assert queue[2]["risk"] == "MEDIUM"
    assert "indefinitely" in queue[0]["reason_undecided"]
