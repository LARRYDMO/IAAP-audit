"""Tests for contextual AI pre-filtering, evidence validation, and caching."""

import logging
import sqlite3
from pathlib import Path

from a11y_audit.ai.analyzers import AIAnalyzers
from a11y_audit.ai.schemas import AIDecision
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_evidence, create_page, create_scan


class FakeClient:
    """Deterministic client double that records model calls."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, bool]] = []

    def decide(self, system: str, user: str, *, vision: bool = False) -> AIDecision:
        self.calls.append((system, user, vision))
        return AIDecision(
            decision="PASS",
            confidence=0.99,
            criterion="1.1.1" if "alt-text" in user else "2.4.4",
            severity="INFO",
            reason="Context is sufficient.",
            evidence_refs=["evidence:1"],
            evidence=["Reviewed compact evidence package."],
            remediation={"description": "No remediation required.", "code": None},
        )


def _evidence_db(tmp_path: Path) -> tuple[sqlite3.Connection, int]:
    conn = init_db(tmp_path / "ai.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, "output")
    page_id = create_page(conn, scan_id, "https://example.test")
    add_evidence(conn, "dom_snippet", page_id=page_id, content="<img alt='A chart'>")
    return conn, page_id


def _alt(selector: str, result: str = "INCONCLUSIVE") -> dict[str, str]:
    return {
        "tag": "img",
        "alt": "A chart",
        "selector": selector,
        "element_html": '<img alt="A chart">',
        "parent_context": "<main>...</main>",
        "a11y_tree_entry": '{"role":"image","name":"A chart"}',
        "deterministic_result": result,
        "deterministic_results": "axe did not judge semantic quality",
        "evidence_refs": ["evidence:1"],
    }


def test_prefilter_skips_deterministically_decided_elements_and_caches(tmp_path: Path):
    """Only undecided candidates call the model, and repeated evidence is cached."""
    conn, page_id = _evidence_db(tmp_path)
    client = FakeClient()
    analyzer = AIAnalyzers(client, conn)
    elements = [_alt("#one"), _alt("#two", "FAIL"), _alt("#three")]

    first = analyzer.analyze_page(page_id, alt_elements=elements)
    second = analyzer.analyze_page(page_id, alt_elements=elements)

    assert len(client.calls) == 2
    assert len(first["alt_text"]) == 2
    assert len(second["alt_text"]) == 2
    assert analyzer.stats.pages == 2
    assert analyzer.stats.candidates == 4
    assert analyzer.stats.cache_hits == 2
    conn.close()


def test_invalid_evidence_reference_is_inconclusive(tmp_path: Path):
    """A model citation outside stored evidence cannot produce a usable decision."""
    conn, page_id = _evidence_db(tmp_path)
    client = FakeClient()
    analyzer = AIAnalyzers(client, conn)
    element = _alt("#one")
    element["evidence_refs"] = ["evidence:999"]
    result = analyzer.analyze_alt_text(page_id, [element])[0]

    assert result.decision == "INCONCLUSIVE"
    assert client.calls == []
    row = conn.execute("SELECT evidence_rejected, final_state FROM ai_runs").fetchone()
    assert row["evidence_rejected"] == 1
    assert row["final_state"] == "INCONCLUSIVE"
    conn.close()


def test_ai_run_telemetry_stores_flags_and_hides_raw_output_by_default(tmp_path: Path):
    """Production analyzer telemetry stores decisions without raw page/model output."""
    conn, page_id = _evidence_db(tmp_path)
    analyzer = AIAnalyzers(FakeClient(), conn)
    analyzer.analyze_alt_text(page_id, [_alt("#one")])
    row = conn.execute(
        "SELECT model_name, parsed_decision, original_decision, original_confidence, "
        "raw_model_output, latency_seconds "
        "FROM ai_runs"
    ).fetchone()
    assert row["model_name"] == "unknown"
    assert '"decision":"PASS"' in row["parsed_decision"]
    assert '"decision":"PASS"' in row["original_decision"]
    assert row["original_confidence"] == 0.99
    assert row["raw_model_output"] is None
    assert row["latency_seconds"] == 0.0
    conn.close()


def test_low_confidence_telemetry_keeps_original_decision_and_final_state(tmp_path: Path):
    """Confidence gating preserves the model result separately from final state."""
    conn, page_id = _evidence_db(tmp_path)
    client = FakeClient()
    original = client.decide

    def low_confidence(system, user, vision=False):
        return original(system, user, vision=vision).model_copy(
            update={"decision": "FAIL", "confidence": 0.2}
        )

    client.decide = low_confidence
    analyzer = AIAnalyzers(client, conn, confidence_threshold=0.85)
    result = analyzer.analyze_alt_text(page_id, [_alt("#one")])[0]
    row = conn.execute(
        "SELECT original_decision, original_confidence, final_state FROM ai_runs"
    ).fetchone()
    assert result.decision == "INCONCLUSIVE"
    assert '"decision":"FAIL"' in row["original_decision"]
    assert row["original_confidence"] == 0.2
    assert row["final_state"] == "INCONCLUSIVE"
    conn.close()


def test_page_log_reports_call_reduction(tmp_path: Path, caplog):
    """Page-level logs expose candidate reduction and elapsed time."""
    conn, page_id = _evidence_db(tmp_path)
    client = FakeClient()
    analyzer = AIAnalyzers(client, conn)
    with caplog.at_level(logging.INFO, logger="a11y_audit.ai.analyzers"):
        analyzer.analyze_page(page_id, alt_elements=[_alt("#one")])
    assert "ai_page" in caplog.text
    assert "calls=1" in caplog.text
    assert "elapsed_seconds=" in caplog.text
    conn.close()


def test_stats_tracks_ai_and_recommendation_time_separately(tmp_path: Path):
    """Analysis stats track AI analysis time and recommendation time separately."""
    from a11y_audit.ai.analyzers import AnalysisStats

    stats = AnalysisStats()
    stats.ai_elapsed_seconds = 1.5
    stats.recommendation_elapsed_seconds = 2.3
    stats.llm_calls = 5

    assert stats.ai_elapsed_seconds == 1.5
    assert stats.recommendation_elapsed_seconds == 2.3
    assert stats.llm_calls == 5
    # These should be separate fields
    assert stats.ai_elapsed_seconds != stats.recommendation_elapsed_seconds
