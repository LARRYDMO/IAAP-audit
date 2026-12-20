"""Saved-snapshot remediation previews must be isolated, scoped, and truthful."""

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.remediation import templates
from a11y_audit.remediation.suggest import RemediationSuggestion


def _suggestion(selector: str) -> RemediationSuggestion:
    """Return deterministic advice so these tests exercise preview orchestration."""
    return RemediationSuggestion(
        root_cause="The control has no accessible name.",
        recommended_change=f"Add an accessible name to {selector}.",
        before_code=f'<button id="{selector.lstrip("#")}"></button>',
        after_code='<button aria-label="Target control"></button>',
        implementation_instructions="Update the named control in the website source.",
        validation_criteria=["Verify that the control has its intended accessible name."],
    )


def _scan_with_findings(
    tmp_path: Path, selectors: list[str], snapshot: str | None
) -> tuple[sqlite3.Connection, int, list[int]]:
    """Create recorded findings and optional immutable rendered HTML evidence."""
    conn = init_db(tmp_path / "preview.db")
    url = "https://example.invalid/recorded-page"
    scan_id = repo.create_scan(conn, [url], {}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, url)
    finding_ids = []
    for selector in selectors:
        check_id = repo.add_check_result(conn, page_id, "button-name", "FAIL", detail="{}")
        finding_ids.append(
            repo.add_finding(
                conn,
                fingerprint=selector,
                title="Button has no accessible name",
                check_result_id=check_id,
                rule_id="button-name",
                selector=selector,
                dom_snippet=f'<button id="{selector.lstrip("#")}"></button>',
                wcag_criterion="4.1.2",
                affected_urls=json.dumps([url]),
            )
        )
    if snapshot is not None:
        path = tmp_path / "recorded.html"
        path.write_text(snapshot, encoding="utf-8")
        repo.add_evidence(
            conn, page_id=page_id, evidence_type="rendered_html", file_path=str(path)
        )
    return conn, scan_id, finding_ids


