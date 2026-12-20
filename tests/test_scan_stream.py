"""Scan progress survives reconnects without inventing finished work."""

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from api import state
from api.main import create_app
from api.state import ScanJobRegistry, ScanJobState, iter_sse_events
from fastapi.testclient import TestClient

from a11y_audit import scan
from a11y_audit.config import AppConfig


def _decode(frame: str) -> dict[str, Any]:
    assert frame.startswith("data: ") and frame.endswith("\n\n")
    return json.loads(frame.removeprefix("data: "))


def test_parallel_progress_reports_the_end_of_each_batch() -> None:
    job = ScanJobState(scan_id=3, target_url="https://fixture.example/")
    job.push_event("page 1/10: evidence and checks on 5 pages in parallel")
    assert (job.pages_done, job.pages_total) == (1, 10)
    job.push_event("checks: evaluating images, labels and page structure")
    assert job.stage == "heuristics"
    job.push_event("page 5/10: processed 5/10 scheduled page(s)")
    assert (job.stage, job.pages_done, job.pages_total) == ("evidence", 5, 10)
    job.push_event("recommend 1/12: example")
    assert (job.stage, job.pages_done) == ("remediation", 5)


@pytest.mark.parametrize(
    ("recorded", "status", "message"),
    [
        ("completed", "completed", "completed"),
        ("failed", "error", "failed"),
        ("error", "error", "failed"),
        ("running", "error", "interrupted"),
        ("pending", "error", "interrupted"),
        (None, "error", "interrupted"),
    ],
)
def test_saved_scan_yields_one_honest_terminal_event(
    recorded: str | None, status: str, message: str,
) -> None:
    """Disconnected workers cannot report success or leave EventSource reconnecting."""
    row = {"id": 17, "status": recorded, "runtime_seconds": 32.121}

    async def read() -> list[dict[str, Any]]:
        return [_decode(frame) async for frame in iter_sse_events(None, row)]

    (event,) = asyncio.run(read())
    assert event["scan_id"] == 17 and event["elapsed_seconds"] == 32.12
    assert event["status"] == event["stage"] == status
    assert message in event["message"]
    assert row["status"] == recorded


def test_scan_reconnect_replays_a_bounded_history_with_stable_ids() -> None:
    """A replay can overlap a previous connection without ambiguous event identity."""
    job = ScanJobState(1, "https://fixture.example/")
    for page in range(1, 301):
        job.push_event(f"page {page}/300: evidence and checks")

    async def read() -> None:
        first = iter_sse_events(job, None)
        event = _decode(await anext(first))
        await first.aclose()
        assert not job.subscribers
        assert event["event_id"] == event["pages_done"] == 151
        restarted = iter_sse_events(job, None)
        assert _decode(await anext(restarted)) == event
        job.finish()
        job.push_event("stale update")
        job.finish(status="error", message="stale result")
        rest = [_decode(frame) async for frame in restarted]
        assert [e["event_id"] for e in rest] == list(range(152, 302))
        assert rest[-1]["status"] == "completed" and rest[-1]["pages_done"] == 300
        replay = [_decode(frame) async for frame in iter_sse_events(job, None)]
        assert len(job.logs) == len(replay) == 150
        assert replay == rest
        assert not job.subscribers

    asyncio.run(read())


def test_disconnected_reader_releases_its_waiter_without_stopping_the_scan() -> None:
    """Cancellation affects only that reader. Worker events still reach other tabs."""
    job = ScanJobState(1, "https://fixture.example/")

    async def read() -> None:
        first, second = iter_sse_events(job, None), iter_sse_events(job, None)
        leaving = asyncio.create_task(anext(first))
        staying = asyncio.create_task(anext(second))
        await asyncio.sleep(0)
        assert len(job.subscribers) == 2
        leaving.cancel()
        with pytest.raises(asyncio.CancelledError):
            await leaving
        assert len(job.subscribers) == 1
        await asyncio.to_thread(job.push_event, "crawl: discovering pages")
        assert _decode(await asyncio.wait_for(staying, timeout=2))["stage"] == "crawl"
        assert not job.subscribers
        job.finish(status="error", message="Scan error: failed to load")
        (final,) = [_decode(frame) async for frame in second]
        assert final["status"] == final["stage"] == "error"
        assert final["message"] == "Scan error: failed to load"

    asyncio.run(read())


def test_heartbeat_and_close_release_idle_reader(monkeypatch: pytest.MonkeyPatch) -> None:
    """An idle connection can go away without leaving a blocking queue thread."""
    monkeypatch.setattr(state, "_HEARTBEAT_SECONDS", 0.001)
    job = ScanJobState(1, "https://fixture.example/")

    async def read() -> None:
        stream = iter_sse_events(job, None)
        assert await anext(stream) == ": keep-alive\n\n"
        await stream.aclose()

    asyncio.run(read())
    assert not job.subscribers
    assert job.status == "running"


