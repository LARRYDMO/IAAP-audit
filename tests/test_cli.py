"""Tests for the Typer CLI."""

import json
import sqlite3
from contextlib import closing

from typer.testing import CliRunner

from a11y_audit.cli import app
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.scan import ScanResult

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
    database = tmp_path / 'profile-audit.db'
    profile = tmp_path / 'profile.yaml'
    profile.write_text(json.dumps({
        'database_path': str(database),
        'allowed_document_hosts': ['cdn.public.example'],
        'ai_enabled_rules': [],
    }), encoding='utf-8')
    received = []

    def scan(urls, config, **kwargs):
        received.append((config, kwargs))
        with closing(init_db(config.database_path)) as conn:
            scan_id = repo.create_scan(conn, urls, config.model_dump(), str(tmp_path))
        return ScanResult(scan_id=scan_id, report_path=None)

    monkeypatch.setattr('a11y_audit.cli.load_authorized_domains', lambda: {'public.example'})
    monkeypatch.setattr('a11y_audit.cli.run_scan', scan)
    result = runner.invoke(app, ['scan', 'https://public.example', '--config', str(profile)])
    assert result.exit_code == 0, result.output
    assert received[0][0].allowed_document_hosts == ['cdn.public.example']
    assert received[0][0].ai_enabled_rules == []
    assert received[0][0].database_path == str(database)
    assert received[0][1]['exclude_test_urls'] is False


def test_priority_summary_reads_legacy_database_without_changing_bytes_or_schema(
    tmp_path, monkeypatch,
):
    """A display-only query must not initialize schema or rewrite stored audit history."""
    database = tmp_path / 'legacy.db'
    with closing(sqlite3.connect(database)) as conn:
        conn.executescript("""
            CREATE TABLE pages (id INTEGER PRIMARY KEY, scan_id INTEGER);
            CREATE TABLE check_results (page_id INTEGER, rule_id TEXT, result TEXT);
            INSERT INTO pages VALUES (1, 11);
            INSERT INTO check_results VALUES (1, 'image-alt', 'FAIL');
            INSERT INTO check_results VALUES (1, 'color-contrast', 'PASS');
        """)
        schema_before = conn.execute(
            "SELECT name,sql FROM sqlite_master ORDER BY name"
        ).fetchall()
    bytes_before = database.read_bytes()
    monkeypatch.setattr('a11y_audit.cli.cfg.load_config',
                        lambda: AppConfig(database_path=str(database)))
    monkeypatch.setattr('a11y_audit.cli.load_authorized_domains', lambda: {'example.test'})
    monkeypatch.setattr('a11y_audit.cli.run_scan', lambda *args, **kwargs: ScanResult(11, None))

    result = runner.invoke(app, ['scan', 'https://example.test', '--no-ai'])

    assert result.exit_code == 0, result.output
    assert 'Rule Priority Rubric Mapping' in result.output
    assert 'image-alt' in result.output
    assert 'color-contrast' not in result.output
    assert database.read_bytes() == bytes_before
    with closing(sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        assert conn.execute('SELECT name,sql FROM sqlite_master ORDER BY name').fetchall() == (
            schema_before
        )


def test_priority_summary_does_not_create_missing_pipeline_database(tmp_path, monkeypatch):
    """Missing persistence is reported as a failure without creating a substitute database."""
    database = tmp_path / 'not-created' / 'audit.db'
    monkeypatch.setattr('a11y_audit.cli.cfg.load_config',
                        lambda: AppConfig(database_path=str(database)))
    monkeypatch.setattr('a11y_audit.cli.load_authorized_domains', lambda: {'example.test'})
    monkeypatch.setattr('a11y_audit.cli.run_scan', lambda *args, **kwargs: ScanResult(1, None))

    result = runner.invoke(app, ['scan', 'https://example.test', '--no-ai'])

    assert result.exit_code == 1
    assert 'Scan failed' in result.output
    assert not database.exists()
    assert not database.parent.exists()
