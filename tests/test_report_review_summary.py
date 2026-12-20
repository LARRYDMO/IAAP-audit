"""Check the readable report's execution disclosure and per-task error summaries."""

from pathlib import Path

from jinja2 import Environment

TEMPLATE = (
    Path(__file__).resolve().parents[1] / "src/a11y_audit/report/templates/report_readable.html"
)


def _render(start: str, end: str, **context: object) -> str:
    source = TEMPLATE.read_text(encoding="utf-8")
    begin = source.index(start)
    section = source[begin : source.index(end, begin)]
    if start == "{% macro review_task(":
        section += "{% for task in tasks %}{{ review_task(task) }}{% endfor %}"
    return Environment(autoescape=True).from_string(section).render(**context)


def _tasks(*groups: list[dict[str, object]]) -> str:
    return _render(
        "{% macro review_task(",
        "{% set rendered_review_tasks",
        tasks=[{"occurrences": group, "ai_distribution": {}} for group in groups],
    )


def test_identical_errors_are_counted_per_task_with_exact_reason() -> None:
    """Keep distinct reasons, HTML escaping and separate occurrence denominators."""
    timeout = {"ai_error": {"type": "timeout", "reason": "Model <offline>."}}
    other = {"ai_error": {"type": "timeout", "reason": "Limit reached"}}
    html = _tasks([timeout, {}, other, timeout], [timeout])
    assert html.count("AI: error (timeout)") == 3
    assert "Model &lt;offline&gt;. Affected 2 of 4 recorded occurrences" in html
    assert "Limit reached. Affected 1 of 4 recorded occurrences" in html
    assert "Model &lt;offline&gt;. Affected 1 of 1 recorded occurrence " in html
    assert "<offline>" not in html


def test_fallback_errors_and_multiple_targets_use_distinct_counts() -> None:
    """Count errors once per occurrence even when its evidence has several nodes."""
    node = {"selector": "#example"}
    broken = {"ai_error": {"type": " "}, "evidence": {"nodes": [node, node]}}
    html = _tasks([broken, {"ai_error": {"reason": None}}, {"selector": "#other"}])
    assert html.count("AI: error (inference)") == 1
    assert "No valid inference response. Affected 2 of 3 recorded occurrences" in html
    assert "These checks cover" not in html
    assert "These checks cover 3 recorded targets" in _tasks([broken, {"selector": "#other"}])
    assert "AI: error" not in _tasks([{"selector": "#ok"}])


def _summary(full: int, unknown: int) -> str:
    return _render(
        '<section aria-labelledby="summary">',
        "{% set failed_pages",
        page_execution_summary={
            "attempted": full + unknown,
            "fully_audited": full,
            "partially_audited": 0,
            "failed": 0,
            "unknown": unknown,
        },
        page_set={},
        report_metrics={},
        verdict_grid_counts={},
        pages=[{}] * (full + unknown),
    )


def test_legacy_completion_is_distinguished_from_zero_completions() -> None:
    """Expose historical uncertainty while preserving confirmed page counts."""
    legacy = _summary(0, 10)
    assert "10</strong><span>Pages with unknown completion" in legacy
    assert "all automated checks finished on 10 pages" in legacy
    assert "0 full automated pipelines completed" not in legacy
    mixed = _summary(2, 1)
    assert "all automated checks finished on 1 page." in mixed
    assert "Full checks are confirmed for 2 pages." in mixed
    current = _summary(1, 0)
    assert "1 full automated pipeline completed" in current
    assert "unknown completion" not in current
