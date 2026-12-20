"""Report criterion identities and proposed changes must describe actual repairs."""

from __future__ import annotations

import html
import json
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.remediation import templates
from a11y_audit.report import action_guide, builder


@pytest.mark.parametrize("criterion", ["2.1.1", "2.1.2"])
def test_prose_cleanup_retains_exact_keyboard_criterion_and_upgrades_version(criterion):
    original = f"Follow WCAG {criterion}; the selected standard is WCAG 2.1."
    expected = f"Follow WCAG 2.2 SC {criterion}; the selected standard is WCAG 2.2."
    assert builder._clean_text(original) == expected
    assert templates.clean_fix_text(original) == expected


def test_normalizer_preserves_code_attributes_and_exact_selector_url_literals():
    selector = '[data-standard="WCAG 2.1"]'
    url = "https://public.example/WCAG%202.1.1?criterion=2.1.2"
    original = (
        f'<p title="WCAG 2.1">Follow WCAG 2.1.2; {selector}; {url}</p>'
        '<pre><code>&lt;img title="WCAG 2.1"&gt; WCAG 2.1.1</code></pre>'
        '<script>const standard = "WCAG 2.1";</script>'
    )
    expected = original.replace("Follow WCAG 2.1.2", "Follow WCAG 2.2 SC 2.1.2")
    assert templates.normalize_wcag_references(original, protected=(selector, url)) == expected
    assert templates.normalize_wcag_references(expected, protected=(selector, url)) == expected
    assert builder._clean_text('<img title="WCAG 2.1">', source=True) == (
        '<img title="WCAG 2.1">'
    )


@pytest.mark.parametrize(("criterion", "rule"), [
    ("2.1.1", "keyboard-reachable"), ("2.1.2", "keyboard-trap"),
])
@pytest.mark.parametrize("source", [
    '<button id="own" title="WCAG 2.1">Recorded WCAG 2.1.2</button>',
    '<a id="own" href="javascript:location.href=\'home.html\';" onfocus="blur();">Home</a>',
])
def test_real_report_retains_keyboard_criterion_in_cover_and_source(
    tmp_path, criterion, rule, source,
):
    with init_db(tmp_path / "own.db") as conn:
        scan = repo.create_scan(conn, ["https://public.example/own"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://public.example/own")
        check = repo.add_check_result(
            conn, page, rule, "FAIL", criterion=criterion,
            detail=json.dumps({"selector": "#own", "html": source}),
        )
        repo.add_finding(
            conn, f"own-{criterion}", "Recorded keyboard defect", check_result_id=check,
            rule_id=rule, selector="#own", wcag_criterion=criterion, dom_snippet=source,
            description=f"Inspect WCAG {criterion} requirements.",
        )
        conn.commit()
        rendered = builder.render_report_html(conn, scan)
    assert f"WCAG 2.2 SC {criterion}" in rendered
    assert "WCAG 2.2 SC 1;" not in rendered and "WCAG 2.2 SC 2;" not in rendered
    assert source in html.unescape(rendered)
    assert source not in rendered  # Recorded markup remains escaped, inert text.
    assert "WCAG 2.2 SC 2.2.1" not in rendered


@pytest.mark.parametrize("suffix", ["", "\n  "])
def test_unchanged_generated_source_is_not_a_proposed_repair(monkeypatch, suffix):
    source = '<img src="teaser_right2.jpg" width="150" height="154">'
    monkeypatch.setattr(action_guide, "generate_rule_fix", lambda *args, **kwargs: SimpleNamespace(
        after_code=source + suffix,
        recommended_change="Determine whether this own image is informative or decorative.",
        validation_criteria=["Verify the chosen alternative matches the own image purpose."],
    ))
    finding = {"rule_id": "image-alt", "selector": "#own", "html": source,
               "page_url": "https://public.example/own"}
    guide = action_guide.build_action_guide(finding)
    own = guide["locations"][0]
    assert own["source_html"] == source and own["selector"] == "#own"
    assert own["source_change"] == guide["source_change"] == ""
    assert own["repair_steps"] and own["verification_steps"]
    assert "unchanged" in " ".join(own["limitations"])
    assert own["source_applied"] is False and own["verification_status"] == "UNVERIFIED"


def test_real_changed_source_is_retained_without_claiming_application(monkeypatch):
    original = '<img src="decorative.png">'
    changed = '<img src="decorative.png" alt="">'
    monkeypatch.setattr(action_guide, "generate_rule_fix", lambda *args, **kwargs: SimpleNamespace(
        after_code=changed, recommended_change="Mark as decorative after purpose verification.",
        validation_criteria=["Verify that no meaningful content was hidden."],
    ))
    guide = action_guide.build_action_guide({"rule_id": "image-alt", "selector": "#own",
                                           "html": original})
    assert guide["source_change"] == changed
    assert guide["locations"][0]["source_html"] == original
    assert guide["source_applied"] is False and guide["verification_status"] == "UNVERIFIED"


def test_pdf_version_check_distinguishes_criteria_and_rejects_actual_old_version(
    tmp_path, monkeypatch,
):
    dummy = tmp_path / "owned.pdf"
    dummy.write_bytes(b"%PDF-1.4 owned test")
    text = ["Recorded WCAG 2.1.1 and WCAG 2.1.2 criteria"]
    monkeypatch.setattr("pypdf.PdfReader", lambda path: SimpleNamespace(
        pages=[SimpleNamespace(extract_text=lambda: text[0])],
    ))
    builder.validate_pdf_post_render(dummy)
    text[0] = "The selected version is WCAG 2.1."
    with pytest.raises(ValueError, match="Post-render PDF check failed"):
        builder.validate_pdf_post_render(dummy)
    with pytest.raises(ValueError, match="Post-render PDF check failed"):
        builder.validate_pdf_post_render(dummy, html_content="<p>Target WCAG 2.1.</p>")


def test_native_pdf_preserves_source_literal_without_allowing_obsolete_prose(tmp_path):
    source = '<img title="WCAG 2.1" data-criterion="WCAG 2.1.1">'
    markup = '<h1>WCAG 2.2 Report</h1><p>Follow WCAG 2.2 SC 2.1.1.</p>'
    markup += f"<pre><code>{html.escape(source)}</code></pre>"
    path = builder.export_pdf(markup, tmp_path / "native.pdf")
    text = " ".join(page.extract_text() or "" for page in PdfReader(path).pages)
    assert source in text and "Follow WCAG 2.2 SC 2.1.1." in text
    with pytest.raises(ValueError, match="obsolete WCAG 2.1"):
        builder.export_pdf("<p>Target WCAG 2.1.</p>", tmp_path / "obsolete.pdf")
