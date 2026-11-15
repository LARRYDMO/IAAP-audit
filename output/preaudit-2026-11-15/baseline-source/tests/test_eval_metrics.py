"""Tests for the benchmark metric definitions."""

from eval.metrics import LabeledOutcome, summarize_outcomes
from eval.run_eval import _match


def test_fail_positive_metrics_hand_computed() -> None:
    """Two expected failures and two passes produce the documented counts."""
    outcomes = [
        LabeledOutcome("FAIL", "FAIL"),
        LabeledOutcome("FAIL", "INCONCLUSIVE"),
        LabeledOutcome("PASS", "FAIL"),
        LabeledOutcome("PASS", "PASS"),
    ]
    summary = summarize_outcomes(outcomes)
    assert summary["true_positive"] == 1
    assert summary["false_positive"] == 1
    assert summary["false_negative"] == 1
    assert summary["inconclusive"] == 1
    assert summary["precision"] == 0.5
    assert summary["recall"] == 0.5
    assert summary["inconclusive_rate"] == 0.25


def test_duplicate_results_use_worst_state_and_compare_gating() -> None:
    """Duplicate observations collapse deterministically to the worst state."""
    labels = [
        {
            "fixture_file": "page.html",
            "selector": "#target",
            "criterion": "1.1.1",
            "expected_state": "FAIL",
            "human_reviewed": True,
        }
    ]
    records = [
        {
            "fixture_file": "page.html",
            "selector": "#target",
            "criterion": "1.1.1",
            "actual": "PASS",
            "original_state": "FAIL",
            "category": "AI",
            "model_output": None,
            "reason": "",
            "flags": {},
        },
        {
            "fixture_file": "page.html",
            "selector": "#target",
            "criterion": "1.1.1",
            "actual": "INCONCLUSIVE",
            "original_state": "FAIL",
            "category": "AI",
            "model_output": None,
            "reason": "",
            "flags": {},
        },
    ]
    result = _match(labels, records)
    assert result["cases"][0]["actual"] == "INCONCLUSIVE"
    assert result["cases"][0]["original_state"] == "FAIL"
    assert result["cases"][0]["duplicate_count"] == 2
    assert result["metrics"]["false_negative"] == 1
    assert result["model_metrics_before_gating"]["true_positive"] == 1


def test_worst_state_ordering_is_correct() -> None:
    """Verify the severity ordering: PASS < NOT_APPLICABLE < INCONCLUSIVE < FAIL."""
    from eval.run_eval import _worst_state

    assert _worst_state(["PASS", "FAIL"]) == "FAIL"
    assert _worst_state(["PASS", "INCONCLUSIVE"]) == "INCONCLUSIVE"
    assert _worst_state(["NOT_APPLICABLE", "FAIL"]) == "FAIL"
    assert _worst_state(["INCONCLUSIVE", "FAIL"]) == "FAIL"
    assert _worst_state(["PASS", "NOT_APPLICABLE"]) == "NOT_APPLICABLE"
    assert _worst_state(["PASS", "INCONCLUSIVE", "FAIL"]) == "FAIL"
    assert _worst_state(["NOT_APPLICABLE", "INCONCLUSIVE"]) == "INCONCLUSIVE"
