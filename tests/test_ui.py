"""Tests for UI-independent helpers."""

import queue
from pathlib import Path
from unittest.mock import Mock

import pytest

from a11y_audit.safety import SafetyError, is_domain_authorized
from a11y_audit.ui import AuditWindow, parse_urls


def test_parse_urls_ignores_blank_and_comments() -> None:
    """Pasted URL content is normalized into scan inputs."""
    assert parse_urls("  https://example.com  \n# local note\n\nhttps://example.com/about") == [
        "https://example.com",
        "https://example.com/about",
    ]


def test_desktop_scan_permission_expires_and_leaves_config_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the worker synchronously without a GUI, network calls or a real scan."""
    window = AuditWindow.__new__(AuditWindow)
    window.messages = queue.Queue()
    configured = {"saved.test"}
    run = Mock()
    monkeypatch.setattr("a11y_audit.ui.load_authorized_domains", lambda: configured)
    monkeypatch.setattr("a11y_audit.ui.cfg.load_config", Mock())
    monkeypatch.setattr("a11y_audit.ui.run_scan", run)
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda _: True)
    urls = ["https://new.test/", "https://saved.test/"]
    window._run_worker(urls, tmp_path, tmp_path / "report.pdf", True, authorize_target=True)
    assert window.messages.get_nowait()[0] == "complete"
    assert all(is_domain_authorized(url, run.call_args.kwargs["authorized"]) for url in urls)
    assert configured == {"saved.test"}
    window._run_worker(urls, tmp_path, tmp_path / "report.pdf", True, authorize_target=False)
    kind, error = window.messages.get_nowait()
    assert kind == "error" and isinstance(error, SafetyError)
    run.assert_called_once()


def test_editing_desktop_targets_clears_approval() -> None:
    """Editing or replacing the URL list invalidates a previous confirmation."""
    window = AuditWindow.__new__(AuditWindow)
    window.urls_text = Mock()
    window.authorize_target_var = Mock()
    window.urls_text.edit_modified.return_value = True
    window._urls_changed(None)
    window.authorize_target_var.set.assert_called_once_with(False)
    window.urls_text.edit_modified.assert_called_with(False)
