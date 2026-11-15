"""Safe opaque links retain their identity without exposing query/fragment details."""

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.remediation.selectors import (
    generate_most_specific_selector,
    qualify_visual_selector,
)
from a11y_audit.remediation.templates import generate_rule_fix, validate_rule_fix_in_playwright
from a11y_audit.report.privacy import public_report_data
from a11y_audit.url_utils import sanitize_html_snippet, sanitize_text, sanitize_url


@pytest.mark.parametrize("url,expected", [
    ("mailto:hello@neo.group", "mailto:hello@neo.group"),
    ("MAILTO:hello@neo.group?subject=private-subject#private-fragment", "mailto:hello@neo.group"),
    ("mailto:policy-viewer@example.test?title=private-title", "mailto:policy-viewer@example.test"),
    ("tel:+441234567890", "tel:+441234567890"),
    ("TEL:+441234567890?token=private-token#private-fragment", "tel:+441234567890"),
])
def test_opaque_link_identity_survives_url_html_and_public_text_redaction(url, expected):
    assert sanitize_url(url) == expected
    original = f'<a href="{url}">Contact</a>'
    clean = sanitize_html_snippet(original)
    assert clean == f'<a href="{expected}">Contact</a>'
    selector, _ = generate_most_specific_selector(clean)
    assert selector == f'a[href="{expected}"]'
    assert sanitize_text(original) == clean
    public = public_report_data({"target_html": original, "selector": f'a[href="{url}"]'})
    assert public["target_html"] == clean
    assert public["selector"] == selector
    assert "private-" not in repr(public)
    assert original == f'<a href="{url}">Contact</a>'


@pytest.mark.parametrize("url", ["javascript:alert(1)", "data:text/html,payload"])
def test_opaque_scheme_allowlist_does_not_preserve_executable_schemes(url):
    assert not sanitize_url(url).startswith(("javascript:", "data:"))


@pytest.mark.parametrize("href", ["mailto:hello@neo.group", "tel:+441234567890"])
def test_saved_snapshot_preview_matches_sanitized_opaque_link(tmp_path, href):
    snippet = f'<a href="{href}" style="text-decoration:none">Contact</a>'
    snapshot = '<!doctype html><main><p>Contact our team: ' + snippet + '</p></main>'
    saved = tmp_path / "rendered.html"
    saved.write_text(snapshot, encoding="utf-8")
    clean = sanitize_html_snippet(snippet)
    selector, _ = generate_most_specific_selector(clean)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            with browser.new_context(
                java_script_enabled=False, service_workers="block", offline=True,
            ) as context:
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_content(saved.read_text(encoding="utf-8"))
                assert page.locator(selector).count() == 1
                measured = qualify_visual_selector(page, selector)
                fix = generate_rule_fix("color-alone", selector, clean, measured)
                assert measured["remediation_selector"] in fix.after_code
                preview = validate_rule_fix_in_playwright(
                    page, "color-alone", selector, clean, fix,
                )
                assert preview["status"] == "PASS"
                assert preview["verified_by_rescan"]
                assert preview["verification_scope"] == "browser_snapshot_preview"
                assert preview["source_applied"] is False
                assert "underline" in page.locator(selector).evaluate(
                    "el => getComputedStyle(el).textDecorationLine"
                )
        finally:
            browser.close()
    assert saved.read_text(encoding="utf-8") == snapshot
