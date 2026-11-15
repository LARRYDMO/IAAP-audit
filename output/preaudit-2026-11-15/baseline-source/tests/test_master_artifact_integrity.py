"""Evidence bytes must still agree with their recorded observation."""

import base64
import hashlib
import io
from types import SimpleNamespace

import pytest
from PIL import Image

from a11y_audit.ai.advisories import load_advisories, record_advisory
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.evidence.screenshot_ledger import load_capture_accounting, record_capture
from a11y_audit.report.builder import _load_evidence


def png(colour):
    output = io.BytesIO()
    Image.new("RGB", (20, 20), colour).save(output, format="PNG")
    return output.getvalue()


@pytest.fixture
def observation(tmp_path):
    conn = init_db(tmp_path / "evidence.db")
    scan = repo.create_scan(conn, ["https://fixture.test/"], {}, str(tmp_path))
    page = repo.create_page(conn, scan, "https://fixture.test/")
    check = repo.add_check_result(conn, page, "button-name", "FAIL")
    finding = repo.add_finding(conn, "integrity", "Unnamed button", check_result_id=check)
    yield conn, scan, page, finding
    conn.close()


@pytest.mark.parametrize("inline", [False, True])
def test_report_never_embeds_replaced_screenshot_bytes(observation, tmp_path, inline):
    conn, scan, page, finding = observation
    original, replacement = png("red"), png("blue")
    artifact = tmp_path / "target.png"
    artifact.write_bytes(replacement)
    repo.add_evidence(
        conn,
        "element_screenshot",
        finding_id=finding,
        page_id=page,
        file_path=None if inline else str(artifact),
        content="data:image/png;base64," + base64.b64encode(replacement).decode()
        if inline
        else None,
        sha256=hashlib.sha256(original).hexdigest(),
    )
    evidence, count = _load_evidence(conn, finding, scan, str(tmp_path))
    assert count == 1
    assert evidence[0].get("data_uri") is None
    assert evidence[0]["integrity_status"] == "HASH_MISMATCH"
    assert "mismatch" in evidence[0]["content"].lower()


def test_external_artifact_change_invalidates_bound_advice(observation, tmp_path):
    conn, scan, page, finding = observation
    artifact = tmp_path / "target.png"
    artifact.write_bytes(png("red"))
    evidence = repo.add_evidence(
        conn,
        "element_screenshot",
        finding_id=finding,
        page_id=page,
        file_path=str(artifact),
        sha256=hashlib.sha256(artifact.read_bytes()).hexdigest(),
    )
    record_advisory(
        conn, finding, kind="triage", suggestion={"verdict": "review"}, evidence_ids=[evidence]
    )
    assert load_advisories(conn, scan)["state_counts"] == {"PENDING_REVIEW": 1}
    artifact.write_bytes(png("blue"))
    assert load_advisories(conn, scan)["state_counts"] == {"EXPIRED_OR_INVALIDATED": 1}


def test_valid_solid_target_crop_remains_available_in_report(observation):
    conn, scan, page, finding = observation
    data = png("white")
    repo.add_evidence(
        conn,
        "screenshot_crop",
        finding_id=finding,
        page_id=page,
        content="data:image/png;base64," + base64.b64encode(data).decode(),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    evidence, _ = _load_evidence(conn, finding, scan, None)
    assert evidence[0].get("data_uri", "").startswith("data:image/png;base64,")
    assert evidence[0]["integrity_status"] == "VERIFIED"


def test_invalid_legacy_inline_image_is_never_embedded(observation):
    conn, scan, page, finding = observation
    repo.add_evidence(
        conn,
        "screenshot_crop",
        finding_id=finding,
        page_id=page,
        content="data:image/png;base64," + base64.b64encode(b"invalid image").decode(),
    )
    evidence, _ = _load_evidence(conn, finding, scan, None)
    assert evidence[0].get("data_uri") is None
    assert evidence[0]["integrity_status"] == "INVALID_IMAGE"


def test_invalid_image_bytes_are_failed_capture_not_success(observation):
    conn, scan, page, _ = observation
    record_capture(
        conn,
        page,
        page=SimpleNamespace(url="https://fixture.test/"),
        purpose="keyboard_before_tab",
        status="CAPTURED",
        attempted=True,
        data=b"not an image",
    )
    accounting = load_capture_accounting(conn, scan)
    assert accounting["captured"] == 0
    assert accounting["failed_attempts"] == 1
    assert accounting["reconciles"]
    assert "invalid" in accounting["records"][0]["reason"].lower()


def test_capture_after_navigation_is_not_attached_as_original_page_evidence(observation):
    from a11y_audit.crawler.execution import (
        begin_page_execution,
        record_page_execution,
        url_identity,
    )

    conn, scan, page, _ = observation
    execution = begin_page_execution(
        scan, page, "https://fixture.test/", mode="deterministic", required_stages=["checks"]
    )
    execution.update(loaded=True, accepted_final_url_hash=url_identity("https://fixture.test/"))
    record_page_execution(conn, scan, page, execution)
    record_capture(
        conn,
        page,
        page=SimpleNamespace(url="https://fixture.test/elsewhere"),
        purpose="keyboard_after_tab",
        status="CAPTURED",
        attempted=True,
        data=png("red"),
    )
    accounting = load_capture_accounting(conn, scan)
    assert accounting["captured"] == 0 and accounting["failed_attempts"] == 1
    assert "page changed" in accounting["records"][0]["reason"].lower()
    assert (
        conn.execute(
            "SELECT count(*) FROM evidence WHERE evidence_type='screenshot_frame'"
        ).fetchone()[0]
        == 0
    )


def test_same_url_reload_does_not_reuse_the_accepted_document_execution(observation):
    import json
    from unittest.mock import Mock

    conn, scan, page, _ = observation
    repo.add_evidence(
        conn,
        "page_execution",
        page_id=page,
        content=json.dumps(
            {
                "accepted_document_epoch": 1000,
            }
        ),
    )
    reloaded = Mock(url="https://fixture.test/")
    reloaded.evaluate.return_value = 2000
    record_capture(
        conn,
        page,
        page=reloaded,
        purpose="target",
        status="CAPTURED",
        attempted=True,
        data=png("red"),
    )
    accounting = load_capture_accounting(conn, scan)
    assert accounting["captured"] == 0 and accounting["failed_attempts"] == 1
    assert "document changed" in accounting["records"][0]["reason"].lower()
