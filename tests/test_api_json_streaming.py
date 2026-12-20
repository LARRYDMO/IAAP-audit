"""The real JSON export endpoint streams identical public bytes after DB closure."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import tracemalloc
from contextlib import contextmanager
from decimal import Decimal

import pytest
from api.routes import exports


def _endpoint(tmp_path, monkeypatch, value):
    connections, closed, calls = [], [], []

    @contextmanager
    def connection_factory():
        connection = sqlite3.connect(tmp_path / "private-route.db")
        connections.append(connection)
        closed.append(False)
        try:
            yield connection
        finally:
            connection.close()
            closed[-1] = True

    def observed_context(kind, connection, scan_id, **kwargs):
        assert connection.execute("SELECT 1").fetchone() == (1,)
        calls.append((kind, scan_id, kwargs))
        return value

    monkeypatch.setattr(
        exports, "cached_recalculate",
        lambda connection, scan_id, **kwargs: observed_context(
            "cached", connection, scan_id, **kwargs
        ),
    )
    monkeypatch.setattr(
        exports, "recalculate_scan_outcomes",
        lambda connection, scan_id, **kwargs: observed_context(
            "branding", connection, scan_id, **kwargs
        ),
    )
    router = exports.build_exports_router(connection_factory)
    endpoint = next(
        route.endpoint for route in router.routes
        if route.path == "/api/scans/{scan_id}/export/{fmt}"
    )
    return endpoint, connections, closed, calls


def _write_actual_response(response, path, closed):
    """Consume the real ASGI response into a file, never a buffered HTTP client."""
    observed = {"body_bytes": 0, "nonempty_chunks": 0, "largest_chunk": 0}

    async def consume():
        with path.open("wb") as destination:
            async def send(message):
                assert closed and all(closed)
                if message["type"] == "http.response.start":
                    observed["status"] = message["status"]
                    observed["headers"] = dict(message["headers"])
                elif message["type"] == "http.response.body":
                    data = message.get("body", b"")
                    destination.write(data)
                    observed["body_bytes"] += len(data)
                    observed["nonempty_chunks"] += bool(data)
                    observed["largest_chunk"] = max(observed["largest_chunk"], len(data))
                else:
                    raise AssertionError("Unexpected ASGI response message")

            async def receive():
                raise AssertionError(
                    "ASGI2.4 response streaming does not need a DB/request iterator"
                )

            await response(
                {"type": "http", "method": "GET", "asgi": {"spec_version": "2.4"}},
                receive, send,
            )

    asyncio.run(consume())
    return observed


def _assert_wire_contract(observed, value, path):
    legacy = json.dumps(exports._sanitize_secrets_in_obj(value), indent=2, default=str)
    assert path.read_bytes() == legacy.encode("utf-8")
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(legacy)
    assert observed["status"] == 200
    assert observed["headers"][b"content-type"] == b"application/json"
    assert observed["headers"][b"content-disposition"] == (
        b'attachment; filename="scan_17_report.json"'
    )
    assert observed["body_bytes"] == path.stat().st_size


def test_large_json_route_has_bounded_server_response_working_memory(tmp_path, monkeypatch):
    shared = "data:image/png;base64," + "A" * (96 * 1024)
    value = {"findings": [], "extra_payload": [
        {"ordinal": index, "same_immutable_payload": shared} for index in range(256)
    ]}
    endpoint, _, closed, _ = _endpoint(tmp_path, monkeypatch, value)
    output = tmp_path / "download.json"
    tracemalloc.start()
    try:
        response = endpoint(17, "json", compliance_profile=None, branding_profile_id=None)
        assert closed == [True]
        observed = _write_actual_response(response, output, closed)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    measurement = {
        "traced_peak_bytes": peak,
        "exported_json_bytes": output.stat().st_size,
        "working_memory_limit_bytes": 16 * 1024 * 1024,
        "nonempty_asgi_body_chunks": observed["nonempty_chunks"],
        "largest_asgi_body_chunk_bytes": observed["largest_chunk"],
        "scope": (
            "real server route/privacy/ASGI response; prebuilt model and client buffering excluded"
        ),
    }
    (tmp_path / "measurement.json").write_text(json.dumps(measurement), encoding="utf-8")
    assert output.stat().st_size > 24 * 1024 * 1024
    assert peak < 16 * 1024 * 1024
    assert observed["nonempty_chunks"] > 1
    assert observed["largest_chunk"] < 256 * 1024
    _assert_wire_contract(observed, value, output)


@pytest.mark.parametrize("branding", (None, "configured-brand"))
def test_json_download_retains_public_bytes_headers_profile_and_closed_database(
    tmp_path, monkeypatch, branding
):
    value = {
        "findings": [{"id": 5, "selector": "#own-target", "evidence_id": 9}],
        "unicode": "café ✓", "tuple": (1, "two", None), "decimal": Decimal("1.2500"),
        "api_key": "PRIVATE_KEY", "file_path": r"C:\Users\private\audit.db",
        "html": '<input value="PRIVATE_FORM">',
    }
    endpoint, connections, closed, calls = _endpoint(tmp_path, monkeypatch, value)
    response = endpoint(
        17, "json", compliance_profile="aaa-eu", branding_profile_id=branding
    )
    assert closed == [True]
    with pytest.raises(sqlite3.ProgrammingError):
        connections[0].execute("SELECT 1")
    output = tmp_path / "download.json"
    observed = _write_actual_response(response, output, closed)
    _assert_wire_contract(observed, value, output)
    expected_kwargs = {"compliance_profile": "aaa-eu"}
    if branding:
        expected_kwargs["branding_profile_id"] = branding
    assert calls == [("branding" if branding else "cached", 17, expected_kwargs)]
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["findings"] == value["findings"]
    assert payload["api_key"] == "[redacted]"
    assert "PRIVATE_" not in output.read_text(encoding="utf-8")
