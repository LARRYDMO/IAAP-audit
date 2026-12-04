"""Tests for Phases 1-4: HITL Workbench, SEBI/IS 17802 mapping, Docker/Health, Branding & VPAT."""

from __future__ import annotations

import io
import json
from pathlib import Path

from docx import Document
from fastapi.testclient import TestClient

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.builder import _render_report_context
from a11y_audit.report.catalogue import load_criteria_catalogue
from a11y_audit.report.standards import load_standards_mapping
from a11y_audit.server.app import create_app
from a11y_audit.server.review_repo import recalculate_scan_outcomes


def _seed_scan(db_path: Path) -> int:
    with init_db(db_path) as conn:
        scan_id = repo.create_scan(conn, ["https://public.example/"], {}, str(db_path.parent))
        pid = repo.create_page(conn, scan_id, "https://public.example/")
        conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (pid,))
        cr_fail = repo.add_check_result(
            conn,
            page_id=pid,
            rule_id="pause-stop-hide",
            criterion="2.2.2",
            result="FAIL",
            detail=json.dumps({"selector": "video.hero", "title": "Autoplay video"}),
        )
        repo.add_finding(
            conn,
            check_result_id=cr_fail,
            fingerprint="fp-222",
            wcag_criterion="2.2.2",
            severity="MEDIUM",
            title="Hero video autoplays without pause control",
        )
        repo.add_check_result(
            conn,
            page_id=pid,
            rule_id="likely-missing-list",
            criterion="1.3.1",
            result="NEEDS_REVIEW",
            detail=json.dumps({"selector": "footer > div.links", "title": "Sibling links"}),
        )
        conn.commit()
    return scan_id


def test_phase1_hitl_review_queue_decisions_and_recalculate(tmp_path: Path):
    db_path = tmp_path / "audit.db"
    scan_id = _seed_scan(db_path)
    client = TestClient(create_app(db_path))

    # 1. Workbench HTML loads
    wb = client.get("/workbench")
    assert wb.status_code == 200
    assert "Re-Export Final Report" in wb.text

    # 2. Fetch review queue
    q = client.get(f"/api/scans/{scan_id}/review-queue").json()
    assert q["progress"]["total"] >= 2
    rc_id = next(it["target_id"] for it in q["items"] if it["target_type"] == "finding")

    # 3. Mark finding FALSE_POSITIVE and review_task PASS
    r1 = client.post(
        f"/api/scans/{scan_id}/review-decisions",
        json={
            "target_type": "finding",
            "target_id": rc_id,
            "decision": "FALSE_POSITIVE",
            "auditor_name": "Jane Doe",
            "auditor_certification_id": "IAAP-WAS-1234",
            "auditor_notes": "Global pause button verified manually.",
        },
    )
    assert r1.status_code == 200

    # 4. Bulk update review_task
    rt_id = next(it["target_id"] for it in q["items"] if it["target_type"] == "review_task")
    r2 = client.post(
        f"/api/scans/{scan_id}/review-decisions/bulk",
        json={
            "items": [
                {
                    "target_type": "review_task",
                    "target_id": rt_id,
                    "decision": "PASS",
                    "auditor_name": "Jane Doe",
                    "auditor_certification_id": "IAAP-WAS-1234",
                }
            ]
        },
    )
    assert r2.status_code == 200 and r2.json()["updated"] == 1

    # 5. Recalculate: FALSE_POSITIVE removed from Fix Plan, auditor_verified stamped
    recalc = client.post(f"/api/scans/{scan_id}/recalculate", json={}).json()
    assert recalc["fix_plan_count"] == 0
    assert recalc["auditor_false_positives_count"] == 1
    assert recalc["auditor_verification"]["status"] == "AUDITOR_VERIFIED"
    assert recalc["auditor_verification"]["auditor_name"] == "Jane Doe"


def test_phase2_standards_mapping_all_55_and_sebi_report(tmp_path: Path):
    criteria = load_criteria_catalogue()
    mapping = load_standards_mapping()
    assert len(criteria) == 55
    for c in criteria:
        entry = mapping[str(c["id"])]
        assert entry["is_17802_clause"]
        assert entry["gigw_3_0_guideline"]
        assert entry["sebi_circular_relevance"] in {
            "MANDATORY",
            "RECOMMENDED",
            "APPLICABLE_IF_PRESENT",
        }
        assert entry["en_301_549_clause"]

    db_path = tmp_path / "audit.db"
    scan_id = _seed_scan(db_path)
    with init_db(db_path) as conn:
        ctx = recalculate_scan_outcomes(conn, scan_id, compliance_profile="india_sebi")
    html = _render_report_context(ctx)
    assert "SEBI Compliance Readiness Summary" in html
    assert "IS 17802" in html
    assert "GIGW 3.0" in html


def test_phase3_health_api_key_and_docker_artifacts(tmp_path: Path, monkeypatch):
    db_path = tmp_path / "audit.db"
    _seed_scan(db_path)
    monkeypatch.setenv("API_KEY", "secret-123")
    monkeypatch.setenv("AIRGAPPED_MODE", "true")
    client = TestClient(create_app(db_path))

    # /health is open and reports airgapped_mode & db
    h = client.get("/health")
    assert h.status_code == 200
    assert h.json()["db"] is True
    assert h.json()["airgapped_mode"] is True

    # /api/* enforces API_KEY
    assert client.get("/api/scans").status_code == 401
    assert client.get("/api/scans", headers={"X-API-Key": "secret-123"}).status_code == 200

    root = Path(__file__).resolve().parents[1]
    assert (root / "Dockerfile").is_file()
    assert (root / "docker-compose.yml").is_file()
    assert (root / ".env.example").is_file()
    assert (root / "scripts" / "init-models.sh").is_file()


def test_phase4_branding_and_vpat_25_docx_export(tmp_path: Path):
    db_path = tmp_path / "audit.db"
    scan_id = _seed_scan(db_path)
    client = TestClient(create_app(db_path))

    brand_res = client.post(
        "/api/branding-profiles",
        json={
            "id": "acme-a11y",
            "organization_name": "Acme Accessibility Partners",
            "primary_hex_color": "#7c3aed",
            "secondary_hex_color": "#1e1b4b",
            "contact_email": "audit@acme.example",
        },
    )
    assert brand_res.status_code == 200

    vpat_res = client.get(
        f"/api/scans/{scan_id}/export/vpat?edition=INT&format=docx&branding_profile_id=acme-a11y"
    )
    assert vpat_res.status_code == 200
    doc = Document(io.BytesIO(vpat_res.content))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Acme Accessibility Partners" in full_text
    assert "VPAT 2.5 INT" in full_text
    assert len(doc.tables) == 2
    assert any("2.2.2 Pause, Stop, Hide" in row.cells[0].text for row in doc.tables[0].rows)
