"""Decision table, finding grouping, severity, and metric tests."""

import sqlite3

import pytest

from a11y_audit.ai.schemas import AIDecision
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.decision.engine import (
    DecisionEngine,
    DecisionInput,
    resolve_decision,
)
from a11y_audit.decision.fingerprint import finding_fingerprint, normalize_selector
from a11y_audit.decision.severity import calculate_severity


def ai_decision(
    *,
    decision: str = "FAIL",
    confidence: float = 0.96,
    criterion: str = "1.1.1",
) -> AIDecision:
    """Create a valid contextual decision for tests."""
    return AIDecision(
        decision=decision,
        confidence=confidence,
        criterion=criterion,
        severity="HIGH",
        reason="The candidate fails in context.",
        evidence_refs=["evidence:1"],
        evidence=["Stored evidence supports the decision."],
        remediation={"description": "Fix the issue.", "code": None},
    )


@pytest.mark.parametrize(
    ("item", "expected"),
    [
        (DecisionInput("r", "1.1.1", False), "NOT_APPLICABLE"),
        (DecisionInput("r", "1.1.1", True, deterministic_result="FAIL"), "FAIL"),
        (DecisionInput("r", "1.1.1", True, deterministic_result="PASS"), "PASS"),
        (DecisionInput("r", "1.1.1", True), "INCONCLUSIVE"),
        (DecisionInput("r", "1.1.1", True, ai_decision=ai_decision()), "FAIL"),
        (
            DecisionInput("r", "1.1.1", True, ai_decision=ai_decision(confidence=0.5)),
            "INCONCLUSIVE",
        ),
        (
            DecisionInput("r", "1.1.1", True, ai_decision=ai_decision(), evidence_refs_valid=False),
            "INCONCLUSIVE",
        ),
        (
            DecisionInput("r", "1.1.1", True, ai_decision=ai_decision(criterion="2.4.4")),
            "INCONCLUSIVE",
        ),
    ],
)
def test_decision_table_branches(item: DecisionInput, expected: str):
    """Every section 13.1 precedence branch produces the required state."""
    assert resolve_decision(item).result == expected


def test_same_defect_on_ten_pages_is_one_finding_with_ten_occurrences(tmp_path):
    """Fingerprint grouping consolidates repeated template defects."""
    conn: sqlite3.Connection = init_db(tmp_path / "findings.db")
    scan_id = create_scan(
        conn,
        [f"https://example.test/{index}" for index in range(10)],
        {"target_criteria": ["1.1.1", "2.4.4"]},
        "output",
    )
    engine = DecisionEngine(conn, year=2026)
    item = DecisionInput(
        "image-alt-quality",
        "1.1.1",
        True,
        deterministic_result="FAIL",
        component_id="site-header",
        template_id="home-template",
        selector="img.logo:nth-of-type(1)",
        title="Image alternative text",
        wcag_level="A",
        user_impact="blocks",
        critical_journey=True,
    )
    for index in range(10):
        page_id = create_page(conn, scan_id, f"https://example.test/{index}")
        engine.evaluate(page_id, item)

    rows = conn.execute("SELECT public_id, occurrence_count FROM findings").fetchall()
    assert len(rows) == 1
    assert rows[0]["public_id"] == "A11Y-2026-000001"
    assert rows[0]["occurrence_count"] == 10
    conn.close()


def test_metrics_match_section_13_4(tmp_path):
    """Pass rate excludes inconclusive and not-applicable checks; coverage uses criteria."""
    conn: sqlite3.Connection = init_db(tmp_path / "metrics.db")
    scan_id = create_scan(
        conn,
        ["https://example.test"],
        {"target_criteria": ["1.1.1", "2.4.4", "2.5.8", "3.3.3"]},
        "output",
    )
    page_id = create_page(conn, scan_id, "https://example.test")
    engine = DecisionEngine(conn, year=2026)
    engine.evaluate(page_id, DecisionInput("a", "1.1.1", True, deterministic_result="PASS"))
    engine.evaluate(page_id, DecisionInput("b", "2.4.4", True, deterministic_result="FAIL"))
    engine.evaluate(page_id, DecisionInput("c", "2.5.8", True))
    engine.evaluate(page_id, DecisionInput("d", "3.3.3", False))

    metrics = engine.metrics(scan_id)
    assert metrics["automated_pass_rate"] == pytest.approx(0.5)
    assert metrics["automated_coverage"] == pytest.approx(0.75)
    assert metrics["inconclusive_count"] == 1
    assert metrics["not_applicable_count"] == 1
    conn.close()


def test_fingerprint_and_severity_are_stable():
    """Selectors normalize and severity weights reflect impact and journey."""
    assert normalize_selector(" IMG:nth-of-type(2) ") == "img:nth-*"
    assert finding_fingerprint("RULE", "img:nth-of-type(2)", "header") == (
        finding_fingerprint("rule", "img:nth-of-type(9)", "header")
    )
    low, low_score = calculate_severity(
        wcag_level="A", user_impact="minor", critical_journey=False, occurrences=1
    )
    high, high_score = calculate_severity(
        wcag_level="AA", user_impact="blocks", critical_journey=True, occurrences=10
    )
    assert low == "MEDIUM"
    assert high in {"HIGH", "CRITICAL"}
    assert high_score > low_score
