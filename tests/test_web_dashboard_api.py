"""Integration tests for the FastAPI Web Dashboard API and compiled SPA."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from api.main import create_app
from api.routes.scans import _extract_model_used
from fastapi.testclient import TestClient
from PIL import Image

from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.occurrences import attach_occurrence_evidence
from a11y_audit.safety import is_domain_authorized


def test_missing_recorded_model_is_unknown(tmp_path: Path) -> None:
    """A dashboard must never invent a model name for a historical scan."""
    with init_db(tmp_path / "audit.db") as conn:
        assert _extract_model_used('{"ai_analysis_enabled":true}', conn, 1) == "unknown"
        assert _extract_model_used("[]", conn, 1) == "unknown"


@pytest.mark.parametrize("configured", [None, 65])
def test_launcher_preserves_configured_site_scope(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    configured: int | None,
) -> None:
    """Use the same effective limit for the worker and its stored configuration."""
    db_path = tmp_path / "audit.db"
    cfg = AppConfig(max_pages_per_site=configured, output_dir=str(tmp_path / "reports"))
    monkeypatch.setattr("api.routes.scans.load_config", lambda: cfg)
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: {"public.example"})
    seen_limits: list[int | None] = []

    def record_limit(_urls: list[str], settings: AppConfig, **_kwargs: object) -> None:
        seen_limits.append(settings.max_pages_per_site)

    monkeypatch.setattr("api.routes.scans.run_scan", record_limit)
    with TestClient(create_app(db_path)) as client:
        response = client.post("/api/scans/start", json={"target_url": "https://public.example/"})
        assert response.status_code == 200
        scan_id = response.json()["scan_id"]
        assert '"completed"' in client.get(f"/api/scans/{scan_id}/stream").text
    assert seen_limits == [configured]
    with init_db(db_path) as conn:
        row = conn.execute("SELECT config_json FROM scans WHERE id=?", (scan_id,)).fetchone()
        assert json.loads(row["config_json"])["max_pages_per_site"] == configured


def test_launcher_rejects_removed_page_option(tmp_path: Path) -> None:
    """A legacy caller requesting a cap must not accidentally start a full crawl."""
    with TestClient(create_app(tmp_path / "audit.db")) as client:
        response = client.post(
            "/api/scans/start",
            json={"target_url": "https://public.example/", "max_pages": 5},
        )
        assert response.status_code == 422
        assert response.json()["detail"][0]["loc"] == ["body", "max_pages"]
        assert client.get("/api/scans").json()["scans"] == []


@pytest.mark.parametrize("requested", [None, 1, 5, 10])
def test_parallel_page_setting_reaches_worker_and_live_scan_summary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: int | None,
) -> None:
    """Concurrency controls only parallelism and must survive reconnecting to a live scan."""
    cfg = AppConfig(
        output_dir=str(tmp_path / "reports"), max_concurrent_pages=3, page_delay_seconds=1.25,
    )
    monkeypatch.setattr("api.routes.scans.load_config", lambda: cfg)
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: {"public.example"})
    finish = threading.Event()
    observed: list[AppConfig] = []

    def worker(_urls: list[str], settings: AppConfig, **_kwargs: object) -> None:
        observed.append(settings)
        assert finish.wait(15)

    monkeypatch.setattr("api.routes.scans.run_scan", worker)
    payload: dict[str, object] = {"target_url": "https://public.example/"}
    if requested is not None:
        payload["max_concurrent_pages"] = requested
    expected = cfg.max_concurrent_pages if requested is None else requested
    with TestClient(create_app(tmp_path / "audit.db")) as client:
        try:
            result = client.post("/api/scans/start", json=payload)
            assert result.status_code == 200
            scan_id = result.json()["scan_id"]
            (summary,) = client.get("/api/scans").json()["scans"]
            assert summary["status"] == "running"
            assert summary["max_concurrent_pages"] == expected
        finally:
            finish.set()
        assert '"completed"' in client.get(f"/api/scans/{scan_id}/stream").text
    (used,) = observed
    assert used.max_concurrent_pages == expected
    assert cfg.max_concurrent_pages == 3
    assert used.page_delay_seconds == 1.25
    assert used.max_pages_per_site is None


def test_invalid_parallel_page_counts_never_start_a_scan(tmp_path: Path) -> None:
    """The API rejects out-of-range counts and coercions from strings, floats or booleans."""
    with TestClient(create_app(tmp_path / "audit.db")) as client:
        for count in (0, 11, -1, 5.0, 2.5, "5", True):
            result = client.post("/api/scans/start", json={
                "target_url": "https://public.example/", "max_concurrent_pages": count,
            })
            assert result.status_code == 422
            assert result.json()["detail"][0]["loc"] == ["body", "max_concurrent_pages"]
        assert client.get("/api/scans").json()["scans"] == []


def test_confirmation_applies_to_one_start_and_never_changes_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allow one new public website, without giving later launches the same permission."""
    configured = {"other.example"}
    permissions: list[set[str]] = []
    reports = tmp_path / "reports"
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: configured)
    monkeypatch.setattr("api.routes.scans.load_config", lambda: AppConfig(output_dir=str(reports)))
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda h: h == "con.example")

    def capture(
        _urls: list[str], _cfg: AppConfig, *, authorized: set[str], **_kwargs: object,
    ) -> None:
        permissions.append(authorized)

    monkeypatch.setattr("api.routes.scans.run_scan", capture)
    target = {"target_url": "https://CON.example/contact"}
    with TestClient(create_app(tmp_path / "audit.db")) as client:
        started = client.post("/api/scans/start", json={**target, "authorize_target": True})
        assert started.status_code == 200
        scan = started.json()["scan_id"]
        assert '"completed"' in client.get(f"/api/scans/{scan}/stream").text
        assert client.post("/api/scans/start", json=target).status_code == 400
        assert len(client.get("/api/scans").json()["scans"]) == 1
    assert configured == {"other.example"}
    assert (reports / "_con.example").is_dir()
    assert len(permissions) == 1
    assert is_domain_authorized(target["target_url"], permissions[0])
    assert not is_domain_authorized("https://other.example/", permissions[0])
    assert not is_domain_authorized("https://internal.con.example/", permissions[0])


