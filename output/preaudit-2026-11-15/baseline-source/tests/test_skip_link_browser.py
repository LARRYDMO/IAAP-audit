"""Browser regressions for measured skip-link candidates and alternative evidence."""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Browser, Page, sync_playwright

from a11y_audit.checks.cross_page import check_skip_link
from a11y_audit.checks.extended import check_bypass_blocks

_NAV = '<nav id="menu" role="navigation"><a href="/home">Home</a></nav>'
_MAIN = '<main id="main" tabindex="-1"><h1>Main content</h1><p>Article text.</p></main>'


@pytest.fixture(scope="module")
def skip_link_browser() -> Iterator[Browser]:
    """Provide the installed Chromium browser without contacting an external website."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def skip_link_page(skip_link_browser: Browser) -> Iterator[Page]:
    """Isolate each inline document and block every network request."""
    context = skip_link_browser.new_context()
    context.route("**/*", lambda route: route.abort())
    try:
        yield context.new_page()
    finally:
        context.close()


@pytest.mark.parametrize(
    ("markup", "expected", "verified_selector"),
    [
        (
            '<a href="#menu">Menu</a>' + _NAV + '<div>Article text.</div>',
            "NEEDS_REVIEW", "",
        ),
        (
            '<a href="#offers">Offers</a><a id="skip" href="#main">Skip to content</a>'
            + _NAV + _MAIN,
            "PASS", "#skip",
        ),
        (
            '<a id="skip" href="#missing">Skip to main content</a>' + _NAV
            + '<div>Article text.</div>',
            "FAIL", "",
        ),
        (
            '<a id="skip" href="#main" hidden>Skip to content</a>' + _NAV + _MAIN,
            "NEEDS_REVIEW", "",
        ),
        (
            '<a id="skip" href="#main" tabindex="-1">Skip to content</a>' + _NAV + _MAIN,
            "NEEDS_REVIEW", "",
        ),
        (
            '<a id="skip" href="#main">Skip to content</a>' + _NAV + _MAIN,
            "PASS", "#skip",
        ),
        (
            '<a href="#menu">Skip to navigation</a>' + _NAV + '<div>Article text.</div>',
            "NEEDS_REVIEW", "",
        ),
        (_NAV + _MAIN, "NEEDS_REVIEW", ""),
        ('<header><a href="/home">Home</a></header><h1>Article</h1>', "NEEDS_REVIEW", ""),
        (
            '<a href="#missing">Skip to missing content</a>'
            '<a id="skip" href="#main">Skip to content</a>' + _NAV + _MAIN,
            "PASS", "#skip",
        ),
        (
            '<button disabled>Disabled</button>' * 6
            + '<a id="skip" href="#main">Skip to content</a>' + _NAV + _MAIN,
            "PASS", "#skip",
        ),
        (
            '<a id="skip" href="#main" onfocus="this.blur()">Skip to content</a>'
            + _NAV + _MAIN,
            "NEEDS_REVIEW", "",
        ),
        (
            '<style>#skip{position:absolute;left:-10000px}#skip:focus{left:0}</style>'
            '<a id="skip" href="#main">Skip to content</a>' + _NAV + _MAIN,
            "PASS", "#skip",
        ),
        (
            '<a id="skip" href="#content">Skip to content</a>' + _NAV
            + '<div id="content" tabindex="-1">Article text.</div>',
            "PASS", "#skip",
        ),
        (
            '<a href="#content">Skip to content</a>'
            '<header id="content" role="banner">Site heading</header>' + _NAV
            + '<div>Article text.</div>',
            "NEEDS_REVIEW", "",
        ),
        ('<p>Simple content with no navigation or header.</p>', "PASS", ""),
    ],
    ids=[
        "unrelated-menu-is-not-skip", "valid-skip-after-unrelated-fragment", "missing-target",
        "hidden-link", "negative-tabindex", "valid-main-target", "navigation-is-not-content",
        "main-alternative-needs-review", "heading-alternative-needs-review",
        "valid-skip-after-broken-skip", "disabled-controls-do-not-hide-early-skip",
        "focus-is-actually-checked", "hidden-until-focused", "content-id-target",
        "banner-is-not-content", "measured-no-repeated-blocks",
    ],
)
def test_skip_link_checks_agree_on_real_observed_candidates(
    skip_link_page: Page, markup: str, expected: str, verified_selector: str
) -> None:
    """Both public checks inspect DOM behavior and preserve uncertainty for alternatives."""
    skip_link_page.set_content(
        '<!doctype html><html lang="en"><head><title>Skip-link fixture</title></head><body>'
        + markup + '<button id="sentinel">Continue</button></body></html>'
    )
    skip_link_page.locator("#sentinel").focus()

    results = [check_skip_link(skip_link_page)[0], check_bypass_blocks(skip_link_page)[0]]

    for result in results:
        assert str(result["result"]) == expected
        assert result["rule_id"] == "skip-link"
        assert result["criterion"] == "2.4.1"
        if verified_selector:
            assert result["selector"] == verified_selector
    assert results[1]["detail"]["has_skip_link"] is bool(verified_selector)
    assert skip_link_page.evaluate("document.activeElement.id") == "sentinel"


def test_skip_link_candidates_must_be_early_in_keyboard_order(skip_link_page: Page) -> None:
    """A skip link after the configured early window remains an unverified alternative."""
    skip_link_page.set_content(
        '<button>One</button><button>Two</button><button>Three</button>'
        '<button>Four</button><button>Five</button>'
        '<a id="skip" href="#main">Skip to content</a>' + _NAV + _MAIN
    )

    assert str(check_skip_link(skip_link_page)[0]["result"]) == "NEEDS_REVIEW"
    assert str(check_bypass_blocks(skip_link_page)[0]["result"]) == "NEEDS_REVIEW"
    assert str(check_skip_link(skip_link_page, max_focusables=6)[0]["result"]) == "PASS"
    assert str(check_bypass_blocks(skip_link_page, max_focusables=6)[0]["result"]) == "PASS"
