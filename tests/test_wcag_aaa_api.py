"""Selected AAA target survives the API queue, worker and history response."""

import json
from types import SimpleNamespace

from api.main import create_app
from fastapi.testclient import TestClient

from a11y_audit.config import AppConfig
from a11y_audit.coverage.matrix import build_matrix
from a11y_audit.db.models import init_db


def test_api_saves_and_runs_requested_aaa_profile(tmp_path, monkeypatch):
    db_path = tmp_path / "audit.db"
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr("api.routes.scans.is_domain_authorized", lambda _u, _a: True)
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _p: {"example.test"})
    monkeypatch.setattr(
        "api.routes.scans.load_config", lambda: AppConfig(output_dir=str(tmp_path / "out")),
    )
    observed = []

    def fake_run_scan(urls, config, **options):
        observed.append((urls, config.wcag_level, options["no_ai"]))
        return SimpleNamespace(runtime_seconds=0.1)

    monkeypatch.setattr("api.routes.scans.run_scan", fake_run_scan)
    client = TestClient(create_app(db_path))
    started = client.post("/api/scans/start", json={
        "target_url": "https://example.test/", "wcag_level": "AAA", "enable_ai": False,
    })
    assert started.status_code == 200
    assert started.json()["wcag_level"] == "AAA"
    scan_id = started.json()["scan_id"]
    with client.stream("GET", f"/api/scans/{scan_id}/stream") as response:
        events = "".join(response.iter_text())
    assert '"status": "completed"' in events
    assert observed == [(["https://example.test/"], "AAA", True)]
    history = client.get("/api/scans").json()["scans"]
    assert history[0]["wcag_level"] == "AAA"
    with init_db(db_path) as conn:
        row = conn.execute("SELECT config_json FROM scans WHERE id=?", (scan_id,)).fetchone()
        assert json.loads(row["config_json"])["wcag_level"] == "AAA"
        assert len(build_matrix(conn, scan_id)) == 86
    rejected = client.post("/api/scans/start", json={
        "target_url": "https://example.test/", "wcag_level": "not-a-level",
    })
    assert rejected.status_code == 422
