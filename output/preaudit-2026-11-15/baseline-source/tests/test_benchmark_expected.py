"""Tests for the GDS benchmark expected findings dataset."""

from pathlib import Path

from a11y_audit.benchmark import (
    EXPECTED_FINDINGS_PATH,
    BenchmarkExpectedEntry,
    load_expected_findings,
)

GDS_CATEGORIES = {
    "Buttons",
    "CSS",
    "Colour and Contrast",
    "Content",
    "Forms",
    "Frames",
    "HTML",
    "Headings",
    "Images",
    "Keyboard Access",
    "Language of content",
    "Links",
    "Lists",
    "Multimedia",
    "Navigation",
    "Page Layout",
    "Page Title",
    "Tables",
    "Typography",
}


def test_expected_findings_file_exists():
    """Verify canonical and mirrored benchmark data exist without requiring a root copy."""
    assert EXPECTED_FINDINGS_PATH.exists(), f"Missing {EXPECTED_FINDINGS_PATH}"
    # Also verify eval/expected_findings.json fallback/mirror exists
    mirror_path = Path("eval/expected_findings.json")
    assert mirror_path.exists(), "Missing eval/expected_findings.json mirror"


def test_default_findings_load_without_optional_root_copy(tmp_path, monkeypatch):
    """The default benchmark resolves its canonical data when a root copy is absent."""
    monkeypatch.setattr(
        "a11y_audit.benchmark.ROOT_FINDINGS_PATH", tmp_path / "missing-root-copy.json"
    )
    assert len(load_expected_findings()) == 142


def test_expected_findings_count_and_schema():
    """Verify exactly 142 test cases are cataloged with the required fields."""
    findings = load_expected_findings()
    assert len(findings) == 142, f"Expected 142 items, got {len(findings)}"

    for key, entry in findings.items():
        assert isinstance(entry, BenchmarkExpectedEntry)
        assert entry.test_page.startswith("tests/")
        assert entry.test_page.endswith(".html")
        assert entry.url.startswith("https://alphagov.github.io/accessibility-tool-audit/tests/")
        assert len(entry.slug) > 0
        assert len(entry.title) > 0
        assert entry.category in GDS_CATEGORIES, f"Unknown category {entry.category} for {key}"
        assert entry.wcag_level in {"A", "AA", "AAA", "Best Practice"}
        assert isinstance(entry.wcag_AA, bool)
        assert isinstance(entry.best_practice_only, bool)
        # Mutually exclusive: either WCAG A/AA or Best Practice / Non-A/AA
        assert entry.wcag_AA != entry.best_practice_only
        assert isinstance(entry.expected_rules, list)
        assert len(entry.expected_rules) > 0, f"No expected rules for {key}"
        assert len(entry.source) > 0, f"Missing source note for {key}"


def test_specific_wcag_a_aa_anchor_cases():
    """Verify key WCAG A/AA test cases have the expected criteria and rules."""
    findings = load_expected_findings()

    # Focus visible (2.4.7 AA)
    focus_visible = findings["tests/colour-and-contrast-focus-not-visible.html"]
    assert focus_visible.wcag_criterion == "2.4.7"
    assert focus_visible.wcag_level == "AA"
    assert focus_visible.is_wcag_a_aa is True
    assert focus_visible.is_best_practice is False
    assert "focus-visible" in focus_visible.expected_rules

    # Keyboard focus visually indicated (2.4.7 AA)
    kb_focus = findings["tests/keyboard-access-keyboard-focus-is-not-indicated-visually.html"]
    assert kb_focus.wcag_criterion == "2.4.7"
    assert kb_focus.wcag_level == "AA"
    assert kb_focus.is_wcag_a_aa is True
    assert "focus-visible" in kb_focus.expected_rules

    # Color alone (1.4.1 A)
    color_alone = findings["tests/colour-and-contrast-colour-alone-is-used-to-convey-content.html"]
    assert color_alone.wcag_criterion == "1.4.1"
    assert color_alone.wcag_level == "A"
    assert color_alone.is_wcag_a_aa is True
    assert "color-alone" in color_alone.expected_rules

    # Missing lang (3.1.1 A)
    missing_lang_key = "tests/language-of-content-html-element-is-missing-a-lang-attribute.html"
    missing_lang = findings[missing_lang_key]
    assert missing_lang.wcag_criterion == "3.1.1"
    assert missing_lang.wcag_level == "A"
    assert missing_lang.is_wcag_a_aa is True
    assert any("lang" in r for r in missing_lang.expected_rules)

    # Invalid lang (3.1.1 A)
    invalid_lang_key = (
        "tests/language-of-content-html-element-has-an-invalid-value-in-the-lang-attribute.html"
    )
    invalid_lang = findings[invalid_lang_key]
    assert invalid_lang.wcag_criterion == "3.1.1"
    assert invalid_lang.wcag_level == "A"
    assert invalid_lang.is_wcag_a_aa is True
    assert any("valid-lang" in r or "lang" in r for r in invalid_lang.expected_rules)

    # Keyboard trap (2.1.2 A)
    trap = findings["tests/keyboard-access-keyboard-trap.html"]
    assert trap.wcag_criterion == "2.1.2"
    assert trap.wcag_level == "A"
    assert trap.is_wcag_a_aa is True
    assert "keyboard-trap" in trap.expected_rules

    # Small text contrast AA (1.4.3 AA)
    contrast_key = (
        "tests/colour-and-contrast-small-text-does-not-have-a-contrast-ratio-"
        "of-at-least-45-1-so-does-not-meet-aa.html"
    )
    contrast_aa = findings[contrast_key]
    assert contrast_aa.wcag_criterion == "1.4.3"
    assert contrast_aa.wcag_level == "AA"
    assert contrast_aa.is_wcag_a_aa is True
    assert "color-contrast" in contrast_aa.expected_rules


def test_best_practice_cases_flagged():
    """Verify best-practice and AAA cases are flagged appropriately."""
    findings = load_expected_findings()

    # Plain language
    plain = findings["tests/content-plain-language-is-not-used.html"]
    assert plain.is_wcag_a_aa is False
    assert plain.is_best_practice is True

    # All caps
    all_caps = findings["tests/typography-all-caps-text-found.html"]
    assert all_caps.is_wcag_a_aa is False
    assert all_caps.is_best_practice is True

    # Contrast AAA (7:1)
    contrast_aaa_key = (
        "tests/colour-and-contrast-small-text-does-not-have-a-contrast-ratio-"
        "of-at-least-71-so-does-not-meet-aaa.html"
    )
    contrast_aaa = findings[contrast_aaa_key]
    assert contrast_aaa.is_wcag_a_aa is False
    assert contrast_aaa.is_best_practice is True
    assert contrast_aaa.wcag_level == "AAA"

    # Deprecated HTML tags
    center = findings["tests/html-deprecated-center-element.html"]
    assert center.is_wcag_a_aa is False
    assert center.is_best_practice is True

    font = findings["tests/html-deprecated-font-element.html"]
    assert font.is_wcag_a_aa is False
    assert font.is_best_practice is True


def test_lookup_flexibility():
    """Verify lookup works by URL, relative path, or slug."""
    findings = load_expected_findings()

    by_page = findings["tests/colour-and-contrast-focus-not-visible.html"]
    url = (
        "https://alphagov.github.io/accessibility-tool-audit/"
        "tests/colour-and-contrast-focus-not-visible.html"
    )
    by_url = findings[url]
    by_slug = findings["colour-and-contrast-focus-not-visible"]

    assert by_page == by_url == by_slug
