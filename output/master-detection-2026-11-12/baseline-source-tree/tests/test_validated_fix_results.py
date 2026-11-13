"""Fix verification requires successful deterministic results for the exact target."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from a11y_audit.ai.schemas import ValidatedFixSuggestion
from a11y_audit.remediation.validated_fix import validate_fix

RULE = "image-alt"
SELECTOR = "img.icon"
URL = "https://example.test/about"


def _fix() -> ValidatedFixSuggestion:
    return ValidatedFixSuggestion(
        fix_type="attribute",
        before='<img class="icon" src="icon.png">',
        after='<img class="icon" src="icon.png" alt="">',
        js_patch='document.querySelector("img.icon").setAttribute("alt", "");',
        explanation="Supply the known decorative image alternative.",
        risk="none",
        verification_status="unverified",
    )


def _results() -> dict[str, Any]:
    return {
        "violations": [],
        "incomplete": [],
        "passes": [{"id": RULE, "nodes": [{"target": [SELECTOR]}]}],
        "inapplicable": [],
    }


def _validate(results: Any) -> str:
    page = MagicMock()
    page.url = URL
    runner = MagicMock(return_value=results)
    fix = _fix()

    verified = validate_fix(page, URL, SELECTOR, RULE, fix, axe_runner=runner)

    page.evaluate.assert_called_once_with(fix.js_patch)
    runner.assert_called_once_with(page, rules=[RULE])
    return verified.verification_status


def test_explicit_nested_axe_node_pass_verifies_fix() -> None:
    """Actual axe JSON identifies the successful rule and its target node."""
    assert _validate(_results()) == "verified_by_rescan"


@pytest.mark.parametrize("category", ["violations", "incomplete"])
def test_unresolved_nested_target_blocks_verification_even_beside_pass(category: str) -> None:
    """A remaining violation or incomplete result cannot become verified."""
    results = _results()
    results[category] = [{"id": RULE, "nodes": [{"target": [SELECTOR]}]}]

    assert _validate(results) == "unverified"


@pytest.mark.parametrize("category", ["violations", "incomplete"])
def test_another_targets_result_does_not_override_explicit_target_pass(category: str) -> None:
    """Each node is evaluated separately even when the rule is shared."""
    results = _results()
    results[category] = [{"id": RULE, "nodes": [{"target": ["img.other"]}]}]

    assert _validate(results) == "verified_by_rescan"


@pytest.mark.parametrize(
    "results",
    [None, [], {}, {"violations": []}, MagicMock(violations=[])],
)
def test_unknown_or_missing_execution_results_stay_unverified(results: Any) -> None:
    """Empty results and the old violations-only fake prove no successful execution."""
    assert _validate(results) == "unverified"


@pytest.mark.parametrize("category", ["violations", "incomplete", "passes", "inapplicable"])
def test_missing_result_bucket_does_not_verify(category: str) -> None:
    """All deterministic outcome categories must be available for verification."""
    results = _results()
    del results[category]

    assert _validate(results) == "unverified"


@pytest.mark.parametrize(
    "passing_entry",
    [
        None,
        {"id": RULE},
        {"id": RULE, "nodes": None},
        {"id": RULE, "nodes": []},
        {"id": RULE, "nodes": [None]},
        {"id": RULE, "nodes": [{}]},
        {"id": RULE, "nodes": [{"target": SELECTOR}]},
        {"id": RULE, "nodes": [{"target": []}]},
        {"id": RULE, "nodes": [{"target": [None]}]},
        {"id": "", "nodes": [{"target": [SELECTOR]}]},
        {"id": RULE, "nodes": [{"target": [SELECTOR, 1]}]},
    ],
)
def test_malformed_positive_results_stay_unverified(passing_entry: Any) -> None:
    """Malformed success data cannot substitute for a recorded deterministic pass."""
    results = _results()
    results["passes"] = [passing_entry]

    assert _validate(results) == "unverified"


@pytest.mark.parametrize(
    ("rule", "target"),
    [
        ("button-name", [SELECTOR]),
        (RULE, ["img.other"]),
        (RULE, ["iframe", SELECTOR]),
        (RULE, [["#shadow-root", SELECTOR]]),
    ],
)
def test_success_must_match_rule_and_full_target_path(rule: str, target: list[Any]) -> None:
    """A success elsewhere, including another frame, cannot verify this selector."""
    results = _results()
    results["passes"] = [{"id": rule, "nodes": [{"target": target}]}]

    assert _validate(results) == "unverified"


def test_inapplicable_rule_does_not_prove_target_passed() -> None:
    """An unexecuted target cannot be verified from an inapplicable rule."""
    results = _results()
    results["passes"] = []
    results["inapplicable"] = [{"id": RULE, "nodes": []}]

    assert _validate(results) == "unverified"


def test_explicit_runner_error_cannot_verify_a_pass() -> None:
    results = _results()
    results["error"] = "Axe execution failed"

    assert _validate(results) == "unverified"


@pytest.mark.parametrize("hit_test", [None, 0, "", [], True, False])
def test_focus_visibility_requires_explicit_boolean_false(hit_test: Any) -> None:
    """Missing focus hit-test output must not be coerced to a successful result."""
    page = MagicMock()
    page.url = URL
    page.locator.return_value.first.count.return_value = 1
    page.locator.return_value.first.is_visible.return_value = True
    page.evaluate.side_effect = [None, hit_test]

    result = validate_fix(page, URL, SELECTOR, "focus-not-obscured", _fix())

    expected = "verified_by_rescan" if hit_test is False else "unverified"
    assert result.verification_status == expected


def test_without_retest_runner_fix_remains_unverified() -> None:
    page = MagicMock()
    page.url = URL

    result = validate_fix(page, URL, SELECTOR, RULE, _fix())

    assert result.verification_status == "unverified"
