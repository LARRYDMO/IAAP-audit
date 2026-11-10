"""Offline browser-to-export checks for unattended audit pipelines."""

import json
from pathlib import Path

import pytest

from a11y_audit.config import AppConfig
from a11y_audit.scan import run_scan


@pytest.mark.parametrize("with_report", [False, True])
def test_offline_scan_exports_issue_logs_and_survives_cleanup(
    tmp_path: Path, monkeypatch, with_report: bool,
) -> None:
    """Real Chromium checks/evidence flow through reports without contacting a website."""
    url = "https://audit-fixture.example/home"
    markup = (
        "<!doctype html><html lang='en'><head><title>Offline audit</title></head>"
        "<body><main><h1>Offline audit</h1><button id='unnamed'></button></main></body></html>"
    )

    def load_fixture(context, url, config, authorized, **kwargs):
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        page.set_content(markup)
        return page

    monkeypatch.setattr("a11y_audit.scan.discover", lambda *args, **kwargs: [url])
    monkeypatch.setattr("a11y_audit.scan.load_page", load_fixture)
    config = AppConfig(
        database_path=str(tmp_path / "audit.db"),
        max_pages_per_site=1,
        page_delay_seconds=0,
    )
    output = tmp_path / "output"
    report = output / "report.pdf" if with_report else None
    result = run_scan(
        [url], config, authorized={"audit-fixture.example"}, output_dir=output,
        report_path=report, no_ai=True, clean=True,
        mode="deterministic" if with_report else "axe-only",
    )
    json_log, csv_log = result.issue_log_paths
    assert json_log.is_file() and csv_log.is_file()
    payload = json.loads(json_log.read_text(encoding="utf-8"))
    assert payload["scan_id"] == result.scan_id
    assert any(item["rule_id"] == "button-name" for item in payload["findings"])
    # A report-free run keeps its small performance profile after raw cleanup.
    remaining = (output / str(result.scan_id)).rglob("*")
    assert all(path.name == "performance_profile.json" for path in remaining)
    assert json_log.parent == output / "logs" / f"scan_{result.scan_id}"
    assert result.timings["ai_call_count"] == 0
    if report:
        assert report.read_bytes().startswith(b"%PDF")
        assert report.with_suffix(".html").is_file()
        assert report.with_suffix(".json").is_file()
