"""Navigation retries must retain browser evidence without repeating a loaded page."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from a11y_audit.config import AppConfig
from a11y_audit.crawler import browser
from a11y_audit.crawler.execution import execution_coverage
from a11y_audit.safety import SafetyError

URL = "https://public.example/contact"
AUTHORIZED = {"public.example"}
CONFIG = AppConfig(page_timeout_ms=1350, page_delay_seconds=1.25)


@pytest.fixture
def navigation(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """Simulate one fresh Playwright tab with a healthy rendered body."""
    context = Mock()
    page = context.new_page.return_value
    page.url = "about:blank"
    response = SimpleNamespace(status=200, request=None)

    def commit(url: str, *, wait_until: str, timeout: int) -> SimpleNamespace:
        assert wait_until == "commit"
        assert timeout == CONFIG.page_timeout_ms
        page.url = url
        return response

    page.goto.side_effect = commit
    page.evaluate.return_value = "interactive"
    validate = Mock()
    monkeypatch.setattr(browser, "validate_url", validate)
    monkeypatch.setattr(browser, "rendered_snapshot", lambda _: {"body_length": 300})
    timings = SimpleNamespace(operation_durations=[])
    return SimpleNamespace(
        page=page, response=response, validate=validate,
        timings=timings,
        load=lambda: browser.load_page(context, URL, CONFIG, AUTHORIZED, timings=timings),
    )


def test_load_retry_waits_on_the_same_document(navigation: SimpleNamespace) -> None:
    """A slow stylesheet should not cause a second GET or drop the HTTP result."""
    nav = navigation
    nav.page.wait_for_load_state.side_effect = [PlaywrightTimeoutError("load"), None, None]
    page = nav.load()
    assert page.goto.call_count == 1
    waits = page.wait_for_load_state.call_args_list
    assert [wait.args[0] for wait in waits] == ["load", "load", "networkidle"]
    assert all(0 < wait.kwargs["timeout"] <= CONFIG.page_timeout_ms for wait in waits[:2])
    assert page.audit_navigation["page_state"] == "OK"
    assert page.audit_navigation["http_status"] == 200
    assert nav.timings.operation_durations[0]["operation"] == "load_timeout"


@pytest.mark.parametrize(("status", "state"), [(200, "PARTIAL"), (503, "FAILED")])
def test_stalled_load_retains_evidence_without_full_coverage(
    navigation: SimpleNamespace, status: int, state: str
) -> None:
    """A usable DOM cannot erase an outstanding load or a failed HTTP status."""
    nav = navigation
    nav.response.status = status
    nav.page.wait_for_load_state.side_effect = PlaywrightTimeoutError("load")
    page = nav.load()
    assert page.goto.call_count == 1
    assert page.wait_for_load_state.call_count == 2
    assert page.audit_navigation["load_timed_out"]
    assert page.audit_navigation["page_state"] == state
    assert execution_coverage({
        **page.audit_navigation, "loaded": True, "status": "completed",
        "render_quality": "OK", "audit_mode": "deterministic",
        "required_stages": ["checks"], "completed_stages": ["checks"],
    }) == state


def test_unparsed_document_times_out_and_closes(navigation: SimpleNamespace) -> None:
    """Do not audit an unparsed page as a successful load."""
    nav = navigation
    nav.page.wait_for_load_state.side_effect = PlaywrightTimeoutError("load")
    nav.page.evaluate.return_value = "loading"
    with pytest.raises(PlaywrightTimeoutError):
        nav.load()
    assert nav.page.goto.call_count == 1
    nav.page.close.assert_called_once()


def test_uncommitted_timeout_respects_delay_and_rechecks_access(
    navigation: SimpleNamespace,
) -> None:
    """A retry of an unanswered GET still requires fresh DNS and authorization checks."""
    nav = navigation
    nav.page.goto.side_effect = PlaywrightTimeoutError("commit")
    nav.validate.side_effect = [None, SafetyError("no longer permitted")]
    with pytest.raises(SafetyError):
        nav.load()
    nav.page.wait_for_timeout.assert_called_once_with(CONFIG.page_delay_seconds * 1000)
    assert nav.validate.call_count == 2
    assert nav.page.goto.call_count == 1
    nav.page.close.assert_called_once()


def test_uncommitted_timeout_retries_just_once(navigation: SimpleNamespace) -> None:
    """A persistently unreachable destination should not stall the whole queue."""
    nav = navigation
    nav.page.goto.side_effect = PlaywrightTimeoutError("commit")
    with pytest.raises(PlaywrightTimeoutError):
        nav.load()
    nav.page.wait_for_timeout.assert_called_once_with(CONFIG.page_delay_seconds * 1000)
    assert nav.page.goto.call_count == 2
    nav.page.close.assert_called_once()


def test_late_commit_during_delay_does_not_replay(navigation: SimpleNamespace) -> None:
    """A page which arrived after the timeout must not have its scripts run twice."""
    nav = navigation
    nav.page.goto.side_effect = PlaywrightTimeoutError("commit")
    nav.page.wait_for_timeout.side_effect = lambda _: setattr(nav.page, "url", URL)
    with pytest.raises(PlaywrightTimeoutError):
        nav.load()
    assert nav.page.goto.call_count == 1
    nav.page.close.assert_called_once()


def test_non_timeout_errors_do_not_trigger_navigation(navigation: SimpleNamespace) -> None:
    """Other browser failures are not reasons to reissue the request."""
    nav = navigation
    nav.page.goto.side_effect = RuntimeError("TLS failure")
    with pytest.raises(RuntimeError, match="TLS failure"):
        nav.load()
    assert nav.page.goto.call_count == 1
    nav.page.close.assert_called_once()
