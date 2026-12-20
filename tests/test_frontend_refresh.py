"""Real-browser regressions for the compiled frontend and its local API."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from api.main import create_app
from playwright.sync_api import Browser, expect, sync_playwright

from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db


@contextmanager
def _server(db_path: Path):
    """Serve the real SPA/API against an isolated database without scanning targets."""
    with init_db(db_path):
        pass
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(db_path), log_level="error"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 20
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started, "The isolated dashboard server did not start"
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


def _assert_no_horizontal_overflow(page) -> None:
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
        "The page must reflow; wide tables may scroll inside their own region"
    )


def test_empty_workspace_can_launch_aaa_and_shows_real_authorization_error(browser, tmp_path):
    """A first scan must be reachable without any existing scan records."""
    with _server(tmp_path / "empty.db") as url:
        page = browser.new_page(viewport={"width": 375, "height": 812})
        try:
            page.goto(url)
            expect(page.get_by_role("heading", name="Start with a website.")).to_be_visible()
            assert page.locator("html").get_attribute("data-theme") == "light"
            _assert_no_horizontal_overflow(page)
            page.get_by_role("button", name="Create your first scan").click()
            page.get_by_label("WCAG 2.2 target").select_option("AAA")
            page.get_by_label("Authorized Target URL").fill("https://not-authorized.invalid/")
            expect(page.get_by_role("spinbutton")).to_have_count(0)
            expect(page.get_by_label("Pages in parallel")).to_have_count(0)
            expect(page.locator("form").get_by_role("combobox")).to_have_count(2)
            expect(page.get_by_text("every page it discovers", exact=False)).to_be_visible()
            with page.expect_request("**/api/scans/start") as requested:
                page.get_by_role("button", name="Start Authorized Scan").click()
            assert "max_pages" not in requested.value.post_data_json
            assert "max_concurrent_pages" not in requested.value.post_data_json
            assert requested.value.post_data_json["authorize_target"] is False
            assert requested.value.post_data_json["wcag_level"] == "AAA"
            assert requested.value.post_data_json["enable_ai"] is False
            expect(page.get_by_role("alert")).to_contain_text("not listed")
            _assert_no_horizontal_overflow(page)
            # The real backend rejects the request before creating a scan or downloading anything.
            assert page.request.get(f"{url}/api/scans").json()["scans"] == []
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
        finally:
            page.close()


@pytest.mark.parametrize("status", ["running", "failed"])
def test_unfinished_scan_does_not_offer_a_final_report(
    browser: Browser, tmp_path: Path, status: str,
) -> None:
    """A saved run without a worker must allow a new launch and flag partial results."""
    db_path = tmp_path / "unfinished.db"
    scan_id = _seed_aaa_finding(db_path)
    with init_db(db_path) as conn:
        conn.execute("UPDATE scans SET status=? WHERE id=?", (status, scan_id))
        conn.commit()
    with _server(db_path) as url:
        page = browser.new_page()
        try:
            page.goto(url)
            expect(page.get_by_text("Saved findings may be partial.", exact=False)).to_be_visible()
            expect(page.get_by_role("link", name="Report PDF")).to_have_count(0)
            expect(page.get_by_role("link", name="Summary PDF")).to_have_count(0)
            page.get_by_role("button", name="New scan", exact=True).click()
            expect(page.get_by_role("button", name="Start Authorized Scan")).to_be_enabled()
        finally:
            page.close()


def test_launch_progress_survives_navigation_and_reload(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real dashboard and event stream must follow one worker for an unlisted site."""
    finish = threading.Event()
    calls: list[int] = []
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: set())
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda host: True)
    monkeypatch.setattr(
        "api.routes.scans.load_config", lambda: AppConfig(output_dir=str(tmp_path / "reports")),
    )

    def worker(
        urls: list[str], cfg: AppConfig, *, progress: Callable[[str], None],
        preallocated_scan_id: int, **kwargs: object,
    ) -> None:
        assert urls == ["https://new.example/"] and cfg.wcag_level == "AAA"
        assert kwargs["authorized"] == {"new.example", "www.new.example"}
        calls.append(preallocated_scan_id)
        progress("crawl: discovering pages")
        progress("page 2/7: evidence and checks")
        assert finish.wait(60)

    monkeypatch.setattr("api.routes.scans.run_scan", worker)
    with _server(tmp_path / "progress.db") as url:
        page = browser.new_page(viewport={"width": 1440, "height": 920})
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        try:
            page.goto(url)
            page.get_by_role("button", name="Create your first scan").click()
            target = page.get_by_label("Authorized Target URL")
            target.fill("https://other.example/")
            consent = page.get_by_label("I have permission to scan this website")
            consent.check()
            target.fill("https://new.example/")
            expect(consent).not_to_be_checked()
            consent.check()
            page.get_by_label("WCAG 2.2 target").select_option("AAA")
            page.get_by_label("Regional reference").select_option("eu_eaa")
            page.get_by_label("Add optional local AI context checks").check()
            with page.expect_request("**/api/scans/start") as launched:
                page.get_by_role("button", name="Start Authorized Scan").click()
            assert launched.value.post_data_json["authorize_target"] is True
            assert "max_concurrent_pages" not in launched.value.post_data_json
            message = page.get_by_text("page 2/7: evidence and checks", exact=True)
            expect(message).to_be_visible(timeout=15_000)
            expect(page.get_by_label("Scan", exact=True)).to_have_value("1")
            expect(page.get_by_role("link", name="Report PDF")).to_have_count(0)
            page.get_by_role("button", name="Overview", exact=True).click()
            page.get_by_role("button", name="View progress").click()
            expect(message).to_be_visible()
            page.get_by_role("button", name="Refresh scan data").click()
            page.reload()
            expect(message).to_be_visible(timeout=15_000)
            expect(target).to_have_value("https://new.example/")
            expect(page.get_by_label("WCAG 2.2 target")).to_have_value("AAA")
            expect(page.get_by_label("Regional reference")).to_have_value("eu_eaa")
            expect(page.get_by_label("Add optional local AI context checks")).to_be_checked()
            expect(page.get_by_label("Pages in parallel")).to_have_count(0)
            expect(page.get_by_role("button", name="Scan in progress...")).to_be_disabled()
            page.get_by_text("Technical progress log", exact=True).click()
            log = page.get_by_label("Live scan progress log")
            assert log.inner_text().count("page 2/7") == 1
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
            finish.set()
            expect(page.get_by_role("button", name="Open Scan #1 Overview")).to_be_visible()
            expect(page.get_by_role("link", name="Report PDF")).to_be_visible()
            expect(consent).not_to_be_checked()
            expect(page.get_by_role("button", name="Start Authorized Scan")).to_be_enabled()
            assert calls == [1]
            assert not errors
        finally:
            finish.set()
            page.close()