def test_registry_retires_only_old_terminal_jobs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A long-running scan stays available while other scans finish."""
    monkeypatch.setattr(state, "_RECENT_JOB_LIMIT", 2)
    registry = ScanJobRegistry()
    active = registry.register(1, "https://one.example/")
    registry.register(2, "https://two.example/").finish()
    newest = registry.register(3, "https://three.example/")
    assert registry.get(1) is active and registry.get(3) is newest
    assert registry.get(2) is None


def test_reused_scan_number_cannot_replay_a_different_database_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The list and stream agree on interrupted scans, without changing the saved row."""
    launch = "https://first.example/"
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: {"first.example"})
    monkeypatch.setattr("api.routes.scans.load_config", lambda: AppConfig(output_dir=str(tmp_path)))
    monkeypatch.setattr("api.routes.scans.run_scan", lambda *args, **kwargs: None)
    with TestClient(create_app(tmp_path / "first.db")) as first:
        result = first.post("/api/scans/start", json={"target_url": launch})
        assert result.json()["scan_id"] == 1
        assert launch in first.get("/api/scans/1/stream").text

    other_db = tmp_path / "other.db"
    with state.open_conn(other_db) as conn:
        conn.execute("INSERT INTO scans (id, urls, status) VALUES (1, '[]', 'running')")
        conn.commit()
    with TestClient(create_app(other_db)) as other:
        assert other.get("/api/scans").json()["scans"][0]["status"] == "interrupted"
        response = other.get("/api/scans/1/stream")
        assert launch not in response.text
        assert _decode(response.text)["status"] == "error"
    with state.open_conn(other_db) as conn:
        assert conn.execute("SELECT status FROM scans WHERE id=1").fetchone()[0] == "running"


def test_same_url_workers_claim_only_their_own_scan_and_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reserve both scans before the older worker starts, then inspect each actual claim."""
    db = tmp_path / "reservations.db"
    workers: list[Callable[[], None]] = []

    def hold_worker(*, target: Callable[[], None], daemon: bool) -> SimpleNamespace:
        return SimpleNamespace(start=lambda: workers.append(target))

    def stop_at_discovery(_urls: list[str], config: AppConfig, *_: Any, **kw: Any) -> None:
        raise RuntimeError(f"Offline stop for {config.wcag_level}")

    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setattr("api.routes.scans.threading", SimpleNamespace(Thread=hold_worker))
    monkeypatch.setattr("api.routes.scans.load_config", lambda: AppConfig(output_dir=str(tmp_path)))
    monkeypatch.setattr("api.routes.scans.load_authorized_domains", lambda _: {"site.example"})
    monkeypatch.setattr("a11y_audit.provenance.engine_provenance", lambda: {})
    monkeypatch.setattr(scan, "discover", stop_at_discovery)
    launches = [("AA", "global_full"), ("AAA", "eu_eaa")]
    with TestClient(create_app(db)) as client:
        ids = []
        for level, profile in launches:
            response = client.post("/api/scans/start", json={
                "target_url": "https://site.example/", "enable_ai": False,
                "wcag_level": level, "compliance_profile": profile,
            })
            assert response.status_code == 200
            ids.append(response.json()["scan_id"])
        assert len(set(ids)) == 2
        for worker, scan_id, (level, profile) in zip(workers, ids, launches, strict=True):
            worker()
            frames = client.get(f"/api/scans/{scan_id}/stream").text.strip().split("\n\n")
            events = [_decode(frame + "\n\n") for frame in frames]
            assert {event["scan_id"] for event in events} == {scan_id}
            assert any(event["stage"] == "crawl" for event in events)
            assert events[-1]["message"] == f"Scan error: Offline stop for {level}"
            with state.open_conn(db) as conn:
                row = conn.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone()
                assert conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0] == 2
            settings = json.loads(row["config_json"])
            assert row["status"] == "failed"
            assert settings["dashboard_scan"] is True and "preallocated_api_scan" not in settings
            assert (settings["wcag_level"], settings["compliance_profile"]) == (level, profile)


@pytest.mark.parametrize("case", ["missing", "already_claimed", "wrong_url"])
def test_invalid_reservation_does_not_start_or_change_a_scan(
    case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even a running row cannot be reclaimed or used to scan another URL."""
    db = tmp_path / "reservations.db"
    url = "https://site.example/"
    monkeypatch.setattr("a11y_audit.provenance.engine_provenance", lambda: {})
    monkeypatch.setattr(scan, "discover", lambda *a, **k: pytest.fail("Discovery started"))
    with state.open_conn(db) as conn:
        settings = {"dashboard_scan": True} if case == "already_claimed" else {
            "preallocated_api_scan": True,
        }
        conn.execute(
            "INSERT INTO scans (id, urls, status, config_json) VALUES (1, ?, 'running', ?)",
            (json.dumps([url]), json.dumps(settings)),
        )
        conn.commit()
        before = conn.execute("SELECT * FROM scans").fetchall()
        with pytest.raises(ValueError, match="matching dashboard reservation"):
            scan.run_scan(
                [url + "other" if case == "wrong_url" else url],
                AppConfig(database_path=str(db)), authorized={"site.example"},
                output_dir=tmp_path, preallocated_scan_id=2 if case == "missing" else 1,
            )
        assert conn.execute("SELECT * FROM scans").fetchall() == before
