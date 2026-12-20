"""Regression checks for the readable summary and its internal destinations."""

from __future__ import annotations

from pathlib import Path

from a11y_audit.report import builder


def test_repeated_summary_titles_identify_distinct_locations_and_group_members() -> None:
    """Retain both selectors and all three finding links for otherwise similar entries."""
    environment = builder._template_environment()
    path = Path(environment.get_template("report_readable.html").filename)
    source = path.read_text(encoding="utf-8")
    start = source.index("{% macro priority_repairs(")
    end = source.index("{% if top_5_fixes %}", start)
    render = environment.from_string(source[start:end]).module.priority_repairs
    common = {"title": "Provide a label", "pages": 1, "criteria": "1.3.1"}
    markup = str(render([
        {**common, "where": "#name", "root_cause_id": "A11Y-one"},
        {**common, "where": "#city <x>", "root_cause_id": "A11Y-two, A11Y-three"},
    ]))
    assert markup.count("Provide a label") == 2
    assert "#name" in markup and "#city &lt;x&gt;" in markup
    assert markup.count("1 affected page") == 2
    for key in ("A11Y-one", "A11Y-two", "A11Y-three"):
        assert f'href="#finding-{key}">{key}</a>' in markup