def test_each_finding_uses_original_snapshot_without_scripts_or_network(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two previews start unpatched and cannot execute or fetch saved page code."""
    snapshot = """<!doctype html><html><body>
      <button id="first"></button><button id="second"></button>
      <script>document.body.dataset.savedScript = 'ran';</script>
      <img src="https://example.invalid/external-image.png">
    </body></html>"""
    conn, scan_id, _ = _scan_with_findings(tmp_path, ["#first", "#second"], snapshot)
    context_options: list[dict[str, Any]] = []
    aborted_requests: list[str] = []
    states: list[str] = []
    original_new_context = Browser.new_context
    original_route = BrowserContext.route
    original_validate = templates.validate_rule_fix_in_playwright

    def record_context(browser: Browser, **kwargs: Any) -> BrowserContext:
        context_options.append(kwargs)
        return original_new_context(browser, **kwargs)

    def record_route(context: BrowserContext, url: Any, handler: Any, **kwargs: Any) -> None:
        def record_abort(route: Any) -> None:
            aborted_requests.append(route.request.url)
            handler(route)

        original_route(context, url, record_abort, **kwargs)

    def validate_snapshot(**kwargs: Any) -> dict[str, Any]:
        page = kwargs["page"]
        assert page.url == "about:blank"
        assert page.locator("[aria-label]").count() == 0
        assert page.locator("body").get_attribute("data-saved-script") is None
        assert page.evaluate("() => document.body.dataset.savedScript || ''") == ""
        states.append(page.content())
        return original_validate(**kwargs)

    def forbidden_navigation(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("A preview must not navigate to a live or file URL")

    monkeypatch.setattr(Browser, "new_context", record_context)
    monkeypatch.setattr(BrowserContext, "route", record_route)
    monkeypatch.setattr(Page, "goto", forbidden_navigation)
    monkeypatch.setattr(templates, "generate_rule_fix", lambda **kw: _suggestion(kw["selector"]))
    monkeypatch.setattr(templates, "validate_rule_fix_in_playwright", validate_snapshot)
    try:
        results = templates.regenerate_scan_remediations(conn, scan_id)
        assert len(results) == len(states) == len(context_options) == 2
        assert states[0] == states[1]
        assert aborted_requests == ["https://example.invalid/external-image.png"] * 2
        assert all(options["java_script_enabled"] is False for options in context_options)
        assert all(options["offline"] is True for options in context_options)
        assert all(options["service_workers"] == "block" for options in context_options)
        for result in results:
            verification = result["remediation_verification"]
            assert verification["status"] == "PASS"
            assert verification["verification_scope"] == "browser_snapshot_preview"
            assert verification["source_applied"] is False
        assert (tmp_path / "recorded.html").read_text(encoding="utf-8") == snapshot
    finally:
        conn.close()


def test_missing_snapshot_retains_advice_without_live_navigation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing evidence produces useful advice and an explicitly inconclusive preview."""
    conn, scan_id, finding_ids = _scan_with_findings(tmp_path, ["#first"], None)
    monkeypatch.setattr(templates, "generate_rule_fix", lambda **kw: _suggestion(kw["selector"]))

    def unexpected_page(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("No preview page should be created without saved HTML")

    monkeypatch.setattr(BrowserContext, "new_page", unexpected_page)
    try:
        result = templates.regenerate_scan_remediations(conn, scan_id)[0]
        assert result["recommendation"] == "Add an accessible name to #first."
        verification = result["remediation_verification"]
        assert verification["status"] == "INCONCLUSIVE"
        assert verification["verified_by_rescan"] is False
        assert "evidence is unavailable" in verification["details"]
        stored = conn.execute(
            "SELECT recommendation, remediation_verification FROM findings WHERE id = ?",
            (finding_ids[0],),
        ).fetchone()
        assert stored["recommendation"] == result["recommendation"]
        assert json.loads(stored["remediation_verification"]) == verification
    finally:
        conn.close()


def test_parallel_previews_preserve_order_and_reuse_only_unmodified_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two workers may share immutable source bytes but never a changed browser page."""
    selectors = [f"#btn{idx}" for idx in range(8)]
    snapshot = "".join(f'<button id="{sel[1:]}"></button>' for sel in selectors)
    conn, scan_id, finding_ids = _scan_with_findings(tmp_path, selectors, snapshot)
    reads: list[Path] = []
    browser_pages: dict[str, int] = {}
    closed: set[int] = set()
    rendezvous = threading.Barrier(2, timeout=45)
    original_read = Path.read_text
    original_validate = templates.validate_rule_fix_in_playwright

    def read(path: Path, **kwargs: Any) -> str:
        if path.name == "recorded.html":
            reads.append(path)
        return original_read(path, **kwargs)

    def generate(**kwargs: Any) -> RemediationSuggestion:
        selector = kwargs["selector"]
        suggestion = _suggestion(selector)
        if selector in {"#btn2", "#btn3"}:
            return suggestion
        return suggestion.model_copy(update={"after_code": ""})

    def validate(**kwargs: Any) -> dict[str, Any]:
        selector = kwargs["selector"]
        page = kwargs["page"]
        if selector in {"#btn0", "#btn1"}:
            rendezvous.wait()
        assert page.locator("[aria-label]").count() == 0
        page_id = id(page)
        browser_pages[selector] = page_id
        page.once("close", lambda _: closed.add(page_id))
        return original_validate(**kwargs)

    monkeypatch.setattr(Path, "read_text", read)
    monkeypatch.setattr(templates, "generate_rule_fix", generate)
    monkeypatch.setattr(templates, "validate_rule_fix_in_playwright", validate)
    try:
        results = templates.regenerate_scan_remediations(conn, scan_id, max_workers=2)
        assert [result["id"] for result in results] == finding_ids
        assert [result["remediation_verification"]["status"] for result in results] == [
            "NEEDS_REVIEW", "NEEDS_REVIEW", "PASS", "PASS",
            "NEEDS_REVIEW", "NEEDS_REVIEW", "NEEDS_REVIEW", "NEEDS_REVIEW",
        ]
        assert reads == [tmp_path / "recorded.html"]
        assert len(set(browser_pages.values())) == 4
        assert closed == set(browser_pages.values())
        stored = conn.execute(
            "SELECT id, remediation_verification FROM findings ORDER BY id"
        ).fetchall()
        assert [(r["id"], json.loads(r["remediation_verification"])) for r in stored] == [
            (r["id"], r["remediation_verification"]) for r in results
        ]
    finally:
        conn.close()


def test_failed_row_does_not_reuse_another_rows_variables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A generation error on either side of a valid row does not stop later advice."""
    conn, scan_id, _ = _scan_with_findings(tmp_path, ["#first", "#second", "#third"], None)

    def generate(**kwargs: Any) -> RemediationSuggestion:
        if kwargs["selector"] != "#second":
            raise ValueError("Synthetic generation failure")
        return _suggestion(kwargs["selector"])

    monkeypatch.setattr(templates, "generate_rule_fix", generate)
    try:
        results = templates.regenerate_scan_remediations(
            conn, scan_id, validate_with_playwright=False
        )
        assert [result["selector"] for result in results] == ["#first", "#second", "#third"]
        assert (
            results[0]["recommendation"]
            == results[2]["recommendation"]
            == "Manual review required."
        )
        assert results[1]["recommendation"] == "Add an accessible name to #second."
        assert results[0]["rubric_factors"] == results[2]["rubric_factors"] == {}
        assert all(
            result["remediation_verification"]["source_applied"] is False for result in results
        )
    finally:
        conn.close()


def test_preview_writes_are_batched_and_one_rejection_is_isolated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed write cannot change later findings or lose the last partial batch."""
    selectors = [f"#btn{index}" for index in range(65)]
    conn, scan_id, finding_ids = _scan_with_findings(tmp_path, selectors, None)
    monkeypatch.setattr(templates, "generate_rule_fix", lambda **kw: _suggestion(kw["selector"]))
    commits: list[str] = []
    try:
        conn.execute(
            """CREATE TRIGGER test_reject BEFORE UPDATE OF recommendation ON findings
               WHEN OLD.selector = '#btn14'
               BEGIN SELECT RAISE(ABORT, 'Controlled rejection'); END"""
        )
        conn.set_trace_callback(lambda sql: commits.append(sql) if sql == "COMMIT" else None)
        results = templates.regenerate_scan_remediations(
            conn, scan_id, validate_with_playwright=False
        )
        assert len(commits) == 3
        assert [result["id"] for result in results] == finding_ids
        assert "IntegrityError" in results[14]["remediation_verification"]["details"]
        with sqlite3.connect(tmp_path / "preview.db") as saved:
            persisted = saved.execute(
                "SELECT recommendation, remediation_verification FROM findings ORDER BY id"
            ).fetchall()
            assert len(persisted) == len(results)
            for idx, (advice, preview) in enumerate(persisted):
                if idx != 14:
                    assert advice == f"Add an accessible name to #btn{idx}."
                assert json.loads(preview) == results[idx]["remediation_verification"]
    finally:
        conn.close()


def test_preview_exception_preserves_advice_and_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An individual validation failure retains that suggestion and permits the next preview."""
    conn, scan_id, _ = _scan_with_findings(
        tmp_path, ["#first", "#second"], '<button id="first"></button><button id="second"></button>'
    )
    original_validate = templates.validate_rule_fix_in_playwright

    def validate(**kwargs: Any) -> dict[str, Any]:
        if kwargs["selector"] == "#first":
            raise RuntimeError("Synthetic preview failure")
        return original_validate(**kwargs)

    monkeypatch.setattr(templates, "generate_rule_fix", lambda **kw: _suggestion(kw["selector"]))
    monkeypatch.setattr(templates, "validate_rule_fix_in_playwright", validate)
    try:
        results = templates.regenerate_scan_remediations(conn, scan_id)
        assert len(results) == 2
        assert results[0]["recommendation"] == "Add an accessible name to #first."
        assert results[0]["remediation_verification"]["status"] == "INCONCLUSIVE"
        assert results[1]["remediation_verification"]["status"] == "PASS"
    finally:
        conn.close()


@pytest.mark.parametrize("selector", ["#missing", ".shared", "[", ""])
def test_missing_or_ambiguous_selector_never_patches_another_control(selector: str) -> None:
    """An invalid, absent, or nonunique target cannot fall back to the first button."""
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(java_script_enabled=False)
            page.set_content('<button class="shared"></button><button class="shared"></button>')
            before = page.content()
            result = templates.validate_rule_fix_in_playwright(
                page,
                "button-name",
                selector,
                '<button class="shared"></button>',
                _suggestion(selector),
            )
            assert result["status"] == "INCONCLUSIVE"
            assert result["applied_patch"] == ""
            assert result["verified_by_rescan"] is False
            assert page.content() == before
        finally:
            browser.close()
