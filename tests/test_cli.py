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
