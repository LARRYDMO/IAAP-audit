"""Frozen engineering fixture outcomes, independent of production accuracy labels."""

import hashlib
import json
from collections import Counter
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks.contrast import check_contextual_contrast
from a11y_audit.checks.cross_page import check_cross_page
from a11y_audit.checks.extended import (
    check_forms_and_input_assistance,
    check_media_and_timing,
)
from a11y_audit.checks.media import MEDIA_PLAYBACK_INIT_SCRIPT
from a11y_audit.checks.structure import check_document_structure
from a11y_audit.remediation.selectors import generate_most_specific_selector
from a11y_audit.scan import _extract_page_shape

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
MANIFEST = json.loads((FIXTURES / "expected_findings.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1000, "height": 800}, service_workers="block")
    context.route("**/*", lambda route: route.abort())
    context.add_init_script(MEDIA_PLAYBACK_INIT_SCRIPT)
    page = context.new_page()
    yield page
    context.close()


@pytest.mark.parametrize("case", MANIFEST["cases"], ids=lambda case: case["fixture"])
def test_frozen_fixture_outcomes(page, case, tmp_path):
    path = FIXTURES / case["fixture"]
    data = path.read_bytes()
    assert hashlib.sha256(data).hexdigest() == case["fixture_sha256"]
    markup = data.decode("utf-8")
    page.set_content(markup)
    family = case["family"]
    if family == "selectors":
        elements = page.locator("#content span,#content li")
        selectors = []
        for index in range(elements.count()):
            # Exact DOM path is a locator input, never a mutation/index attribute.
            hint = elements.nth(index).evaluate("el => {let path=[];for(let node=el;node;"
                "node=node.parentElement){let part=node.localName;const siblings="
                "node.parentElement?[...node.parentElement.children].filter(s=>s.localName==="
                "node.localName):[];if(siblings.length>1)part+=':nth-of-type('+"
                "(siblings.indexOf(node)+1)+')';path.unshift(part);}return path.join(' > ')}")
            selector, count = generate_most_specific_selector(selector_hint=hint, page=page)
            assert count == page.locator(selector).count() == 1
            assert not any(token in selector for token in
                           ("svelte-", "css-", "sc-", "jsx-", "data-a11y-"))
            selectors.append(selector)
        assert len(set(selectors)) == case["unique_selectors"]
        return
    if family == "axe":
        from a11y_audit.checks.axe_runner import run_axe
        from a11y_audit.db.models import init_db
        from a11y_audit.db.repo import create_page, create_scan

        conn = init_db(tmp_path / "fixture.db")
        try:
            scan_id = create_scan(conn, ["https://fixture.example"], {}, str(tmp_path))
            page_id = create_page(conn, scan_id, "https://fixture.example")
            rows = run_axe(page, conn, page_id)
            contextual = check_contextual_contrast(page, conn, page_id)
            assert not any(row["result"] == "FAIL" for row in contextual)
        finally:
            conn.close()
    elif family == "help":
        shapes = []
        for index in range(3):
            page.set_content(markup)
            if index == 0:
                page.locator("main").evaluate("el => el.insertAdjacentHTML('beforeend',"
                    "'<a href=\"mailto:extra@example.org\">Team email</a>')")
            shape = _extract_page_shape(page)
            shape["url"] = f"https://fixture.example/{index}"
            shape["title"] = f"Help fixture {index}"
            shapes.append(shape)
        rows = check_cross_page(shapes)
    else:
        checker = {
            "contrast": check_contextual_contrast, "structure": check_document_structure,
            "media": check_media_and_timing, "forms": check_forms_and_input_assistance,
        }[family]
        rows = checker(page)
    counts = Counter((row["rule_id"], row.get("criterion"), row["result"]) for row in rows
                     if row["rule_id"] in case["rules"])
    expected = Counter({(entry["rule"], entry["sc"], entry["outcome"]): entry["count"]
                        for entry in case["expected"]})
    assert counts == expected
    if "inventory" in case:
        assert rows[-1]["detail"]["form_inventory"] == case["inventory"]
    if family == "contrast":
        assert not page.locator("[data-a11y-contrast-index]").count()
        assert all(row.get("selector") != "#announcer" for row in rows)
