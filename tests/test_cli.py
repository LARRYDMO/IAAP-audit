"""Tests for the Typer CLI."""

from typer.testing import CliRunner

from a11y_audit.cli import app

runner = CliRunner()


def test_help():
    """--help exits with code 0 and shows usage."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "scan" in result.output


def test_scan_missing_file():
    """scan with a non-existent file exits with code 1."""
    result = runner.invoke(app, ["scan", "nonexistent_urls.txt"])
    assert result.exit_code == 1


def test_scan_with_file(tmp_path, monkeypatch):
    """A valid input file still requires authorized target domains."""
    monkeypatch.setattr("a11y_audit.cli.load_authorized_domains", lambda: set())
    urls_file = tmp_path / "urls.txt"
    urls_file.write_text("https://example.com\n", encoding="utf-8")
    result = runner.invoke(app, ["scan", str(urls_file)])
    assert result.exit_code == 1
    assert "config" in result.output.lower()
    assert "not authorized" in result.output.lower()


def test_scan_loads_explicit_document_and_ai_profile(tmp_path, monkeypatch):
    """An explicit profile is usable without replacing the user's default configuration."""
    from a11y_audit.scan import ScanResult

    profile = tmp_path / 'profile.yaml'
    profile.write_text('allowed_document_hosts: [cdn.public.example]\nai_enabled_rules: []\n',
                       encoding='utf-8')
    received = []

    def scan(urls, config, **kwargs):
        received.append((config, kwargs))
        return ScanResult(scan_id=1, report_path=None)

    monkeypatch.setattr('a11y_audit.cli.load_authorized_domains', lambda: {'public.example'})
    monkeypatch.setattr('a11y_audit.cli.run_scan', scan)
    result = runner.invoke(app, ['scan', 'https://public.example', '--config', str(profile)])
    assert result.exit_code == 0, result.output
    assert received[0][0].allowed_document_hosts == ['cdn.public.example']
    assert received[0][0].ai_enabled_rules == []
    assert received[0][1]['exclude_test_urls'] is False
