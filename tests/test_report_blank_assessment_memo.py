"""Repeated evidence shares only blank analysis; own bytes and identity stay checked."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import sqlite3

import pytest
from PIL import Image

from a11y_audit.crawler import render_quality
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report import builder


def _png(shift=0):
    image = Image.new("RGB", (16, 12))
    image.putdata(
        [((x * 13 + shift) % 256, y * 17, (x + y) * 7) for y in range(12) for x in range(16)]
    )
    stream = io.BytesIO()
    image.save(stream, format="PNG")
    return stream.getvalue()


def _evidence_db():
    connection = sqlite3.connect(":memory:")
    connection.row_factory = sqlite3.Row
    connection.execute(
        "CREATE TABLE evidence(id INTEGER, finding_id INTEGER, page_id INTEGER, "
        "evidence_type TEXT,content TEXT,file_path TEXT,sha256 TEXT)"
    )
    return connection


def _insert(connection, identity, raw, *, expected=None, file_path=None):
    uri = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
    connection.execute(
        "INSERT INTO evidence VALUES(?,?,?,?,?,?,?)",
        (
            identity,
            identity,
            identity,
            "viewport_screenshot",
            "" if file_path else uri,
            str(file_path) if file_path else None,
            expected or hashlib.sha256(raw).hexdigest(),
        ),
    )


def _count_analysis(monkeypatch):
    calls = []
    original = render_quality.is_blank_screenshot_bytes

    def tracked(raw):
        calls.append(hashlib.sha256(raw).hexdigest())
        return original(raw)

    monkeypatch.setattr(render_quality, "is_blank_screenshot_bytes", tracked)
    return calls


def test_shared_blank_assessment_preserves_every_rows_own_identity(monkeypatch):
    calls, raw = _count_analysis(monkeypatch), _png()
    with _evidence_db() as connection:
        _insert(connection, 1, raw)
        _insert(connection, 2, raw)
        uncached = [builder._load_evidence(connection, identity, 1, None)[0] for identity in (1, 2)]
        assert len(calls) == 2
        calls.clear()
        memo = {}
        shared = [
            builder._load_evidence(connection, identity, 1, None, blank_assessments=memo)[0]
            for identity in (1, 2)
        ]
    assert shared == uncached
    assert [items[0]["id"] for items in shared] == ["1", "2"]
    assert [items[0]["page_id"] for items in shared] == ["1", "2"]
    assert len(calls) == len(memo) == 1


@pytest.mark.parametrize("storage", ("embedded", "file"))
def test_cached_blank_result_never_bypasses_new_rows_hash_check(monkeypatch, tmp_path, storage):
    calls, original, changed = _count_analysis(monkeypatch), _png(), _png(20)
    path = tmp_path / "target.png" if storage == "file" else None
    with _evidence_db() as connection:
        if path:
            path.write_bytes(original)
        _insert(connection, 1, original, file_path=path)
        memo = {}
        first = builder._load_evidence(connection, 1, 1, None, blank_assessments=memo)[0][0]
        assert first["integrity_status"] == "VERIFIED"
        if path:
            path.write_bytes(changed)
        _insert(
            connection, 2, changed, expected=hashlib.sha256(original).hexdigest(), file_path=path
        )
        second = builder._load_evidence(connection, 2, 1, None, blank_assessments=memo)[0][0]
    assert second["id"] == "2" and second["page_id"] == "2"
    assert second["integrity_status"] == "HASH_MISMATCH"
    assert second["data_uri"] is None
    assert "hash mismatch" in second["content"]
    assert len(calls) == 1 and len(memo) == 1


def test_same_file_path_with_new_verified_bytes_is_analyzed_again(monkeypatch, tmp_path):
    calls, path, memo = _count_analysis(monkeypatch), tmp_path / "context.png", {}
    with _evidence_db() as connection:
        original, changed = _png(), _png(20)
        path.write_bytes(original)
        _insert(connection, 1, original, file_path=path)
        first = builder._load_evidence(connection, 1, 1, None, blank_assessments=memo)[0][0]
        path.write_bytes(changed)
        _insert(connection, 2, changed, file_path=path)
        second = builder._load_evidence(connection, 2, 1, None, blank_assessments=memo)[0][0]
    assert len(calls) == len(memo) == 2
    assert first["integrity_status"] == second["integrity_status"] == "VERIFIED"
    assert first["data_uri"] != second["data_uri"]
    assert base64.b64decode(second["data_uri"].split(",", 1)[1]) == changed


def test_full_memo_still_analyzes_every_uncached_image(monkeypatch):
    calls, memo = _count_analysis(monkeypatch), {f"{index:064x}": False for index in range(2048)}
    with _evidence_db() as connection:
        _insert(connection, 1, _png())
        first = builder._load_evidence(connection, 1, 1, None, blank_assessments=memo)[0]
        second = builder._load_evidence(connection, 1, 1, None, blank_assessments=memo)[0]
    assert first == second and len(first) == 1
    assert len(calls) == 2 and len(memo) == 2048


def test_finding_data_memo_is_shared_only_within_one_export(monkeypatch, tmp_path):
    calls, raw = _count_analysis(monkeypatch), _png()
    with init_db(tmp_path / "audit.db") as connection:
        scan = repo.create_scan(connection, ["https://public.example/"], {}, str(tmp_path))
        page = repo.create_page(connection, scan, "https://public.example/")
        for index, rule in enumerate(("image-alt", "link-name"), 1):
            selector = f"#target-{index}"
            markup = f'<img id="target-{index}" src="target.png">'
            check = repo.add_check_result(
                connection,
                page,
                rule,
                "FAIL",
                detail=json.dumps(
                    {
                        "selector": selector,
                        "html": markup,
                        "description": "Recorded target missing accessible name",
                    }
                ),
                criterion="1.1.1" if index == 1 else "2.4.4",
            )
            finding = repo.add_finding(
                connection,
                fingerprint=str(index),
                title="Recorded accessible name missing",
                check_result_id=check,
                rule_id=rule,
                selector=selector,
                dom_snippet=markup,
            )
            repo.add_evidence(
                connection,
                "viewport_screenshot",
                finding_id=finding,
                page_id=page,
                content="data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
                sha256=hashlib.sha256(raw).hexdigest(),
            )
        first = builder._finding_data(connection, scan)
        assert len(calls) == 1
        second = builder._finding_data(connection, scan)
        assert len(calls) == 2
    assert first == second