def test_rejected_confirmations_do_not_queue_or_create_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject ambiguous approval, credentials, nonpublic and malformed hosts before queueing."""
    reports = tmp_path / "reports"
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: set())
    monkeypatch.setattr("api.routes.scans.load_config", lambda: AppConfig(output_dir=str(reports)))
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda _: False)
    with TestClient(create_app(tmp_path / "audit.db")) as client:
        for url, approved, expected in (
            ("https://site.example/", "true", 422),
            ("https://site.example/", 1, 422),
            ("https://site.example/", False, 400),
            ("https://site.example/", True, 400),
            ("http://127.0.0.1/", True, 400),
            ("http://user:secret@site.example/", True, 400),
            ("https://[bad", True, 400),
            ("https://../", True, 400),
        ):
            response = client.post(
                "/api/scans/start", json={"target_url": url, "authorize_target": approved},
            )
            assert response.status_code == expected
            assert "secret" not in response.text
        assert client.get("/api/scans").json()["scans"] == []
    assert not reports.exists()


def _seed_two_scans(db_path: Path, artifacts_dir: Path) -> tuple[int, int]:
    """Create two completed scans with findings, review task, PDF audit, and screenshot crop."""
    shot_dir = artifacts_dir / "1"
    shot_dir.mkdir(parents=True, exist_ok=True)
    shot_path = shot_dir / "crop-btn-1.png"
    Image.new("RGB", (24, 24), (200, 40, 40)).save(shot_path)

    with init_db(db_path) as conn:
        # Scan 1 (baseline)
        s1 = repo.create_scan(
            conn,
            ["https://public.example/"],
            {"ai_analysis_enabled": True, "vision_model": "qwen3-vl:8b-instruct"},
            str(artifacts_dir),
        )
        p1 = repo.create_page(conn, s1, "https://public.example/")
        conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (p1,))
        cr1 = repo.add_check_result(
            conn,
            page_id=p1,
            rule_id="color-contrast",
            criterion="1.4.3",
            result="FAIL",
            detail=json.dumps({"selector": "button.cta", "title": "Low contrast button"}),
        )
        f1 = repo.add_finding(
            conn,
            check_result_id=cr1,
            fingerprint="fp-contrast-1",
            wcag_criterion="1.4.3",
            severity="HIGH",
            title="Insufficient color contrast on CTA button",
            selector="button.cta",
            dom_snippet="<button class='cta'>Buy</button>",
        )
        screenshot_id = repo.add_evidence(
            conn,
            finding_id=f1,
            page_id=p1,
            evidence_type="element_screenshot",
            file_path=str(shot_path),
            content="<button class='cta'>Buy</button>",
        )
        attach_occurrence_evidence(conn, f1, [screenshot_id], check_result_id=cr1)
        repo.add_check_result(
            conn,
            page_id=p1,
            rule_id="decorative-image-check",
            criterion="1.1.1",
            result="NEEDS_REVIEW",
            detail=json.dumps(
                {
                    "selector": "img.hero",
                    "title": "Verify hero alt text",
                    "model_name": "qwen3-vl:8b-instruct",
                }
            ),
        )
        conn.execute(
            "INSERT INTO document_audits (scan_id, page_id, url, raw_details) VALUES (?, ?, ?, ?)",
            (
                s1,
                p1,
                "https://docsend.com/view/abc",
                json.dumps(
                    {
                        "summary": {
                            "url": "https://docsend.com/view/abc",
                            "retrieval_status": "NOT_RETRIEVABLE",
                            "error": "Skipped third-party viewer link.",
                        }
                    }
                ),
            ),
        )
        conn.execute("UPDATE scans SET status='completed' WHERE id=?", (s1,))

        # Scan 2 (improved: contrast fixed, new link-name issue)
        s2 = repo.create_scan(
            conn,
            ["https://public.example/"],
            {"ai_analysis_enabled": True, "vision_model": "qwen3-vl:8b-instruct"},
            str(artifacts_dir),
        )
        p2 = repo.create_page(conn, s2, "https://public.example/")
        conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (p2,))
        cr2 = repo.add_check_result(
            conn,
            page_id=p2,
            rule_id="link-name",
            criterion="2.4.4",
            result="FAIL",
            detail=json.dumps({"selector": "a.icon-only", "title": "Link has no accessible name"}),
        )
        repo.add_finding(
            conn,
            check_result_id=cr2,
            fingerprint="fp-link-2",
            wcag_criterion="2.4.4",
            severity="MEDIUM",
            title="Icon link lacks accessible name",
        )
        conn.execute("UPDATE scans SET status='completed' WHERE id=?", (s2,))
        conn.commit()
    return s1, s2


def test_dashboard_overview_findings_documents_and_screenshots(tmp_path: Path) -> None:
    db_path = tmp_path / "audit.db"
    s1, s2 = _seed_two_scans(db_path, tmp_path / "out")
    client = TestClient(create_app(db_path))

    # Scans list
    scans_resp = client.get("/api/scans")
    assert scans_resp.status_code == 200
    scan_ids = [s["scan_id"] for s in scans_resp.json()["scans"]]
    assert s1 in scan_ids and s2 in scan_ids

    # Overview has all 55 criteria & KPIs
    ov = client.get(f"/api/scans/{s1}/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert len(ov_data["criteria"]) == 55
    assert ov_data["scan"]["model_used"] == "qwen3-vl:8b-instruct"
    assert ov_data["kpis"]["open_fail_root_causes"] >= 1

    # Findings + filtering + screenshot URL resolution
    fl = client.get(f"/api/scans/{s1}/findings", params={"criterion": "1.4.3"})
    assert fl.status_code == 200
    findings = fl.json()["findings"]
    assert len(findings) == 1
    assert findings[0]["wcag_title"] == "Contrast (Minimum)"
    assert findings[0]["wcag_level"] == "AA"
    assert findings[0]["wcag_requirement"]
    assert findings[0]["wcag_understanding_url"].startswith("https://www.w3.org/")
    shot_url = findings[0]["screenshot_url"]
    assert shot_url.endswith("/crop-btn-1.png")
    location = findings[0]["action_guide"]["locations"][0]
    assert location["selector"] == "button.cta"
    assert location["screenshot_url"] == shot_url

    img_resp = client.get(shot_url)
    assert img_resp.status_code == 200
    assert img_resp.headers["content-type"].startswith("image/png")

    # Path traversal blocked cleanly
    trav = client.get(f"/api/scans/{s1}/screenshots/..%2F..%2Fsecret.txt")
    assert trav.status_code in {400, 404}

    # Documents + domain-grouped viewer skips
    docs = client.get(f"/api/scans/{s1}/documents")
    assert docs.status_code == 200
    assert docs.json()["viewer_skips"][0]["domain"] == "docsend.com"

    # Scan Diff
    diff = client.get(f"/api/scans/{s1}/diff/{s2}")
    assert diff.status_code == 200
    d_json = diff.json()
    assert d_json["summary"]["fixed"] == 1
    assert d_json["summary"]["new"] == 1


def test_hitl_decision_persists_and_exports_work(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "audit.db"
    s1, _ = _seed_two_scans(db_path, tmp_path / "out")
    client = TestClient(create_app(db_path))

    queue = client.get(f"/api/scans/{s1}/review-queue").json()
    rc_id = next(it["target_id"] for it in queue["items"] if it["target_type"] == "finding")

    res = client.post(
        f"/api/scans/{s1}/review-decisions",
        json={
            "target_type": "finding",
            "target_id": rc_id,
            "decision": "FALSE_POSITIVE",
            "auditor_name": "Auditor Test",
            "iaap_id": "CPACC-999",
            "notes": "Verified manual contrast pass.",
        },
    )
    assert res.status_code == 200
    assert res.json()["open_fail_root_causes"] == 0

    # Persists on reload of overview & review-queue
    ov_after = client.get(f"/api/scans/{s1}/overview").json()
    assert ov_after["kpis"]["open_fail_root_causes"] == 0

    # JSON & CSV exports
    j_exp = client.get(f"/api/scans/{s1}/export/json")
    assert j_exp.status_code == 200
    assert "scan" in j_exp.json()

    c_exp = client.get(f"/api/scans/{s1}/export/csv")
    assert c_exp.status_code == 200
    assert "text/csv" in c_exp.headers["content-type"]

    # Exec-summary & Full PDF exports (stub Playwright PDF renderer for fast unit test)
    monkeypatch.setattr("api.routes.exports._render_pdf_bytes", lambda _html: b"%PDF-1.4\n%mock")
    epdf = client.get(f"/api/scans/{s1}/export/exec-summary-pdf")
    assert epdf.status_code == 200
    assert epdf.content.startswith(b"%PDF")

    fpdf = client.get(f"/api/scans/{s1}/export/full-pdf")
    assert fpdf.status_code == 200
    assert fpdf.content.startswith(b"%PDF")


def test_spa_root_and_scan_start_sse_auth_guard(tmp_path: Path, monkeypatch) -> None:
    db_path = tmp_path / "audit.db"
    _seed_two_scans(db_path, tmp_path / "out")
    client = TestClient(create_app(db_path))

    # Compiled frontend served at / if dist exists
    root = client.get("/")
    assert root.status_code == 200
    if Path("frontend/dist/index.html").exists():
        assert 'id="root"' in root.text

    # Rejects unauthorized target domains cleanly
    bad = client.post(
        "/api/scans/start",
        json={"target_url": "https://not-authorized-example.invalid/"},
    )
    assert bad.status_code == 400

    # Launches authorized domain with progress SSE stream
    monkeypatch.setattr("api.routes.scans.is_domain_authorized", lambda _u, _a: True)

    class _FakeRes:
        runtime_seconds = 1.25

    def _fake_run_scan(_urls, _cfg, **kwargs):
        prog = kwargs.get("progress")
        if prog:
            prog("crawl: discovering authorized same-domain pages")
            prog("page 1/1: evidence and checks")
        return _FakeRes()

    monkeypatch.setattr("api.routes.scans.run_scan", _fake_run_scan)
    started = client.post(
        "/api/scans/start",
        json={
            "target_url": "https://public.example/",
            "compliance_profile": "global_full",
            "enable_ai": False,
        },
    )
    assert started.status_code == 200
    job_id = started.json()["scan_id"]

    with client.stream("GET", f"/api/scans/{job_id}/stream") as stream:
        body = "".join(chunk for chunk in stream.iter_text())
    assert '"completed"' in body