def test_progress_reconnects_while_reviewing_an_older_scan(
    browser: Browser, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dropped stream replays once and completion leaves the selected report alone."""
    db_path = tmp_path / "reconnect.db"
    assert _seed_aaa_finding(db_path) == 1
    finish = threading.Event()
    calls: list[int] = []
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: {"second.example"})
    monkeypatch.setattr(
        "api.routes.scans.load_config", lambda: AppConfig(output_dir=str(tmp_path / "reports")),
    )

    def worker(
        urls: list[str], cfg: AppConfig, *, progress: Callable[[str], None],
        preallocated_scan_id: int, **kwargs: object,
    ) -> None:
        calls.append(preallocated_scan_id)
        progress("page 1/3: evidence and checks")
        assert finish.wait(60)

    monkeypatch.setattr("api.routes.scans.run_scan", worker)
    with _server(db_path) as url:
        page = browser.new_page()
        try:
            first = json.dumps({
                "event_id": 1, "scan_id": 2, "status": "running", "stage": "queued",
                "message": "Starting audit for https://second.example/",
                "pages_done": 0, "pages_total": 0, "elapsed_seconds": 0,
            })
            requests: list[str] = []
            page.on("request", lambda req: requests.append(req.url))
            page.route(
                "**/api/scans/2/stream",
                lambda route: route.fulfill(
                    content_type="text/event-stream", body=f"retry: 200\ndata: {first}\n\n",
                ),
                times=1,
            )
            page.goto(url)
            page.get_by_role("button", name="New scan", exact=True).click()
            page.get_by_label("Authorized Target URL").fill("https://second.example/")
            page.get_by_role("button", name="Start Authorized Scan").click()
            expect(page.get_by_text("page 1/3: evidence and checks", exact=True)).to_be_visible(
                timeout=15_000,
            )
            assert requests.count(f"{url}/api/scans/2/stream") >= 2
            page.get_by_text("Technical progress log", exact=True).click()
            log = page.get_by_label("Live scan progress log")
            assert log.inner_text().count("Starting audit for") == 1
            selector = page.get_by_label("Scan", exact=True)
            selector.select_option("1")
            page.get_by_role("button", name="Overview", exact=True).click()
            with page.expect_response("**/api/scans"):
                finish.set()
            page.get_by_role("button", name="New scan", exact=True).click()
            expect(page.get_by_role("button", name="Open Scan #2 Overview")).to_be_visible()
            expect(selector).to_have_value("1")
            expect(page.get_by_role("link", name="Report PDF")).to_have_attribute(
                "href", "/api/scans/1/export/full-pdf",
            )
            assert calls == [2]
        finally:
            finish.set()
            page.close()


@pytest.mark.parametrize(
    "guide_state", [
        "images", "wide_closeup", "ancestor", "ancestor_metadata", "broken_closeup",
        "missing", "empty_locations", "empty_guide", "legacy",
    ]
)
def test_finding_card_and_drawer_share_authoritative_location_and_image(
    browser, tmp_path, guide_state
):
    """A stale canonical target must never replace a recorded action-guide target."""
    db_path = tmp_path / "card-attribution.db"
    _seed_aaa_finding(db_path)
    controlled = browser.new_page(
        viewport={"width": 2000 if guide_state == "wide_closeup" else 500, "height": 220}
    )
    controlled.set_content(
        '<!doctype html><html lang="en"><title>Controlled evidence</title>'
        '<body><p id="own-target" style="border:3px solid red">'
        "Controlled own target screenshot for this rendering regression.</p></body></html>"
    )
    screenshot = controlled.screenshot()
    controlled.close()
    own_image = "/controlled-card/own-context.png"
    wrong_image = "/controlled-card/stale-root.png"
    has_images = guide_state in {
        "images", "wide_closeup", "ancestor", "ancestor_metadata", "broken_closeup"
    }
    guide = {"locations": []}
    if has_images or guide_state == "missing":
        guide["locations"] = [
            {
                "selector": "#own-target",
                "url": "https://public.example/own-page",
                "screenshot_url": "/controlled-card/stale-alias.png"
                if has_images
                else "",
                "images": [
                    {"url": "/controlled-card/own-crop.png", "kind": "element_screenshot",
                     **({"view_label": "Ancestor context"} if guide_state == "ancestor" else {}),
                     **({"capture": {"capture": {"evidence_scope": "ancestor_context"}}}
                        if guide_state == "ancestor_metadata" else {})},
                    {"url": own_image, "kind": "viewport_highlight_screenshot"},
                ]
                if has_images
                else [],
                "unavailable_reason": "Controlled own-target capture is unavailable.",
            },
            {"selector": "#second-target", "url": "https://public.example/second-page"},
        ]
    elif guide_state == "empty_guide":
        guide = {}

    with _server(db_path) as url:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        image_requests = []

        def attach_conflicting_root(route):
            response = route.fetch()
            body = response.json()
            for finding in body["findings"]:
                finding["selector"] = "#canonical-root"
                finding["display_selector"] = "#stale-display-selector"
                finding["url"] = "https://public.example/stale-root-page"
                finding["screenshot_url"] = wrong_image
                finding["occurrence_count"] = 1
                finding["occurrences"] = []
                finding["affected_urls_list"] = []
                if guide_state == "legacy":
                    finding.pop("action_guide", None)
                else:
                    finding["action_guide"] = guide
            route.fulfill(response=response, json=body)

        def serve_controlled_image(route):
            image_requests.append(route.request.url.rsplit("/", 1)[-1])
            if guide_state == "broken_closeup" and route.request.url.endswith("own-crop.png"):
                route.fulfill(status=404)
                return
            route.fulfill(content_type="image/png", body=screenshot)

        page.route("**/api/scans/1/findings*", attach_conflicting_root)
        page.route("**/controlled-card/*.png", serve_controlled_image)
        try:
            # Observe the real normal findings response before checking rendering.
            with page.expect_request_finished(
                lambda request: request.url == f"{url}/api/scans/1/findings",
                timeout=30_000,
            ) as ready:
                page.goto(url)
                page.get_by_role("button", name="Findings & fixes", exact=True).click()
            response = ready.value.response()
            assert response is not None
            assert response.status == 200
            assert response.finished() is None
            # Other initial API requests also gate every audit view in App.tsx.
            expect(
                page.get_by_role("heading", name="Loading your audit", exact=True)
            ).to_have_count(0, timeout=30_000)
            card = page.locator(".finding-row").first
            expect(card).to_be_visible()
            if guide_state == "legacy":
                selector = "#stale-display-selector"
                recorded_url = "https://public.example/stale-root-page"
                expected_image = wrong_image
            elif has_images or guide_state == "missing":
                selector = "#own-target"
                recorded_url = "https://public.example/own-page"
                expected_image = own_image if has_images else None
                expect(card).to_contain_text("2 recorded occurrences · showing location 1")
            else:
                selector = "Exact selector not recorded"
                recorded_url = "Page URL not recorded"
                expected_image = None
                expect(card).to_contain_text("No recorded location was provided.")
            expect(card.locator(".finding-row-selector")).to_have_text(selector)
            expect(card.locator(".finding-row-location")).to_have_text(recorded_url)
            if expected_image:
                expect(card.locator(".finding-thumbnail img")).to_have_attribute(
                    "src", expected_image
                )
                expect(card.locator(".finding-thumbnail img")).to_have_js_property(
                    "complete", True
                )
                assert card.locator(".finding-thumbnail img").evaluate(
                    "image => image.complete && image.naturalWidth > 0"
                )
                expect(page.locator(".finding-list-meta")).to_contain_text(
                    "1 with a captured screenshot"
                )
            else:
                expect(card.locator(".finding-thumbnail img")).to_have_count(0)
                expect(page.locator(".finding-list-meta")).to_contain_text(
                    "0 with a captured screenshot"
                )
            card.get_by_role(
                "button", name="View details for Enhanced contrast needs repair"
            ).click()
            dialog = page.get_by_role("dialog")
            expect(dialog.locator(".exact-location code")).to_have_text(
                selector
                if has_images or guide_state in {"missing", "legacy"}
                else "Exact element selector not recorded"
            )
            expect(dialog.locator(".exact-location strong")).to_have_text(recorded_url)
            if expected_image:
                expect(dialog.locator(".evidence-figure img")).to_have_attribute(
                    "src", expected_image
                )
            else:
                expect(dialog.locator(".evidence-figure img")).to_have_count(0)
                expect(dialog).to_contain_text("Screenshot unavailable")
            closeup = dialog.locator(".evidence-close-up")
            if guide_state in {"images", "wide_closeup"}:
                expect(closeup.locator("img")).to_be_visible()
                expect(closeup.locator("img")).to_have_attribute(
                    "src", "/controlled-card/own-crop.png"
                )
                expect(closeup.locator("img")).to_have_js_property("complete", True)
                assert closeup.locator("img").evaluate("image => image.naturalWidth > 0")
                assert closeup.evaluate("element => !element.closest('details')")
                if guide_state == "wide_closeup":
                    frame = closeup.get_by_role("region", name="Recorded target close-up image;")
                    expect(frame).to_be_visible()
                    assert closeup.locator("img").evaluate(
                        "image => image.getBoundingClientRect().width === image.naturalWidth"
                    ), "Wide defect captures must retain their original detail"
                    assert frame.evaluate("element => element.scrollWidth > element.clientWidth")
                    _assert_no_horizontal_overflow(page)
                    page.set_viewport_size({"width": 320, "height": 812})
                    _assert_no_horizontal_overflow(page)
                    frame.focus()
                    expect(frame).to_be_focused()
                    page.keyboard.press("ArrowRight")
                    page.wait_for_function(
                        "document.querySelector('.close-up-image-frame').scrollLeft > 0"
                    )
                    assert closeup.locator("img").evaluate(
                        "image => image.getBoundingClientRect().width === image.naturalWidth"
                    )
            elif guide_state == "broken_closeup":
                expect(closeup.locator(".close-up-unavailable")).to_be_visible()
                expect(closeup).to_contain_text("This target's close-up could not be loaded.")
                expect(closeup.locator("img")).to_have_count(0)
            else:
                expect(closeup).to_have_count(0)
            if guide_state == "missing":
                expect(card).to_contain_text("Controlled own-target capture is unavailable.")
                expect(dialog).to_contain_text("Controlled own-target capture is unavailable.")
            elif guide_state in {"empty_guide", "empty_locations"}:
                expect(dialog).to_contain_text("No recorded location")
            if guide_state != "legacy":
                expect(card).not_to_contain_text("stale-root-page")
                expect(card).not_to_contain_text("stale-display-selector")
                assert "stale-root.png" not in image_requests
                assert "stale-alias.png" not in image_requests
            if has_images:
                dialog.get_by_label("Choose recorded location").select_option("1")
                expect(dialog.locator(".exact-location code")).to_have_text("#second-target")
                expect(dialog.locator(".evidence-close-up")).to_have_count(0)
                expect(dialog.locator(".evidence-figure img")).to_have_count(0)
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
            page.keyboard.press("Escape")
            _assert_no_horizontal_overflow(page)
        finally:
            page.close()


def _seed_aaa_finding(
    db_path: Path, *, target_url: str = "https://public.example/"
) -> int:
    with init_db(db_path) as conn:
        scan_id = repo.create_scan(
            conn,
            [target_url],
            {
                "wcag_level": "AAA",
                "ai_analysis_enabled": False,
            },
            str(db_path.parent / "artifacts"),
        )
        page_id = repo.create_page(conn, scan_id, target_url)
        conn.execute(
            "UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (page_id,)
        )
        check_id = repo.add_check_result(
            conn,
            page_id=page_id,
            rule_id="color-contrast-enhanced",
            criterion="1.4.6",
            result="FAIL",
            detail=json.dumps(
                {
                    "selector": "#intro",
                    "actual_result": "Measured text contrast is below the enhanced threshold.",
                }
            ),
        )
        repo.add_finding(
            conn,
            check_result_id=check_id,
            fingerprint="frontend-aaa-fixture",
            wcag_criterion="1.4.6",
            severity="MEDIUM",
            title="Enhanced contrast needs repair",
            rule_id="color-contrast-enhanced",
            selector="#intro",
            dom_snippet='<p id="intro">Controlled UI fixture</p>',
            observed_condition=(
                "Synthetic fixture observation: the recorded enhanced contrast check failed."
            ),
        )
        conn.execute("UPDATE scans SET status='completed' WHERE id=?", (scan_id,))
        conn.commit()
    return scan_id


def test_real_aaa_overview_and_readable_finding_dialog_keyboard_and_mobile(browser, tmp_path):
    db_path = tmp_path / "aaa.db"
    _seed_aaa_finding(db_path, target_url="https://public.example/this-is-a-long-scan-url/index")
    with _server(db_path) as url:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        runtime_errors = []
        page.on("pageerror", lambda error: runtime_errors.append(str(error)))
        try:
            page.goto(url)
            expect(page.get_by_role("heading", name="Know what needs attention.")).to_be_visible(
                timeout=30_000
            )
            expect(page.locator(".target-pill")).to_have_text("WCAG 2.2 · AAA")
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
            picker = page.locator("#scan-selector")
            expect(picker).to_be_visible()
            assert picker.evaluate("""el => {
                const r = el.getBoundingClientRect();
                const owner = el.closest('.scan-picker').getBoundingClientRect();
                return r.width > 0 && r.left >= Math.max(0, owner.left)
                    && r.right <= Math.min(innerWidth, owner.right)
                    && document.elementFromPoint(r.right - 8, r.top + r.height / 2) === el;
            }"""), "The entire scan picker and its dropdown arrow must remain reachable"
            page.set_viewport_size({"width": 1440, "height": 1000})
            page.get_by_label("Filter criteria by level").select_option("AAA")
            assert page.locator(".data-table tbody tr").count() == 31
            # Run actual axe against the rendered first-party interface.
            page.add_script_tag(path=str(Path("src/a11y_audit/checks/axe.min.js").resolve()))
            violations = page.evaluate(
                """async () => (await axe.run(document, {runOnly: {
                    type:'tag', values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']
                }})).violations"""
            )
            assert not violations, [
                (v["id"], [n["target"] for n in v["nodes"]]) for v in violations
            ]
            page.get_by_role("button", name="Switch to dark theme").click()
            assert page.locator("html").get_attribute("data-theme") == "dark"
            assert page.evaluate("getComputedStyle(document.body).backgroundColor") == (
                "rgb(9, 13, 22)"
            )
            page.get_by_role("button", name="Switch to light theme").click()
            page.get_by_role("button", name="Findings & fixes", exact=True).click()
            open_button = page.get_by_role(
                "button", name="View details for Enhanced contrast needs repair"
            )
            open_button.click()
            dialog = page.get_by_role("dialog")
            expect(dialog).to_be_visible()
            for title in [
                "What WCAG requires",
                "Where it is missing",
                "What was observed",
                "How to fix it",
                "Reproduce & verify",
            ]:
                expect(dialog.get_by_role("heading", name=title)).to_be_visible()
            expect(dialog).to_contain_text("Contrast (Enhanced)")
            expect(dialog).to_contain_text("#intro")
            assert page.locator(".app-shell").get_attribute("inert") is not None
            page.keyboard.press("Shift+Tab")
            assert page.evaluate(
                "document.querySelector('[role=dialog]').contains(document.activeElement)"
            )
            page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
            expect(open_button).to_be_focused()
            assert page.locator(".app-shell").get_attribute("inert") is None
            page.get_by_role("button", name="Review queue", exact=True).click()
            confirmed = page.get_by_role("button", name="Confirm Fail")
            passed = page.get_by_role("button", name="Mark Pass")
            expect(confirmed).to_have_attribute("aria-pressed", "true")
            page.keyboard.press("2")
            expect(confirmed).to_have_attribute("aria-pressed", "true")
            page.keyboard.press("Alt+2")
            expect(passed).to_have_attribute("aria-pressed", "true")
            # Keyboard choice alone must not invent a persisted human review.
            assert (
                page.request.get(f"{url}/api/scans/1/review-queue").json()["progress"]["resolved"]
                == 0
            )
            page.get_by_role("button", name="Findings & fixes", exact=True).click()
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
            open_button.click()
            _assert_no_horizontal_overflow(page)
            expect(page.get_by_role("button", name="Close finding details")).to_be_visible()
            assert runtime_errors == []
        finally:
            page.close()


def test_scan_list_failure_has_explicit_retry_instead_of_false_empty_success(browser, tmp_path):
    """A controlled failed response tests the error state; it is not live audit evidence."""
    with _server(tmp_path / "failure.db") as url:
        page = browser.new_page()
        try:
            page.route(
                "**/api/scans",
                lambda route: route.fulfill(
                    status=503, json={"detail": "Controlled service failure"}
                ),
            )
            page.goto(url)
            expect(page.get_by_role("alert")).to_contain_text("Controlled service failure")
            expect(page.get_by_role("heading", name="Start with a website.")).to_have_count(0)
            page.unroute("**/api/scans")
            page.get_by_role("button", name="Try again").click()
            expect(page.get_by_role("heading", name="Start with a website.")).to_be_visible()
        finally:
            page.close()


def test_evidence_first_drawer_switches_recorded_targets_and_never_invents_missing_capture(
    browser, tmp_path
):
    """Controlled transport fixtures verify rendering; they are not live audit findings."""
    db_path = tmp_path / "evidence-ui.db"
    _seed_aaa_finding(db_path)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    page.set_content(
        """<!doctype html><html lang="en"><title>Controlled capture</title>
        <body style="margin:0;padding:48px;background:#fff;font:18px Arial">
        <h1>Controlled UI evidence fixture</h1>
        <p id="intro" style="color:#777;border:3px solid #b91c1c;padding:12px">
        Recorded text target for the frontend rendering test.</p></body></html>"""
    )
    screenshot = page.screenshot(path=str(tmp_path / "controlled-context.png"))
    page.close()
    guide = {
        "requirement": "Controlled criterion: text needs at least 7:1 contrast.",
        "observed": "Controlled observation: inspect each target's own evidence.",
        "verification_steps": ["Primary guide verification must not reach other targets."],
        "source_applied": False,
        "verification_status": "UNVERIFIED",
        "limitations": ["Controlled transport fixture; not an actual website audit."],
        "locations": [
            {
                "url": "https://public.example/first",
                "selector": "#intro",
                "observation": "Controlled first target observation.",
                "source_html": '<p id="intro">Controlled first target</p>',
                "images": [
                    {
                        "url": "/controlled-evidence/context.png",
                        "kind": "viewport_highlight_screenshot",
                        "caption": "Controlled capture with the recorded target locator.",
                    },
                    {
                        "url": "/controlled-evidence/viewport.png",
                        "kind": "viewport_screenshot",
                        "caption": "Controlled unmarked page context.",
                    },
                    {
                        "url": "/controlled-evidence/element.png",
                        "kind": "element_screenshot",
                        "caption": "Controlled close-up view.",
                    },
                    {
                        "url": "/controlled-evidence/crop.png",
                        "kind": "screenshot_crop",
                        "caption": "Controlled target crop.",
                    },
                    {
                        "url": "/controlled-evidence/ancestor.png",
                        "kind": "element_screenshot",
                        "view_label": "Ancestor context",
                        "caption": "Controlled ancestor context with a target locator.",
                    },
                ],
                "viewport": {"width": 1440, "height": 1000},
                "bounds": {"x": 48, "y": 120, "width": 500, "height": 48},
                "coordinate_space": "viewport_css_pixels",
                "scroll": {"x": 0, "y": 140},
                "device_pixel_ratio": 1,
                "measurements": [
                    {
                        "label": "Text contrast",
                        "current": "4.478:1",
                        "required": "7:1",
                        "recommended": "7.005:1",
                        "provenance": "Controlled values for the rendering test.",
                    }
                ],
                "contrast": {
                    "foreground": "#777777",
                    "background": "#ffffff",
                    "recommended_foreground": "#595959",
                    "recommended_background": "#ffffff",
                    "observed_ratio": 4.478,
                    "required_ratio": 7,
                    "recommended_ratio": 7.005,
                },
                "source_change": "#intro { color: #595959; }",
                "repair_steps": ["Change only the recorded first target colour."],
                "verification_steps": ["Re-measure the first target in all visible states."],
            },
            {
                "url": "https://public.example/second",
                "selector": "#download",
                "observation": "Controlled second target is too small.",
                "source_html": '<button id="download">Download document</button>',
                "images": [
                    {
                        "url": "/controlled-evidence/second.png",
                        "kind": "element_screenshot",
                        "caption": "Controlled second target evidence.",
                    }
                ],
                "measurements": [
                    {
                        "label": "Clickable width",
                        "current": "28",
                        "required": "44",
                        "recommended": "44",
                        "unit": "CSS px",
                    }
                ],
                "source_change": "#download { min-width: 44px; }",
                "repair_steps": ["Increase the recorded second target width."],
                "verification_steps": ["Check second target dimensions and exceptions."],
            },
            {
                "url": "https://public.example/third",
                "selector": "#not-captured",
                "images": [],
                "unavailable_reason": "Controlled capture failed: target was not visible.",
                "measurements": [],
                "repair_steps": [],
                "verification_steps": ["Re-capture the third target before a visual decision."],
            },
            {
                "url": "https://public.example/fourth",
                "selector": "#missing-file",
                "images": [{"url": "/controlled-evidence/missing.png"}],
                "measurements": [],
                "contrast": {
                    "foreground": "#777777",
                    "background": "#ffffff",
                    "observed_ratio": 6.9999,
                    "required_ratio": 7,
                    "recommended_ratio": None,
                    "threshold_basis": "conservative_normal_text_unknown_size",
                },
                "limitations": ["Controlled current-target uncertainty remains unresolved."],
                "repair_steps": [],
            },
        ],
    }
    with _server(db_path) as url:
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        runtime_errors = []
        page.on("pageerror", lambda error: runtime_errors.append(str(error)))

        def attach_controlled_evidence(route):
            response = route.fetch()
            body = response.json()
            for finding in body["findings"]:
                finding["action_guide"] = guide
                finding["screenshot_url"] = "/controlled-evidence/context.png"
                finding["after_code"] = "#intro { color: #000000; } /* legacy suggestion */"
                finding["repro_steps"] = [
                    "Primary legacy reproduction must not reach other targets."
                ]
            route.fulfill(response=response, json=body)

        page.route("**/api/scans/1/findings*", attach_controlled_evidence)
        page.route(
            "**/controlled-evidence/*.png",
            lambda route: (
                route.fulfill(status=404)
                if route.request.url.endswith("missing.png")
                else route.fulfill(content_type="image/png", body=screenshot)
            ),
        )
        try:
            with page.expect_request_finished(
                lambda request: request.url == f"{url}/api/scans/1/findings",
                timeout=30_000,
            ) as ready:
                page.goto(url)
                page.get_by_role("button", name="Findings & fixes", exact=True).click()
            response = ready.value.response()
            assert response is not None and response.status == 200
            expect(
                page.get_by_role("heading", name="Loading your audit", exact=True)
            ).to_have_count(0, timeout=30_000)
            expect(page.locator(".finding-thumbnail img")).to_be_visible()
            page.get_by_role(
                "button", name="View details for Enhanced contrast needs repair"
            ).click()
            dialog = page.get_by_role("dialog")
            announcer = dialog.get_by_role("status")
            expect(announcer).to_have_count(1)
            expect(announcer).to_have_attribute("aria-live", "polite")
            expect(announcer).to_have_attribute("aria-atomic", "true")
            expect(announcer).to_have_text("")
            assert announcer.evaluate("element => !element.closest('[inert]')")
            expect(page.locator(".app-shell")).to_have_attribute("inert", "")
            captured = dialog.get_by_role("img", name="Captured evidence at #intro")
            expect(captured).to_be_visible()
            expect(captured).to_have_js_property("complete", True, timeout=30_000)
            assert captured.evaluate("image => image.complete && image.naturalWidth > 0")
            assert captured.evaluate("image => !image.closest('details')")
            expect(dialog).to_contain_text("1440 × 1000 CSS px")
            expect(dialog).to_contain_text("viewport css pixels")
            expect(dialog).to_contain_text("x 0, y 140 CSS px")
            for label in ("Captured evidence views", "Recorded and proposed colours"):
                expect(dialog.get_by_role("group", name=label, exact=True)).to_be_visible()
            expect(dialog.get_by_role("region", name="Suggested source change")).to_be_visible()
            expect(dialog).to_contain_text("#595959")
            expect(dialog.get_by_label("Suggested source change")).to_contain_text(
                "#intro { color: #595959; }"
            )
            expect(dialog.get_by_role("button", name="Page context", exact=True)).to_have_attribute(
                "aria-pressed", "true"
            )
            dialog.get_by_role("button", name="Unmarked page context").click()
            expect(dialog).to_contain_text("Controlled unmarked page context.")
            dialog.get_by_role("button", name="Target crop").click()
            expect(dialog).to_contain_text("Controlled target crop.")
            dialog.get_by_role("button", name="Ancestor context", exact=True).click()
            expect(dialog).to_contain_text("Controlled ancestor context with a target locator.")
            expect(captured).to_have_attribute("src", "/controlled-evidence/ancestor.png")
            dialog.get_by_role("button", name="Element close-up").click()
            expect(dialog.get_by_role("button", name="Element close-up")).to_have_attribute(
                "aria-pressed", "true"
            )
            page.screenshot(path=str(tmp_path / "evidence-desktop.png"), full_page=True)
            dialog.get_by_label("Choose recorded location").select_option("1")
            expect(announcer).to_have_text("Showing recorded location 2 of 4")
            assert announcer.evaluate("element => !element.closest('[inert]')")
            expect(dialog).to_contain_text("Controlled second target is too small.")
            expect(dialog.get_by_label("Suggested source change")).to_contain_text(
                "#download { min-width: 44px; }"
            )
            expect(dialog.get_by_label("Suggested source change")).not_to_contain_text("#595959")
            expect(dialog).to_contain_text("28 CSS px")
            expect(dialog).not_to_contain_text("Re-measure the first target")
            dialog.locator("details.technical-details summary").click()
            expect(dialog.get_by_role("region", name="Captured HTML")).to_be_visible()
            expect(dialog.get_by_label("Captured HTML")).to_contain_text('id="download"')
            expect(dialog.get_by_label("Captured HTML")).not_to_contain_text('id="intro"')
            # Control only clipboard I/O; exercise the real copy button and feedback.
            page.evaluate("""() => {
                Object.defineProperty(navigator, 'clipboard', {configurable: true,
                    value: {writeText: async value => {
                        window.__controlledCopiedRepair = value;
                    }}});
            }""")
            dialog.get_by_role("button", name="Copy fix guidance", exact=True).click()
            expect(announcer).to_have_text("Fix guidance copied")
            assert announcer.evaluate("element => !element.closest('[inert]')")
            written_fix = page.evaluate("window.__controlledCopiedRepair")
            assert "Increase the recorded second target width." in written_fix
            assert "#download { min-width: 44px; }" in written_fix
            assert "#intro" not in written_fix
            page.evaluate("""() => {
                navigator.clipboard.writeText = async () => {
                    throw new Error('Controlled clipboard denial');
                };
            }""")
            dialog.get_by_role("button", name="Fix copied", exact=True).click()
            expect(announcer).to_have_text(
                "Unable to copy the fix. Select and copy the text instead."
            )
            expect(
                dialog.get_by_role("button", name="Copy fix guidance", exact=True)
            ).to_be_visible()
            expect(dialog.get_by_role("button", name="Fix copied", exact=True)).to_have_count(0)
            assert announcer.evaluate("element => !element.closest('[inert]')")
            expect(page.locator(".app-shell")).to_have_attribute("inert", "")
            dialog.get_by_label("Choose recorded location").select_option("2")
            expect(dialog).to_contain_text("Controlled capture failed: target was not visible.")
            expect(dialog.locator(".evidence-figure img")).to_have_count(0)
            expect(dialog.get_by_label("Suggested source change")).to_have_count(0)
            expect(dialog.locator(".contrast-comparison")).to_have_count(0)
            expect(dialog.get_by_label("Captured HTML")).to_have_count(0)
            page.screenshot(path=str(tmp_path / "evidence-unavailable-desktop.png"), full_page=True)
            dialog.get_by_label("Choose recorded location").select_option("3")
            expect(dialog).to_contain_text("Saved screenshot could not be loaded")
            expect(dialog).not_to_contain_text("Primary legacy reproduction")
            expect(dialog).not_to_contain_text("Primary guide verification")
            expect(dialog).not_to_contain_text("Controlled observation: inspect each target")
            expect(dialog).to_contain_text("Colour preview unavailable")
            expect(dialog).to_contain_text(
                "Controlled current-target uncertainty remains unresolved."
            )
            expect(dialog).to_contain_text(
                "Normal-text threshold used; font classification unavailable."
            )
            expect(dialog).not_to_contain_text("conservative_normal_text_unknown_size")
            expect(dialog.locator(".contrast-sample.proposed strong")).to_have_text(
                "Ratio not recorded"
            )
            dialog.get_by_label("Choose recorded location").select_option("0")
            expect(dialog.get_by_role("img", name="Captured evidence at #intro")).to_be_visible()
            dialog.get_by_role("button", name="Page context", exact=True).hover()
            page.add_script_tag(path=str(Path("src/a11y_audit/checks/axe.min.js").resolve()))
            violations = page.evaluate(
                """async () => (await axe.run(document, {runOnly: {
                type:'tag', values:['wcag2a','wcag2aa','wcag21a','wcag21aa','wcag22aa']
                }})).violations"""
            )
            assert not violations, [
                (v["id"], [n["target"] for n in v["nodes"]]) for v in violations
            ]
            page.set_viewport_size({"width": 320, "height": 812})
            _assert_no_horizontal_overflow(page)
            assert dialog.evaluate("element => element.scrollWidth <= element.clientWidth")
            page.screenshot(path=str(tmp_path / "evidence-mobile.png"), full_page=True)
            page.keyboard.press("Escape")
            expect(dialog).to_have_count(0)
            # A near-threshold failure must not be rounded into an apparent pass.
            # Empty authoritative guidance must suppress a conflicting legacy proposal.
            primary = guide["locations"][0]
            primary["source_change"] = ""
            primary["repair_steps"] = []
            primary["contrast"]["observed_ratio"] = 6.9999
            primary["measurements"][0]["current"] = "6.999:1"
            page.get_by_role("button", name="Refresh scan data").click()
            page.get_by_role(
                "button", name="View details for Enhanced contrast needs repair"
            ).click()
            expect(
                page.get_by_role("dialog").locator(".contrast-sample:not(.proposed) strong")
            ).to_have_text("6.999:1")
            expect(
                page.get_by_role("dialog").get_by_label("Suggested source change")
            ).to_have_count(0)
            expect(page.get_by_role("dialog")).not_to_contain_text("legacy suggestion")
            page.keyboard.press("Escape")
            assert runtime_errors == []
        finally:
            page.close()
