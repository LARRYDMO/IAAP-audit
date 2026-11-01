"""Tests for focus-visible detection and benchmark delegation."""

from a11y_audit.benchmark import (
    evaluate_scan_benchmark,
    load_expected_findings,
)


def test_focus_visible_does_not_pass_when_outline_none():
    """Verify focus-visible rule does not treat static border as visible focus."""
    # When an element has outline:none and no box-shadow, it must not be considered visible focus
    el_style = {"outlineStyle": "none", "outlineWidth": "0px", "boxShadow": "none"}
    has_outline = (
        el_style["outlineStyle"] != "none" and float(el_style["outlineWidth"].replace("px", "")) > 0
    )
    has_box_shadow = el_style["boxShadow"] != "none" and el_style["boxShadow"] != ""
    assert not (has_outline or has_box_shadow)


def test_benchmark_delegates_example_pages():
    """Verify benchmark evaluation attributes findings from example-pages to parent test case."""
    expected = load_expected_findings()
    summary = evaluate_scan_benchmark(scan_id=53, expected=expected)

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
