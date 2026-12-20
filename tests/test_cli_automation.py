"""Unattended CLI behavior and truthful process exit codes."""

import sys
from contextlib import closing
from pathlib import Path

import pytest
from typer.testing import CliRunner

from a11y_audit.cli import app
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.safety import is_domain_authorized
from a11y_audit.scan import ScanResult
from a11y_audit.url_utils import sanitize_url


@pytest.fixture
def cli_scan(monkeypatch, tmp_path):
    """Isolate CLI scans from browsers, DNS, models, and persistent client data."""
    calls = []

    def load_config():
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        return AppConfig(database_path=str(tmp_path / "audit.db"))

    def run_scan(urls, config, **kwargs):
        calls.append((urls, kwargs))
        with closing(init_db(config.database_path)) as conn:
            scan_id = repo.create_scan(conn, urls, config.model_dump(), str(tmp_path))
        return ScanResult(scan_id, None)

    monkeypatch.setattr("a11y_audit.cli.cfg.load_config", load_config)
    monkeypatch.setattr("a11y_audit.cli.load_authorized_domains", lambda: {"example.test"})
    monkeypatch.setattr("a11y_audit.cli.run_scan", run_scan)
    return CliRunner(), calls


def test_concurrent_page_override_is_bounded_and_applies_only_to_this_run(cli_scan) -> None:
    runner, calls = cli_scan
    args = ["scan", "https://example.test", "--no-ai"]
    for workers in ("0", "11"):
        assert runner.invoke(app, [*args, "--parallel-pages", workers]).exit_code == 2
    assert calls == []
    assert "Pages in parallel: 5" in runner.invoke(app, [*args, "--parallel-pages", "5"]).output
    assert "Pages in parallel: 2" in runner.invoke(app, args).output


def test_scan_defaults_to_unattended_even_with_a_terminal(cli_scan, monkeypatch):
    runner, calls = cli_scan

    def unexpected_confirm(*args, **kwargs):
        pytest.fail("Unattended scan requested input")

    monkeypatch.setattr("a11y_audit.cli.typer.confirm", unexpected_confirm)
    result = runner.invoke(app, ["scan", "https://example.test", "--no-ai"])
    assert result.exit_code == 0, result.output
    assert calls[0][0] == ["https://example.test"]
    assert calls[0][1]["no_ai"] is True
    assert "all eligible pages per site, depth unlimited, all pages per template" in result.output


def test_interactive_mode_can_decline_without_scanning(cli_scan, monkeypatch):
    runner, calls = cli_scan
    monkeypatch.setattr("a11y_audit.cli.typer.confirm", lambda *args, **kwargs: False)
    result = runner.invoke(app, ["scan", "https://example.test", "--interactive"])
    assert result.exit_code == 0
    assert "aborted" in result.output.lower()
    assert calls == []


@pytest.mark.parametrize("flags", [[], ["--no-ai"], ["--report", "report.pdf"]])
def test_unauthorized_scan_fails_before_pipeline(cli_scan, flags):
    runner, calls = cli_scan
    result = runner.invoke(app, ["scan", "https://unauthorized.test", *flags])
    assert result.exit_code == 1
    assert "not authorized" in result.output.lower()
    assert "--authorize-target" in result.output
    assert calls == []


def test_one_off_approval_applies_to_each_supplied_target_only(
    cli_scan: tuple[CliRunner, list], tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit grant covers unlisted hosts in the input file for just one invocation."""
    runner, calls = cli_scan
    configured = {"example.test"}
    monkeypatch.setattr("a11y_audit.cli.load_authorized_domains", lambda: configured)
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda _: True)
    urls = tmp_path / "targets.txt"
    targets = ["https://example.test", "https://first.test/path", "https://second.test"]
    urls.write_text("\n".join(targets), encoding="utf-8")
    result = runner.invoke(app, ["scan", str(urls), "--authorize-target"])
    assert result.exit_code == 0, result.output
    assert calls[0][0] == targets
    allowed = calls[0][1]["authorized"]
    assert all(is_domain_authorized(url, allowed) for url in targets)
    assert not is_domain_authorized("https://other.first.test", allowed)
    assert configured == {"example.test"}
    assert runner.invoke(app, ["scan", str(urls)]).exit_code == 1
    assert len(calls) == 1


def test_one_off_approval_keeps_network_safety_checks(
    cli_scan: tuple[CliRunner, list], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unsafe or unresolvable one-time targets never start the pipeline."""
    runner, calls = cli_scan
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda _: False)
    result = runner.invoke(app, ["scan", "https://restricted.test", "--authorize-target"])
    assert result.exit_code == 1
    assert "blocked" in result.output
    assert calls == []


def test_empty_url_file_fails_and_indented_comments_are_ignored(cli_scan, tmp_path):
    runner, calls = cli_scan
    urls = tmp_path / "urls.txt"
    urls.write_text("\n  # documentation\n", encoding="utf-8")
    result = runner.invoke(app, ["scan", str(urls)])
    assert result.exit_code == 1
    assert "no URLs" in result.output
    assert calls == []
    urls.write_text("  # documentation\nhttps://example.test\n", encoding="utf-8")
    result = runner.invoke(app, ["scan", str(urls)])
    assert result.exit_code == 0, result.output
    assert calls[0][0] == ["https://example.test"]


@pytest.mark.parametrize("command", ["scan", "benchmark"])
def test_removed_page_option_never_starts_an_unlimited_scan(cli_scan, command: str) -> None:
    """Reject old launch commands instead of silently ignoring a requested cap."""
    runner, calls = cli_scan
    args = ["https://example.test"] if command == "scan" else []
    result = runner.invoke(app, [command, *args, "--max-pages", "5"])
    assert result.exit_code == 2
    assert calls == []


def test_report_urls_remove_credentials_and_query_secrets():
    assert sanitize_url("https://alice:password@example.test/a?token=secret#private") == (
        "https://example.test/a"
    )
