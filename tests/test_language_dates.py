"""Regression tests for calendar labels in WCAG 3.1.2 language reviews."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import langdetect
import pytest
from jinja2 import DictLoader, Environment

from a11y_audit import language_dates
from a11y_audit.checks import language_detector
from a11y_audit.checks.semantic import check_page_language
from a11y_audit.report.readable_projection import project_readable_presentation


def test_concurrent_first_detection_waits_for_complete_profiles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Parallel PDF and page checks can safely share a cold language detector."""
    from langdetect import detector_factory

    monkeypatch.setattr(detector_factory, "_factory", None)
    ready = Barrier(5)
    sample = "This paragraph is written in English and has several words in it."

    def detect(worker: int) -> str:
        ready.wait(timeout=10)
        detector = language_detector()
        return detector.detect(sample) if worker % 2 else detector.detect_langs(sample)[0].lang

    with ThreadPoolExecutor(max_workers=5) as workers:
        assert list(workers.map(detect, range(5))) == ["en"] * 5


@pytest.mark.parametrize(
    "label", ["April 8, 2025", "March 26, 2025", "March 18, 2025", "Tue, 8 Apr. 2025"]
)
def test_date_not_sent_to_detector(label: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip stand-alone dates while retaining short phrases and real passages."""
    detector = Mock(return_value=[SimpleNamespace(lang="de", prob=1.0)])
    monkeypatch.setattr(langdetect, "detect_langs", detector)
    passage = "Das ist Deutsch"
    page = Mock()
    page.evaluate.side_effect = [
        {"lang": "en"},
        {"text": "", "wordCount": 0},
        [
            {
                "selector": "p",
                "text": text,
                "wordCount": len(text.split()),
                "htmlSnippet": f"<p>{text}</p>",
            }
            for text in (label, passage)
        ],
    ]
    results = check_page_language(page)
    detector.assert_called_once_with(passage)
    assert any(
        row["rule_id"] == "language-of-parts" and row["result"] == "NEEDS_REVIEW"
        for row in results
    )
    assert not language_dates.is_date_label(f"News from {label}")


def test_historical_language_review_keeps_original_evidence() -> None:
    """Only qualify date rows in the readable view of an existing review."""
    source = '<p class="news-date">March&nbsp;18, 2025</p>'
    advice = "Add lang='de' to element for this passage (WCAG 3.1.2)"
    date = {
        "html": source,
        "observed_condition": "Text detected as 'de'",
        "expected_condition": advice,
    }
    real = {"html": "<p>Das ist Deutsch</p>", "expected_condition": advice}
    item = {
        "rule_id": "language-of-parts",
        "occurrences": [{"evidence": date}, {"evidence": real}],
    }
    template = "report_readable.html"
    env = Environment(loader=DictLoader({template: "{{ manual_review_queue }}"}))
    projected = project_readable_presentation({"manual_review_queue": [item]}, env, template)
    first, second = projected["manual_review_queue"][0]["occurrences"]
    assert first["evidence"]["html"] == source
    assert "date alone" in first["evidence"]["observed_condition"]
    assert "lang='de'" not in first["evidence"]["expected_condition"]
    assert second["evidence"] == real
    assert date["expected_condition"] == advice
    assert date["observed_condition"] == "Text detected as 'de'"
