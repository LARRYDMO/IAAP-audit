"""Explicit, label-driven benchmark metric definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

State = Literal["PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE"]


@dataclass(frozen=True)
class LabeledOutcome:
    """One human-reviewed label matched to one observed result."""

    expected: State
    actual: State


def classify_outcome(outcome: LabeledOutcome) -> tuple[int, int, int]:
    """Return true-positive, false-positive, and false-negative indicators.

    FAIL is the positive class. INCONCLUSIVE is treated as not-detected for
    recall and is reported separately by ``summarize_outcomes``.
    """
    expected_fail = outcome.expected == "FAIL"
    actual_fail = outcome.actual == "FAIL"
    true_positive = int(expected_fail and actual_fail)
    false_positive = int(not expected_fail and actual_fail)
    false_negative = int(expected_fail and not actual_fail)
    return true_positive, false_positive, false_negative


def summarize_outcomes(outcomes: list[LabeledOutcome]) -> dict[str, float | int]:
    """Compute precision, recall, and INCONCLUSIVE rate from matched labels."""
    true_positive = false_positive = false_negative = inconclusive = 0
    for outcome in outcomes:
        tp, fp, fn = classify_outcome(outcome)
        true_positive += tp
        false_positive += fp
        false_negative += fn
        inconclusive += int(outcome.actual == "INCONCLUSIVE")
    detected = true_positive + false_positive
    labeled = len(outcomes)
    return {
        "labeled": labeled,
        "true_positive": true_positive,
        "false_positive": false_positive,
        "false_negative": false_negative,
        "inconclusive": inconclusive,
        "precision": true_positive / detected if detected else 1.0,
        "recall": true_positive / (true_positive + false_negative)
        if true_positive + false_negative
        else 1.0,
        "inconclusive_rate": inconclusive / labeled if labeled else 0.0,
    }


def summarize_gated_and_original(
    outcomes: list[LabeledOutcome],
    original_outcomes: list[LabeledOutcome],
) -> dict[str, dict[str, float | int]]:
    """Report model accuracy before confidence gating and after gating."""
    return {
        "before_gating": summarize_outcomes(original_outcomes),
        "after_gating": summarize_outcomes(outcomes),
    }
