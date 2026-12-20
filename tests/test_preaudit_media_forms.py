"""Browser fixtures for C05 and H01-H04/H09; no external site is contacted."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks.cross_page import check_cross_page
from a11y_audit.checks.extended import (
    check_forms_and_input_assistance,
    check_media_and_timing,
)
from a11y_audit.checks.forms import observe_form_errors
from a11y_audit.checks.media import MEDIA_PLAYBACK_INIT_SCRIPT, media_inventory
from a11y_audit.checks.structure import check_document_structure

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as pw:
        instance = pw.chromium.launch(headless=True)
        yield instance
        instance.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.abort())
    context.add_init_script(MEDIA_PLAYBACK_INIT_SCRIPT)
    page = context.new_page()
    yield page
    context.close()


def load(page, name):
    page.set_content((FIXTURES / name).read_text(encoding="utf-8"))


def outcomes(rows, criterion):
    return [row["result"] for row in rows if row["criterion"] == criterion]


def test_shared_media_inventory_keeps_four_background_videos_and_local_controls(page):
    load(page, "autoplay-loop.html")
    rows = check_media_and_timing(page)
    assert outcomes(rows, "2.2.2") == ["FAIL"] * 4
    assert outcomes(rows, "1.2.1") == ["NEEDS_REVIEW"]
    assert outcomes(rows, "1.2.2") == ["NOT_APPLICABLE"]
    assert all(row["detail"]["media_count"] == 4 for row in rows)
    assert all(not item["has_pause_control"] for item in rows[0]["detail"]["media_inventory"])


def test_native_controls_and_local_visible_pause_control_are_detected(page):
    page.set_content('<section><video controls autoplay muted loop></video></section>'
                     '<section><video autoplay muted loop></video><button>Pause</button></section>')
    assert outcomes(check_media_and_timing(page), "2.2.2") == ["PASS"]
    page.set_content('<section><video autoplay muted loop></video>'
                     '<button hidden>Pause</button><span>Content</span></section>')
    assert outcomes(check_media_and_timing(page), "2.2.2") == ["FAIL"]
    page.set_content('<header><button>Pause newsletter</button></header>'
                     '<video autoplay muted loop></video>')
    assert outcomes(check_media_and_timing(page), "2.2.2") == ["FAIL"]


def test_audible_loop_without_control_fails_audio_control(page):
    load(page, "autoplay-sound.html")
    assert outcomes(check_media_and_timing(page), "1.4.2") == ["FAIL"]


def test_muted_does_not_prove_loaded_video_has_no_audio_track(page):
    page.set_content('<video id="unknown" src="https://example.org/unknown.webm" '
                     'autoplay muted loop></video>')
    item = media_inventory(page)["items"][0]
    assert item["has_audio_track"] is None
    rows = check_media_and_timing(page)
    assert outcomes(rows, "1.2.2") == ["NEEDS_REVIEW"]
    assert outcomes(rows, "1.2.3") == ["NEEDS_REVIEW"]
    assert outcomes(rows, "1.2.5") == ["NEEDS_REVIEW"]


def test_confirmed_audio_video_without_captions_fails_even_when_muted(page):
    page.set_content('<video id="sound-video" src="https://example.org/video.webm" muted></video>')
    # Deterministic browser metadata fixture: a positive decoded-audio counter is
    # measured evidence, while a zero counter alone is deliberately not negative proof.
    page.evaluate("Object.defineProperty(document.querySelector('video'), "
                  "'webkitAudioDecodedByteCount', {value:128})")
    assert outcomes(check_media_and_timing(page), "1.2.2") == ["FAIL"]


def test_caption_track_presence_requires_quality_review(page):
    page.set_content('<video src="https://example.org/video.webm"><track kind="captions"></video>')
    page.evaluate("Object.defineProperty(document.querySelector('video'), "
                  "'webkitAudioDecodedByteCount', {value:128})")
    assert outcomes(check_media_and_timing(page), "1.2.2") == ["NEEDS_REVIEW"]


def test_early_script_play_is_recorded_and_large_infinite_animation_reviewed(page):
    # Navigation starts a new performance clock and installs the real context script.
    # set_content() would count the time spent creating the fixture against the 2s window.
    page.goto(
        "data:text/html,<video loop muted></video><script>"
        "document.querySelector('video').play().catch(()=>{});</script>"
    )
    recorded = media_inventory(page)["items"][0]
    assert recorded["autoplay"] is True
    assert recorded["autoplay_evidence"] == "play within first 2 seconds"
    page.set_content('<style>@keyframes move{to{transform:translateX(1px)}}'
                     'div{width:90vw;height:40vh;animation:move 2s infinite}</style>'
                     '<div>Motion</div>')
    assert outcomes(check_media_and_timing(page), "2.2.2") == ["NEEDS_REVIEW"]


def test_media_evidence_distinguishes_manual_from_declared_autoplay(page) -> None:
    """A manually started player has no autoplay evidence until a signal is observed."""
    page.set_content("<video controls></video><video autoplay muted></video>")
    manual, declared = media_inventory(page)["items"]
    assert manual["autoplay"] is False
    assert manual["autoplay_evidence"] is None
    assert declared["autoplay"] is True
    assert declared["autoplay_evidence"] == "autoplay attribute"


@pytest.mark.parametrize(("fixture", "rule", "expected"), [
    ("nine-h1.html", "multiple-primary-headings", "FAIL"),
    ("aria-expanded-on-li.html", "noninteractive-aria-control", "FAIL"),
    ("footer-policy-row.html", "likely-missing-list", "NEEDS_REVIEW"),
    ("duplicate-link-names.html", "duplicate-link-purpose", "FAIL"),
])
def test_structural_register_gaps(page, fixture, rule, expected):
    load(page, fixture)
    rows = [row for row in check_document_structure(page) if row["rule_id"] == rule]
    assert rows and all(row["result"] == expected for row in rows)


def test_valid_structure_does_not_trigger_new_gaps(page):
    page.set_content('<h1>Title</h1><nav><button aria-expanded="false">Company</button></nav>'
                     '<footer><ul><li><a href="/one">One</a></li>'
                     '<li><a href="/two">Two</a></li><li><a href="/three">Three</a></li></ul>'
                     '<a href="/same">Wealth</a><a href="/same">Wealth</a></footer>'
                     '<div role="menu"><button role="menuitem">Save</button></div>'
                     '<button role="tab" id="tab">Overview</button>'
                     '<div role="tabpanel" aria-labelledby="tab">Panel</div>'
                     '<div class="carousel" role="region" aria-label="Stories" '
                     'aria-roledescription="carousel">Stories</div>')
    assert check_document_structure(page) == []


def test_aria_widget_and_carousel_relationships_are_reviewed(page):
    page.set_content('<div role="menu"><a href="/one">One</a></div>'
                     '<div role="tabpanel">Details</div>'
                     '<div class="carousel" aria-label="Stories">Stories</div>')
    rows = check_document_structure(page)
    assert len([row for row in rows if row["rule_id"] == "aria-widget-structure"]) == 2
    assert any(row["rule_id"] == "carousel-semantics" for row in rows)


def test_consistent_help_ignores_extra_nonrepeated_main_content():
    header = [{"section": "header", "text": "Contact", "href": "/contact"},
              {"section": "header", "text": "Email", "href": "mailto:help@example.org"}]
    pages = [{"url": str(i), "title": str(i), "nav": [], "help": header + (
        [{"section": "main", "text": "Team", "href": "mailto:team@example.org"}]
        if i == 0 else [])} for i in range(3)]
    assert outcomes(check_cross_page(pages), "3.2.6") == ["PASS"]
    pages[2]["help"] = list(reversed(header))
    assert outcomes(check_cross_page(pages), "3.2.6") == ["NEEDS_REVIEW"]
    pages[2]["help"] = header[:1]
    assert outcomes(check_cross_page(pages), "3.2.6") == ["NEEDS_REVIEW"]


def test_form_inventory_includes_radio_cards_shadow_inputs_and_custom_controls(page):
    load(page, "contact-form.html")
    page.evaluate("""() => {
      const host=document.createElement('div');document.querySelector('form').append(host);
      host.attachShadow({mode:'open'}).innerHTML='<label>Shadow<input></label>';
      const custom=document.createElement('div');custom.tabIndex=0;
      document.querySelector('form').append(custom);
    }""")
    rows = check_forms_and_input_assistance(page)
    inventory = rows[-1]["detail"]["form_inventory"]
    assert inventory == {"forms": 1, "native_inputs": 2, "aria_controls": 12,
                         "custom_controls": 1}
    assert outcomes(rows, "3.3.1") == ["NEEDS_REVIEW"]
    assert any(row["rule_id"] == "form-field-no-name" for row in rows)
    assert not any(row["rule_id"] == "form-field-multiple-labels" for row in rows)


def test_buttons_and_links_are_not_form_name_controls(page):
    page.set_content('<a href="/one"></a><button></button>')
    assert all(row["result"] == "NOT_APPLICABLE"
               for row in check_forms_and_input_assistance(page))


def test_shadow_controls_keep_distinct_browser_names_and_counted_inputs(page):
    page.set_content('<form><div id="first"></div><div id="second"></div></form>')
    page.evaluate("""() => {
      document.querySelector('#first').attachShadow({mode:'open'}).innerHTML=
        '<span id="label">First shadow name</span><input aria-labelledby="label">';
      document.querySelector('#second').attachShadow({mode:'open'}).innerHTML=
        '<span id="label">Second shadow name</span><input aria-labelledby="label">';
    }""")
    rows = check_forms_and_input_assistance(page)
    name_rows = [row for row in rows if row["rule_id"] == "form-field-instructions"]
    names = {row["detail"].get("accessible_name") for row in name_rows}
    assert names == {"First shadow name", "Second shadow name"}
    assert not any(row["rule_id"] == "form-field-no-name" for row in rows)


def test_real_multiple_labels_have_their_own_rule(page):
    page.set_content('<label for="name">Name</label><label for="name">Full name</label>'
                     '<input id="name">')
    rows = check_forms_and_input_assistance(page)
    assert any(row["rule_id"] == "form-field-multiple-labels" and
               row["detail"]["label_count"] == 2 for row in rows)
    assert not any(row["rule_id"] == "form-field-no-name" for row in rows)


def test_offline_clone_never_posts_or_navigates_original_and_native_bubble_is_review(page):
    load(page, "contact-form.html")
    original = page.content()
    original_url = page.url
    result = observe_form_errors(page)
    assert result["tested"] is True
    assert result["method"] == "offline_network_blocked_clone"
    assert result["invalid_count"] == 1
    assert result["complete"] is False
    assert page.content() == original and page.url == original_url


def test_clone_observes_custom_error_text_association_and_announcement(page):
    page.set_content('''<form onsubmit="event.preventDefault();
      document.querySelector('input').setAttribute('aria-invalid','true');
      document.querySelector('#error').textContent='Enter your name';">
      <input id="name" aria-describedby="error"><div id="error" role="alert"></div>
      <button>Send</button></form>''')
    observation = observe_form_errors(page)
    assert observation["complete"] is True
    assert outcomes(check_forms_and_input_assistance(page), "3.3.1") == ["PASS"]


def test_required_native_form_cannot_pass_error_identification_without_text(page):
    page.set_content('<form><label>Name<input required></label><button>Send</button></form>')
    assert outcomes(check_forms_and_input_assistance(page), "3.3.1") == ["NEEDS_REVIEW"]


def test_clone_blocks_native_submit_fetch_beacon_and_navigation_at_network_boundary(page):
    received = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            received.append("GET")
            self.send_response(204)
            self.end_headers()

        def do_POST(self):
            received.append("POST")
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    destination = f"http://127.0.0.1:{server.server_port}/receive"
    try:
        page.set_content(f'''<form action="{destination}" method="post" onsubmit="
          fetch('{destination}', {{method:'POST'}}).catch(()=>{{}});
          navigator.sendBeacon('{destination}','test');
          this.submit();window.open('{destination}');event.preventDefault();">
          <input aria-label="Name"><button>Send</button></form>''')
        result = observe_form_errors(page)
        assert result["tested"] is True
        assert received == []
        assert page.url == "about:blank"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
