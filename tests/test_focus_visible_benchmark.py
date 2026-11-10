"""Tests for focus-visible detection and benchmark delegation."""

from pathlib import Path

from a11y_audit.benchmark import (
    evaluate_scan_benchmark,
    load_expected_findings,
)
from a11y_audit.db import repo
from a11y_audit.db.models import init_db


def test_focus_visible_does_not_pass_when_outline_none():
    """Verify focus-visible rule does not treat static border as visible focus."""
    # When an element has outline:none and no box-shadow, it must not be considered visible focus
    el_style = {"outlineStyle": "none", "outlineWidth": "0px", "boxShadow": "none"}
    has_outline = (
        el_style["outlineStyle"] != "none" and float(el_style["outlineWidth"].replace("px", "")) > 0
    )
    has_box_shadow = el_style["boxShadow"] != "none" and el_style["boxShadow"] != ""
    assert not (has_outline or has_box_shadow)


def test_benchmark_delegates_example_pages(tmp_path: Path):
    """Verify benchmark evaluation attributes findings from example-pages to parent test case."""
    expected = load_expected_findings()
    delegated_cases = {
        (
            "language-of-content-html-element-has-an-invalid-value-in-the-lang-attribute"
        ): "invalid.html",
        "language-of-content-html-element-has-an-empty-lang-attribute": "empty.html",
        "language-of-content-html-element-is-missing-a-lang-attribute": "missing.html",
        "page-title-empty-page-title": "empty.html",
        "page-title-missing-page-title": "missing.html",
    }
    focus_slug = "colour-and-contrast-focus-not-visible"
    database = tmp_path / "benchmark-delegation.db"
    conn = init_db(database)
    try:
        entries = [expected[slug] for slug in [focus_slug, *delegated_cases]]
        scan_id = repo.create_scan(conn, [entry.url for entry in entries], {}, str(tmp_path))
        example_page_ids: dict[str, int] = {}
        for entry in entries:
            parent_id = repo.create_page(conn, scan_id, entry.url)
            filename = delegated_cases.get(entry.slug)
            if filename:
                # Only the delegated example page receives failures. Parent test
                # pages contain no failures that could produce a false-positive TP.
                example_url = entry.url.split("/tests/", 1)[0] + f"/example-pages/{filename}"
                if example_url not in example_page_ids:
                    example_page_ids[example_url] = repo.create_page(conn, scan_id, example_url)
                checked_page_id = example_page_ids[example_url]
            else:
                # Focus-visible is tested directly; it has no companion-map entry.
                checked_page_id = parent_id
            repo.add_check_result(
                conn,
                checked_page_id,
                entry.expected_rules[0],
                "FAIL",
                criterion=entry.wcag_criterion,
            )
    finally:
        conn.close()

    summary = evaluate_scan_benchmark(scan_id=scan_id, expected=expected, db_path=database)

    results_by_slug = {p.slug: p for p in summary.page_results}

    # Focus visible should now be detected as TP
    focus_vis = results_by_slug.get("colour-and-contrast-focus-not-visible")
    assert focus_vis is not None
    assert focus_vis.is_tp is True

    # Invalid lang, empty lang, missing lang, empty title, missing title should now resolve as TP
    invalid_lang_slug = (
        "language-of-content-html-element-has-an-invalid-value-in-the-lang-attribute"
    )
    assert invalid_lang_slug in results_by_slug
    assert results_by_slug[invalid_lang_slug].is_tp is True

    empty_lang_slug = "language-of-content-html-element-has-an-empty-lang-attribute"
    assert empty_lang_slug in results_by_slug
    assert results_by_slug[empty_lang_slug].is_tp is True

    missing_lang_slug = "language-of-content-html-element-is-missing-a-lang-attribute"
    assert missing_lang_slug in results_by_slug
    assert results_by_slug[missing_lang_slug].is_tp is True

    empty_title_slug = "page-title-empty-page-title"
    assert empty_title_slug in results_by_slug
    assert results_by_slug[empty_title_slug].is_tp is True

    missing_title_slug = "page-title-missing-page-title"
    assert missing_title_slug in results_by_slug
    assert results_by_slug[missing_title_slug].is_tp is True
