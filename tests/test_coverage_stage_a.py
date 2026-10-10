"""Stage A coverage and execution-record guarantees."""

import sqlite3
from pathlib import Path

from a11y_audit.ai.analyzers import AIAnalyzers
from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.checks.behavioral import check_presentation
from a11y_audit.coverage.matrix import build_matrix, load_criteria
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan


class _AxePage:
    """Small page double returning deterministic axe result groups."""

    def __init__(self, results: dict) -> None:
        self.results = results

    def add_script_tag(self, *, content: str) -> None:
        """Accept the vendored script injection."""

    def evaluate(self, script: str, tags: list[str]) -> dict:
        """Return the configured axe result groups."""
        return self.results


def _scan_db(tmp_path: Path) -> tuple[sqlite3.Connection, int, int]:
    conn = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")
    return conn, scan_id, page_id


def test_inventory_has_unique_official_a_aa_criteria() -> None:
    """Every inventory entry is unique and points to the official WCAG source."""
    criteria = load_criteria()
    ids = [item["id"] for item in criteria]
    assert len(ids) == len(set(ids))
    assert all(item["source_url"].startswith("https://www.w3.org/TR/WCAG22/#") for item in criteria)
    assert sum(item["level"] == "A" for item in criteria) == 31
    assert sum(item["level"] == "AA" for item in criteria) == 24


def test_axe_pass_and_inapplicable_are_execution_records(tmp_path: Path) -> None:
    """Clean axe outcomes are persisted and contribute to configured coverage."""
    conn, scan_id, page_id = _scan_db(tmp_path)
    run_axe(
        _AxePage(
            {
                "violations": [],
                "incomplete": [],
                "passes": [
                    {"id": "image-alt", "tags": ["wcag111"], "nodes": []},
                ],
                "inapplicable": [
                    {"id": "label", "tags": ["wcag131"], "nodes": []},
                ],
            }
        ),
        conn,
        page_id,
    )
    rows = conn.execute(
        "SELECT rule_id, criterion, result FROM check_results WHERE page_id = ?",
        (page_id,),
    ).fetchall()
    assert {(row["rule_id"], row["criterion"], row["result"]) for row in rows} == {
        ("image-alt", "1.1.1", "PASS"),
        ("label", "1.3.1", "NOT_APPLICABLE"),
    }
    matrix = build_matrix(conn, scan_id)
    by_id = {item["criterion"]: item for item in matrix}
    assert by_id["1.1.1"]["status"] == "TESTED_PARTIAL"
    assert by_id["1.3.1"]["status"] == "TESTED_PARTIAL"


def test_axe_criteria_are_derived_from_all_wcag_tags(tmp_path: Path) -> None:
    """Axe tags such as wcag1410 map to dotted WCAG criterion IDs."""
    conn, _, page_id = _scan_db(tmp_path)
    run_axe(
        _AxePage(
            {
                "violations": [],
                "incomplete": [
                    {"id": "layout-rule", "tags": ["wcag1410", "wcag22aa"], "nodes": []},
                ],
                "passes": [],
                "inapplicable": [],
            }
        ),
        conn,
        page_id,
    )
    row = conn.execute(
        "SELECT criterion FROM check_results WHERE rule_id = 'layout-rule'"
    ).fetchone()
    assert row["criterion"] == "1.4.10"


def test_reduced_motion_and_forced_colors_are_manual_only(tmp_path: Path) -> None:
    """Platform-specific presentation checks never create execution rows."""
    conn, _, page_id = _scan_db(tmp_path)
    results = check_presentation(
        type(
            "Page",
            (),
            {
                "viewport_size": {"width": 800, "height": 600},
                "set_viewport_size": lambda self, value: None,
                "evaluate": lambda self, script: False,
                "add_style_tag": lambda self, content: None,
            },
        )(),
        conn,
        page_id,
    )
    assert {item["rule_id"] for item in results} == {"reflow", "resize-text", "text-spacing"}
    assert conn.execute(
        "SELECT COUNT(*) FROM check_results WHERE rule_id IN ('reduced-motion', 'forced-colors')"
    ).fetchone()[0] == 0


def test_vision_candidates_without_image_payload_are_skipped() -> None:
    """Vision analyzers do not claim execution when no image is attached to the request."""
    class Client:
        class Config:
            vision_model = "configured-vision-model"

        config = Config()

        def decide_with_metadata(self, *args, **kwargs):
            raise AssertionError("vision model must not be called without an attached image")

    analyzer = AIAnalyzers(Client())
    result = analyzer.analyze_page(
        None,
        image_text_elements=[
            {
                "tag": "img",
                "element_html": "<img alt='text'>",
                "evidence_refs": ["evidence:1"],
                "vision": True,
            }
        ],
    )
    assert result["images_of_text"] == []
    assert analyzer.stats.llm_calls == 0
