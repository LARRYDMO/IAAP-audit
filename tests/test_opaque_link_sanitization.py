"""Safe opaque links retain their identity without exposing query/fragment details."""

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.remediation.selectors import (
    generate_most_specific_selector,
    qualify_visual_selector,
)
from a11y_audit.remediation.templates import generate_rule_fix, validate_rule_fix_in_playwright
from a11y_audit.report.privacy import public_check_data, public_report_data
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



def _normal_script_report(source):
    """Raw script fixtures cross check redaction before the report boundary."""
    raw = {"target_html": source}
    before = raw.copy()
    checked = public_check_data(raw)
    reported = public_report_data(checked)
    assert raw == before
    assert reported == checked
    assert public_report_data(reported) == reported
    result = reported["target_html"]
    assert all(token not in result for token in (
        "private", "member", "user:pass", "sessionid", "?", "#",
    ))
    return result


def test_quoted_script_source_retains_scheme_without_changing_active_url_policy():
    source = '<a href="javascript:location.href=\'home.html\';" onfocus="blur();">Home</a>'
    assert sanitize_html_snippet(source) == source
    assert _normal_script_report(source) == source
    assert not sanitize_url("javascript:alert(1)").startswith("javascript:")
    assert not sanitize_url("data:text/html,payload").startswith("data:")


def test_quoted_script_source_still_redacts_nested_url_credentials_and_queries():
    source = (
        '<a href="javascript:location.href=\'https://user:pass@example.test/'
        'home?token=private-token#private-fragment\';">Home</a>'
    )
    expected = '<a href="javascript:location.href=\'https://example.test/home\';">Home</a>'
    assert sanitize_html_snippet(source) == expected
    assert _normal_script_report(source) == expected
    assert "private-" not in expected and "user:pass" not in expected


@pytest.mark.parametrize("script,expected_attribute", [
    (
        "javascript:location.href='home.html?email=private@example.test#member';",
        "location.href='home.html",
    ),
    (
        "javascript:location.href='/home?sessionid=private-session#member';",
        "location.href='/home",
    ),
    (
        "javascript:location.href='home.html#private-fragment';",
        "location.href='home.html",
    ),
    ("javascript:ready?openMenu():closeMenu()", "ready"),
    (
        "javascript:document.querySelector('#private-panel').focus()",
        "document.querySelector('",
    ),
])
def test_script_source_with_unparsed_query_or_fragment_keeps_conservative_redaction(
    script, expected_attribute,
):
    source = f'<a href="{script}">Home</a>'
    expected = f'<a href="{expected_attribute}">Home</a>'
    assert sanitize_html_snippet(source) == expected
    assert _normal_script_report(source) == expected
    assert "private" not in expected and "member" not in expected
    assert source == f'<a href="{script}">Home</a>'


@pytest.mark.parametrize("script", [
    "JaVaScRiPt:location.href='home.html';",
    " javascript:location.href='home.html';",
])
def test_query_free_script_source_keeps_exact_recorded_scheme_case_and_whitespace(script):
    source = f'<a href="{script}">Home</a>'
    assert sanitize_html_snippet(source) == source
    assert _normal_script_report(source) == source


@pytest.mark.parametrize("suffix,expected_suffix", [
    ("ready?openMenu():closeMenu()", "ready"),
    ("document.querySelector('#private-panel').focus()", "document.querySelector('"),
])
def test_script_fallback_retains_redaction_of_an_earlier_absolute_url(suffix, expected_suffix):
    script = (
        "javascript:location.href='https://user:pass@example.test/home"
        "?token=private-token#private-fragment'; " + suffix
    )
    source = f'<a href="{script}">Home</a>'
    expected_script = "location.href='https://example.test/home'; " + expected_suffix
    expected = f'<a href="{expected_script}">Home</a>'
    observed = sanitize_html_snippet(source)
    assert observed == expected
    assert _normal_script_report(source) == expected
    assert "user:pass" not in observed and "private" not in observed


def test_script_normal_path_preserves_stronger_local_path_and_secret_redaction():
    source = (
        '<a href="javascript:location.href=\'/home/private-user/report.html'
        '?sessionid=private-session#member\';">Home</a>'
    )
    assert sanitize_html_snippet(source) == (
        '<a href="location.href=\'/home/private-user/report.html">Home</a>'
    )
    raw = {
        "target_html": source,
        "file_path": "/home/private-user/report.html",
        "api_key": "private-key",
    }
    before = raw.copy()
    checked = public_check_data(raw)
    reported = public_report_data(checked)
    assert raw == before
    assert reported == checked
    assert public_report_data(reported) == reported
    assert reported["target_html"] == (
        '<a href="javascript:location.href=\'[local path omitted]\';">Home</a>'
    )
    assert reported["file_path"] == "[local path omitted]"
    assert reported["api_key"] == "[redacted]"
    assert all(token not in repr(reported) for token in (
        "private-user", "private-session", "private-key", "member", "sessionid",
    ))
