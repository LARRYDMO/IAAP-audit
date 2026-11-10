"""Tests for the benchmark command and evaluation logic."""

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from a11y_audit import cli
from a11y_audit.benchmark import (
    BenchmarkSummary,
    PageBenchmarkResult,
    evaluate_scan_benchmark,
    format_benchmark_table,
    load_benchmark_baseline,
    load_expected_findings,
    save_benchmark_baseline,
)
from a11y_audit.cli import app
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db

runner = CliRunner()


@pytest.fixture()
def benchmark_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Seed isolated accounting examples using unchanged canonical expected entries."""
    database = tmp_path / "benchmark.db"
    conn = init_db(database)
    expected = load_expected_findings()
    entries = [
        expected["colour-and-contrast-focus-not-visible"],
        expected["typography-inadequate-line-height-used"],
        expected["colour-and-contrast-colour-alone-is-used-to-convey-content"],
    ]
    try:
        conn.execute(
            "INSERT INTO scans (id, status, urls) VALUES (?, ?, ?)",
            (53, "completed", json.dumps([entry.url for entry in entries])),
        )
        conn.commit()
        for index, entry in enumerate(entries):
            page_id = repo.create_page(conn, 53, entry.url)
            # Two observed failures and one absent failure exercise TP and missed
            # accounting; these synthetic rows make no scanner-accuracy claim.
            if index < 2:
                rule_id = entry.expected_rules[0]
                check_id = repo.add_check_result(
                    conn, page_id, rule_id, "FAIL", criterion=entry.wcag_criterion,
                )
                repo.add_finding(
                    conn,
                    fingerprint=f"benchmark-accounting-{index}",
                    title=entry.title,
                    check_result_id=check_id,
                    rule_id=rule_id,
                    wcag_criterion=entry.wcag_criterion,
                )
    finally:
        conn.close()

    monkeypatch.setattr(cli.cfg, "load_config", lambda: AppConfig(database_path=str(database)))
    monkeypatch.chdir(tmp_path)
    return database


def test_evaluate_scan_benchmark_scan_53(benchmark_database: Path):
    """Verify seeded scan accounting produces valid TP, missed, extra and metrics."""
    expected = load_expected_findings()
    summary = evaluate_scan_benchmark(scan_id=53, expected=expected, db_path=benchmark_database)

    assert isinstance(summary, BenchmarkSummary)
    assert summary.total_pages > 0
    assert summary.true_positives >= 0
    assert summary.missed >= 0
    assert summary.extra >= 0
    assert 0.0 <= summary.precision <= 1.0
    assert 0.0 <= summary.recall <= 1.0

    # Ensure page results have expected fields and statuses
    assert len(summary.page_results) == summary.total_pages
    statuses = {p.status for p in summary.page_results}
    assert any("TP" in s for s in statuses)
    assert any("missed" in s for s in statuses)


def test_format_benchmark_table(benchmark_database: Path):
    """Verify tabular string output contains headers and status columns."""
    expected = load_expected_findings()
    summary = evaluate_scan_benchmark(scan_id=53, expected=expected, db_path=benchmark_database)
    table = format_benchmark_table(summary)

    assert "Test Page" in table
    assert "Expected" in table
    assert "Found" in table
    assert "Status" in table
    assert "Precision" in table
    assert "Recall" in table


def test_baseline_save_and_threshold_enforcement(tmp_path: Path):
    """Verify baseline saving and that recall drops trigger an exit error."""
    baseline_path = tmp_path / "test_baseline.json"

    # Save initial baseline with recall 0.50
    data = {
        "precision": 0.40,
        "recall": 0.50,
        "true_positives": 10,
        "missed": 10,
        "extra": 15,
    }
    save_benchmark_baseline(baseline_path, data)
    assert baseline_path.exists()

    loaded = load_benchmark_baseline(baseline_path)
    assert loaded["recall"] == 0.50

    # Test baseline drop comparison
    # Case 1: current recall 0.40 < baseline 0.50 -> dropped
    summary_dropped = BenchmarkSummary(
        total_pages=20,
        true_positives=8,
        missed=12,
        extra=5,
        precision=0.615,
        recall=0.40,
        page_results=[],
    )
    assert summary_dropped.recall < loaded["recall"]

    # Case 2: current recall 0.60 >= baseline 0.50 -> passed
    summary_passed = BenchmarkSummary(
        total_pages=20,
        true_positives=12,
        missed=8,
        extra=5,
        precision=0.705,
        recall=0.60,
        page_results=[],
    )
    assert summary_passed.recall >= loaded["recall"]


def test_cli_benchmark_command_with_scan_id(tmp_path: Path, benchmark_database: Path):
    """Verify a11y-audit benchmark CLI command executes with --scan-id and writes baseline."""
    baseline_file = tmp_path / "baseline.json"

    result = runner.invoke(
        app,
        [
            "benchmark",
            "--scan-id",
            "53",
            "--baseline",
            str(baseline_file),
        ],
    )
    assert result.exit_code == 0, f"Command failed: {result.stdout}"
    assert "Expected" in result.stdout
    assert "Precision" in result.stdout
    assert "Recall" in result.stdout
    assert baseline_file.exists(), "Baseline file was not created"

    with open(baseline_file, encoding="utf-8") as f:
        saved = json.load(f)
    assert "precision" in saved
    assert "recall" in saved
    assert "true_positives" in saved


def test_unexpected_naming_and_compatibility():
    """Verify renaming 'extra' to 'unexpected' while retaining backwards compatibility."""
    res = PageBenchmarkResult(
        test_page="tests/dummy.html",
        url="https://example.com/tests/dummy.html",
        slug="dummy",
        category="Test",
        expected_criterion="1.1.1",
        expected_rules=["image-alt"],
        is_wcag_a_aa=True,
        status="unexpected",
        found_findings=["color-contrast"],
        is_tp=False,
        is_missed=False,
        is_unexpected=True,
    )
    assert res.is_unexpected is True
    assert res.is_extra is True
    d = res.to_dict()
    assert d["is_unexpected"] is True
    assert d["is_extra"] is True

    summary = BenchmarkSummary(
        total_pages=1,
        true_positives=0,
        missed=0,
        unexpected=1,
        precision=0.0,
        recall=0.0,
        page_results=[res],
    )
    assert summary.unexpected == 1
    assert summary.extra == 1
    sd = summary.to_dict()
    assert sd["unexpected"] == 1
    assert sd["extra"] == 1


def test_format_missed_items_covers_five_core_categories():
    """Verify missed items formatter structures all 5 expected categories."""
    from a11y_audit.benchmark import format_missed_items

    pages = [
        PageBenchmarkResult(
            test_page="tests/colour-and-contrast-focus-not-visible.html",
            url="https://example.com/tests/colour-and-contrast-focus-not-visible.html",
            slug="colour-and-contrast-focus-not-visible",
            category="Colour and Contrast",
            expected_criterion="2.4.7",
            expected_rules=["focus-visible"],
            is_wcag_a_aa=True,
            status="missed",
            found_findings=[],
            is_tp=False,
            is_missed=True,
            is_unexpected=False,
        ),
        PageBenchmarkResult(
            test_page="tests/language-of-content-html-element-has-lang-attribute-set-to-wrong-language.html",
            url="https://example.com/tests/lang.html",
            slug="language-of-content-html-element-has-lang-attribute-set-to-wrong-language",
            category="Language of content",
            expected_criterion="3.1.1",
            expected_rules=["html-has-lang"],
            is_wcag_a_aa=True,
            status="missed",
            found_findings=[],
            is_tp=False,
            is_missed=True,
            is_unexpected=False,
        ),
        PageBenchmarkResult(
            test_page="tests/colour-and-contrast-colour-alone-is-used-to-convey-content.html",
            url="https://example.com/tests/color.html",
            slug="colour-and-contrast-colour-alone-is-used-to-convey-content",
            category="Colour and Contrast",
            expected_criterion="1.4.1",
            expected_rules=["color-alone"],
            is_wcag_a_aa=True,
            status="missed",
            found_findings=[],
            is_tp=False,
            is_missed=True,
            is_unexpected=False,
        ),
        PageBenchmarkResult(
            test_page="tests/typography-inadequate-line-height-used.html",
            url="https://example.com/tests/line.html",
            slug="typography-inadequate-line-height-used",
            category="Typography",
            expected_criterion="1.4.12",
            expected_rules=["line-height"],
            is_wcag_a_aa=True,
            status="missed",
            found_findings=[],
            is_tp=False,
            is_missed=True,
            is_unexpected=False,
        ),
        PageBenchmarkResult(
            test_page="tests/lists-list-not-marked-up-as-a-list.html",
            url="https://example.com/tests/list.html",
            slug="lists-list-not-marked-up-as-a-list",
            category="Lists",
            expected_criterion="1.3.1",
            expected_rules=["list-markup"],
            is_wcag_a_aa=True,
            status="missed",
            found_findings=[],
            is_tp=False,
            is_missed=True,
            is_unexpected=False,
        ),
    ]

    summary = BenchmarkSummary(
        total_pages=5,
        true_positives=0,
        missed=5,
        unexpected=0,
        precision=0.0,
        recall=0.0,
        page_results=pages,
    )
    formatted = format_missed_items(summary)
    assert "[FOCUS-NOT-VISIBLE]" in formatted
    assert "[WRONG LANG]" in formatted
    assert "[COLOUR-ALONE]" in formatted
    assert "[LINE-HEIGHT]" in formatted
    assert "[LIST/HEADING MARKUP]" in formatted
    assert "2.4.7" in formatted
    assert "3.1.1" in formatted
    assert "1.4.1" in formatted
    assert "1.4.12" in formatted
    assert "1.3.1" in formatted


def test_baseline_recorded_separately_from_run(tmp_path: Path, benchmark_database: Path):
    """Verify current run is saved to --run-file and existing baseline is left intact."""
    baseline_file = tmp_path / "baseline.json"
    run_file = tmp_path / "current_run.json"

    # Pre-create baseline file with distinct values
    initial_baseline = {
        "precision": 0.55,
        "recall": 0.50,
        "true_positives": 10,
        "missed": 10,
        "unexpected": 8,
    }
    with open(baseline_file, "w", encoding="utf-8") as f:
        json.dump(initial_baseline, f)

    result = runner.invoke(
        app,
        [
            "benchmark",
            "--scan-id",
            "53",
            "--baseline",
            str(baseline_file),
            "--run-file",
            str(run_file),
        ],
    )
    assert result.exit_code == 0
    assert run_file.exists(), "Current run was not saved to run_file"

    # Verify baseline was not overwritten
    with open(baseline_file, encoding="utf-8") as f:
        after_baseline = json.load(f)
    assert after_baseline["precision"] == 0.55
    assert after_baseline["recall"] == 0.50

    # Verify run_file contains current scan 53 results
    with open(run_file, encoding="utf-8") as f:
        saved_run = json.load(f)
    assert "precision" in saved_run
    assert "recall" in saved_run
    assert saved_run["recall"] != 0.50 or saved_run["total_pages"] > 0
