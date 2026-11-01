"""Tests for the universal quality gate applied across axe, heuristic, and cross-page findings."""

import pytest

from a11y_audit.decision.quality_gate import (
    regenerate_finding_quality,
    validate_finding_quality,
)


@pytest.mark.parametrize("source", ["axe", "heuristic", "cross-page", "ai-suggested"])
def test_quality_gate_rejects_placeholder_snippets_across_all_sources(source: str):
    """Quality gate must reject findings with placeholder template snippets for all sources."""
    finding = {
        "rule_id": "button-name",
        "title": "Button name missing",
        "selector": "button.submit-btn",
        "dom_snippet": "<button class='submit-btn'></button>",
        "after_code": "<!-- Update button in source component/template -->",
        "source": source,
    }
    is_valid, reason = validate_finding_quality(finding)
    assert not is_valid, f"Expected rejection for placeholder snippet in {source}"
    assert "placeholder" in reason.lower() or "source component" in reason.lower()


@pytest.mark.parametrize("source", ["axe", "heuristic", "cross-page", "ai-suggested"])
@pytest.mark.parametrize(
    "placeholder_selector", ["Component", "element", "<element>", "<component>"]
)
def test_quality_gate_rejects_placeholder_selectors(source: str, placeholder_selector: str):
    """Quality gate must reject placeholder selectors across all sources."""
    finding = {
        "rule_id": "color-contrast",
        "title": "Insufficient contrast",
        "selector": placeholder_selector,
        "dom_snippet": "<span>Text</span>",
        "source": source,
    }
    is_valid, reason = validate_finding_quality(finding)
    assert not is_valid, f"Expected rejection for selector '{placeholder_selector}' in {source}"
    assert "selector" in reason.lower()


@pytest.mark.parametrize("source", ["axe", "heuristic", "cross-page", "ai-suggested"])
@pytest.mark.parametrize("blank_title", ["", "   ", None])
def test_quality_gate_rejects_blank_titles(source: str, blank_title: str | None):
    """Quality gate must reject blank titles across all sources."""
    finding = {
        "rule_id": "image-alt",
        "title": blank_title,
        "selector": "img.hero",
        "dom_snippet": "<img src='hero.png'>",
        "source": source,
    }
    is_valid, reason = validate_finding_quality(finding)
    assert not is_valid, f"Expected rejection for blank title in {source}"
    assert "title" in reason.lower()


@pytest.mark.parametrize("source", ["axe", "heuristic", "cross-page", "ai-suggested"])
@pytest.mark.parametrize("empty_rule", ["", "   ", None])
def test_quality_gate_rejects_empty_rule_names(source: str, empty_rule: str | None):
    """Quality gate must reject empty rule names across all sources."""
    finding = {
        "rule_id": empty_rule,
        "title": "Missing landmark",
        "selector": "main",
        "dom_snippet": "<main></main>",
        "source": source,
    }
    is_valid, reason = validate_finding_quality(finding)
    assert not is_valid, f"Expected rejection for empty rule_id in {source}"
    assert "rule" in reason.lower()


def test_regenerate_finding_quality_fixes_salvageable_finding():
    """Regeneration should salvage findings with fixable selectors, titles, or snippets."""
    finding = {
        "rule_id": "select-name",
        "title": "",
        "selector": "Component",
        "dom_snippet": "<select name='country'><option>USA</option></select>",
        "after_code": "<!-- Update select in source component/template -->",
        "source": "heuristic",
    }
    repaired = regenerate_finding_quality(finding)
    assert repaired["title"] != ""
    assert repaired["selector"] not in {"Component", "element", ""}
    assert "source component/template" not in repaired.get("after_code", "")

    # Once repaired, it must pass validate_finding_quality
    is_valid, reason = validate_finding_quality(repaired)
    assert is_valid, f"Repaired finding failed validation: {reason}"


def test_generated_pdf_report_contains_zero_placeholders():
    """Verify that the generated fresh report PDF text has zero placeholder artifacts."""
    import re
    from pathlib import Path

    import pypdf

    pdf_path = Path("output/fresh_scan_quality_gate/fresh_report.pdf")
    if not pdf_path.exists():
        pytest.skip("Fresh scan PDF report not generated yet")

    reader = pypdf.PdfReader(str(pdf_path))
    full_text = "\n".join([page.extract_text() or "" for page in reader.pages])

    assert len(reader.pages) > 0
    assert len(full_text) > 0

    # 1. Zero placeholder snippets
    placeholder_snippets = re.findall(
        r"Update\s+.*?\s+in\s+source\s+component/template", full_text, re.IGNORECASE
    )
    assert len(placeholder_snippets) == 0

    source_component_template = re.findall(r"source\s+component/template", full_text, re.IGNORECASE)
    assert len(source_component_template) == 0

    # 2. Zero placeholder selectors "Component" or "element"
    component_selectors = re.findall(r"Selector:\s*Component\b", full_text)
    assert len(component_selectors) == 0

    element_selectors = re.findall(r"Selector:\s*element\b", full_text)
    assert len(element_selectors) == 0

    # 3. Zero blank titles
    blank_titles = re.findall(r"Barrier Description:\s*$", full_text, re.MULTILINE)
    assert len(blank_titles) == 0

    # 4. Zero empty rule names
    empty_rules = re.findall(r"Rule:\s*\(", full_text)
    assert len(empty_rules) == 0


def test_quality_gate_exempts_decorative_punctuation_and_index_prefixes():
    """Verify quality gate ignores decorative punctuation, separators, and index prefixes."""
    from a11y_audit.decision.quality_gate import (
        is_decorative_punctuation_or_index,
        validate_finding_quality,
    )

    # Unit checks for is_decorative_punctuation_or_index
    assert is_decorative_punctuation_or_index(html="<span class='divider'>/</span>")
    assert is_decorative_punctuation_or_index(html="<span>.</span>")
    assert is_decorative_punctuation_or_index(html="<span>•</span>")
    assert is_decorative_punctuation_or_index(html="<span>|</span>")
    assert is_decorative_punctuation_or_index(html="<span>-</span>")
    assert is_decorative_punctuation_or_index(html="<span>/01</span>")
    delhi_card = '<div class="svelte-1aj2swe">/01 <span>Delhi, DL</span></div>'
    assert is_decorative_punctuation_or_index(
        html=delhi_card,
        selector="div:nth-child(1) > .radio-card2:nth-child(1) > div",
    )
    assert not is_decorative_punctuation_or_index(html="<h2>DO GOOD</h2>", selector=".dogood")
    assert not is_decorative_punctuation_or_index(html="<input type='email' name='email'>")

    # Finding quality gate rejection for decorative contrast/index prefix findings
    dec_finding = {
        "rule_id": "color-contrast",
        "title": "Elements must meet minimum color contrast ratio thresholds",
        "selector": "div:nth-child(1) > .radio-card2:nth-child(1) > div",
        "dom_snippet": delhi_card,
        "source": "axe",
    }
    is_valid, reason = validate_finding_quality(dec_finding)
    assert not is_valid
    assert "decorative punctuation, separator, or index prefix" in reason

    # Genuine finding must still pass
    real_finding = {
        "rule_id": "color-contrast",
        "title": "Elements must meet minimum color contrast ratio thresholds",
        "selector": ".dogood",
        "dom_snippet": '<h2 class="dogood svelte-vq5ovl">DO GOOD</h2>',
        "source": "axe",
    }
    real_valid, real_reason = validate_finding_quality(real_finding)
    assert real_valid
    assert real_reason == "OK"
