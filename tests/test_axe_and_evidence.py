"""End-to-end deterministic audit and evidence tests."""

import base64
import hashlib
import io
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from a11y_audit.checks.axe_runner import audit_page
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.evidence import capture


@pytest.fixture()
def chromium_page():
    """Provide a Chromium page, skipping when the browser is not installed."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("Playwright is not installed")
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=True)
        except Exception as exc:
            pytest.skip(f"Chromium is not installed: {exc}")
        page = browser.new_page()
        yield page
        browser.close()


def test_bad_fixture_produces_axe_findings_and_hashed_evidence(
    chromium_page,
    tmp_path: Path,
):
    """Known fixture defects produce findings linked to on-disk evidence."""
    conn: sqlite3.Connection = init_db(tmp_path / "audit.db")
    scan_id = create_scan(conn, ["file:///bad_page.html"], {}, str(tmp_path / "output"))
    page_id = create_page(conn, scan_id, "file:///bad_page.html")
    fixture = Path(__file__).parent / "fixtures" / "bad_page.html"
    chromium_page.goto(fixture.as_uri(), wait_until="networkidle")

    findings = audit_page(chromium_page, conn, page_id, tmp_path / "output", scan_id)

    rule_ids = {finding["rule_id"] for finding in findings}
    assert {"image-alt", "label", "color-contrast"} <= rule_ids
    evidence = conn.execute("SELECT * FROM evidence WHERE page_id = ?", (page_id,)).fetchall()
    inline_types = {'capture_attempt', 'element_capture_metadata', 'element_capture_unavailable',
                    'screenshot_frame', 'screenshot_target_metadata'}
    artifacts = [row for row in evidence if row['evidence_type'] not in inline_types]
    capture_metadata = [json.loads(row['content']) for row in evidence
                        if row['evidence_type'] == 'element_capture_metadata']
    attempts = [json.loads(row['content']) for row in evidence
                if row['evidence_type'] == 'capture_attempt']
    assert len(artifacts) >= 3
    assert attempts and all(attempt['page_id'] == page_id for attempt in attempts)
    assert capture_metadata and all('status' in item and 'capture_method' in item
                                    for item in capture_metadata)
    target_metadata = [json.loads(row['content']) for row in evidence
                       if row['evidence_type'] == 'screenshot_target_metadata']
    assert target_metadata
    by_id = {row['id']: row for row in evidence}
    for item in target_metadata:
        assert item['selector'] and item['coordinate_space'] == 'viewport CSS pixels'
        assert item['viewport']['width'] > 0 and item['viewport']['height'] > 0
        for image in item['images']:
            assert by_id[image['evidence_id']]['evidence_type'] == image['kind']
            assert by_id[image['evidence_id']]['page_id'] == page_id
    unavailable = [json.loads(row['content']) for row in evidence
                   if row['evidence_type'] == 'element_capture_unavailable']
    assert unavailable and all(item['status'] == 'unavailable' and not item['usable']
                               and item['reason'] for item in unavailable)
    frames = {row['id']: row for row in evidence if row['evidence_type'] == 'screenshot_frame'}
    for row in frames.values():
        prefix, encoded = row['content'].split(',', 1)
        assert prefix == 'data:image/png;base64'
        pixels = base64.b64decode(encoded, validate=True)
        assert hashlib.sha256(pixels).hexdigest() == row['sha256']
        with Image.open(io.BytesIO(pixels)) as screenshot:
            assert screenshot.format == 'PNG'
            screenshot.verify()
    for attempt in attempts:
        if attempt.get('inline_evidence_id') is not None:
            assert frames[attempt['inline_evidence_id']]['sha256'] == attempt['sha256']
    for row in artifacts:
        assert Path(row["file_path"]).is_file()
        assert hashlib.sha256(Path(row['file_path']).read_bytes()).hexdigest() == row['sha256']
    conn.close()


def test_long_directory_preserves_capture_attempts_and_failed_retry_bytes(
    chromium_page: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Simulate a long Windows parent on all platforms, including a failed first highlight."""
    page = chromium_page
    page.set_content('<button id="target">Continue</button>')
    write = capture._write_artifact
    screenshot = page.screenshot
    failed = b"invalid first highlight"
    interrupted = False

    def bounded_write(path: Path, data: bytes) -> str:
        # A 203-character parent leaves 55 characters plus a separator before MAX_PATH.
        if len(path.name) > 55:
            raise FileNotFoundError("simulated Windows path limit")
        return write(path, data)

    def fail_first_highlight(**kwargs: Any) -> bytes:
        nonlocal interrupted
        if not interrupted and page.locator("#__a11y_highlight__").count():
            interrupted = True
            return failed
        return screenshot(**kwargs)

    monkeypatch.setattr(capture, "_write_artifact", bounded_write)
    monkeypatch.setattr(page, "screenshot", fail_first_highlight)
    with init_db(tmp_path / "audit.db") as conn:
        scan = create_scan(conn, [page.url], {}, str(tmp_path))
        page_id = create_page(conn, scan, page.url)
        capture.capture_page(
            page, tmp_path, scan, page_id, conn,
            flagged_elements=[{"selector": "#target"}], include_page_artifacts=False,
        )
        attempts = [
            json.loads(row[0]) for row in conn.execute(
                "SELECT content FROM evidence WHERE evidence_type='capture_attempt' ORDER BY id"
            )
        ]
        assert any(a["purpose"].startswith("element:") and a["status"] == "CAPTURED"
                   for a in attempts)
        assert [(a["purpose"], a["status"]) for a in attempts[-3:]] == [
            ("viewport_context", "CAPTURED"),
            ("viewport_highlight", "FAILED"),
            ("viewport_highlight_retry", "CAPTURED"),
        ]
        paths = [Path(a["artifact_path"]) for a in attempts]
        assert len(set(paths)) == len(attempts)
        assert paths[-2].read_bytes() == failed
        for path, attempt in zip(paths, attempts, strict=True):
            assert path.parent == tmp_path / str(scan)
            assert attempt["selector"] == "#target" and attempt["page_id"] == page_id
            assert hashlib.sha256(path.read_bytes()).hexdigest() == attempt["sha256"]
        published = {
            Path(row[0]) for row in conn.execute(
                "SELECT file_path FROM evidence WHERE evidence_type IN "
                "('element_screenshot', 'viewport_screenshot', 'viewport_highlight_screenshot')"
            )
        }
        assert len(published) == 3 and published.isdisjoint(paths)
