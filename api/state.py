"""Shared dependency helpers and background SSE scan job registry."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import sqlite3
import threading
import time
from collections import deque
from collections.abc import AsyncGenerator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import Header, HTTPException

from a11y_audit.db.models import init_db
from a11y_audit.server.review_repo import list_review_queue, recalculate_scan_outcomes

_REPLAY_LIMIT = 150
_RECENT_JOB_LIMIT = 50
_HEARTBEAT_SECONDS = 15.0
_TERMINAL_STATUSES = {"completed", "error"}

_STAGE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^crawl:", re.I), "crawl"),
    (re.compile(r"^(?:audit|checks):", re.I), "heuristics"),
    (re.compile(r"^evidence:", re.I), "evidence"),
    (re.compile(r"^recommend(?:\s|:)", re.I), "remediation"),
    (re.compile(r"^documents:", re.I), "documents"),
    (re.compile(r"^\[AI TRIAGE\]|^ai:\s*triaging", re.I), "ai_triage"),
    (re.compile(r"^\[AI REVIEW\]|^ai:\s*classifying", re.I), "ai_vision"),
    (re.compile(r"^report:|^issues:", re.I), "report_export"),
    (re.compile(r"^\[DONE\]", re.I), "completed"),
]


def infer_stage_and_pages(
    message: str,
    current_stage: str,
    pages_done: int,
    pages_total: int,
) -> tuple[str, int, int]:
    """Infer structured pipeline stage and page counters from a scan progress line."""
    msg = (message or "").strip()
    stage = current_stage
    m_page = re.match(r"^page\s+(\d+)/(\d+)\s*:", msg, re.I)
    if m_page:
        pages_done = int(m_page.group(1))
        pages_total = int(m_page.group(2))
        stage = "heuristics" if "evidence and checks" in msg.lower() else "axe"
        if ": processed " in msg.lower():
            stage = "evidence"
        return stage, pages_done, pages_total

    for pat, mapped in _STAGE_PATTERNS:
        if pat.search(msg):
            stage = mapped
            break
    else:
        if msg.startswith("axe") or "axe" in msg.lower()[:12]:
            stage = "axe"
    return stage, pages_done, pages_total


def _wake_subscriber(waiter: asyncio.Future[None]) -> None:
    """Resolve a notification on the consumer's event loop unless it disconnected."""
    if not waiter.done():
        waiter.set_result(None)


@dataclass
class ScanJobState:
    """In-memory live execution tracker for an active background scan."""

    scan_id: int
    target_url: str
    started_at: float = field(default_factory=time.perf_counter)
    stage: str = "queued"
    status: str = "running"
    pages_done: int = 0
    pages_total: int = 0
    logs: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=_REPLAY_LIMIT))
    subscribers: set[asyncio.Future[None]] = field(default_factory=set)
    lock: threading.Lock = field(default_factory=threading.Lock)
    _event_id: int = 0

    def push_event(
        self,
        message: str,
        *,
        status: str | None = None,
        stage: str | None = None,
    ) -> None:
        """Append progress once and wake any readers waiting for new events."""
        with self.lock:
            if self.status in _TERMINAL_STATUSES:
                return
            new_stage, p_done, p_tot = infer_stage_and_pages(
                message, self.stage, self.pages_done, self.pages_total
            )
            self.stage = stage or new_stage
            self.pages_done = p_done
            self.pages_total = p_tot
            if status:
                self.status = status
            self._event_id += 1
            evt = {
                "event_id": self._event_id,
                "scan_id": self.scan_id,
                "stage": self.stage,
                "status": self.status,
                "message": message,
                "pages_done": self.pages_done,
                "pages_total": self.pages_total,
                "elapsed_seconds": round(time.perf_counter() - self.started_at, 2),
            }
            self.logs.append(evt)
            # A slow reader catches up from the same bounded history. A burst of
            # events schedules at most one notification per waiting reader.
            for waiter in self.subscribers:
                with contextlib.suppress(RuntimeError):  # The client loop already closed.
                    waiter.get_loop().call_soon_threadsafe(_wake_subscriber, waiter)
            self.subscribers.clear()

    def finish(self, *, status: str = "completed", message: str | None = None) -> None:
        """Publish one terminal event, including for readers that reconnect later."""
        terminal = "completed" if status == "completed" else "error"
        fallback = "Scan completed." if terminal == "completed" else "Scan failed."
        self.push_event(message or fallback, status=terminal, stage=terminal)

    async def events_after(self, cursor: int) -> list[dict[str, Any]]:
        """Replay retained progress or wait for a worker notification without polling."""
        with self.lock:
            if self._event_id > cursor:
                return [event for event in self.logs if event["event_id"] > cursor]
            waiter = asyncio.get_running_loop().create_future()
            self.subscribers.add(waiter)
        try:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(waiter, timeout=_HEARTBEAT_SECONDS)
        finally:
            with self.lock:
                self.subscribers.discard(waiter)
        with self.lock:
            return [event for event in self.logs if event["event_id"] > cursor]


class ScanJobRegistry:
    """Thread-safe registry mapping SQLite scan_id to active ScanJobState."""

    def __init__(self) -> None:
        self._jobs: dict[int, ScanJobState] = {}
        self._lock = threading.Lock()

    def register(self, scan_id: int, target_url: str) -> ScanJobState:
        """Keep active jobs and recent terminal logs. Older statuses remain in SQLite."""
        with self._lock:
            if len(self._jobs) >= _RECENT_JOB_LIMIT:
                for key, previous in list(self._jobs.items()):
                    if previous.status in _TERMINAL_STATUSES:
                        del self._jobs[key]
                    if len(self._jobs) < _RECENT_JOB_LIMIT:
                        break
            job = ScanJobState(scan_id=scan_id, target_url=target_url)
            self._jobs[scan_id] = job
            return job

    def get(self, scan_id: int) -> ScanJobState | None:
        """Return the job for the scan if its progress is still in memory."""
        with self._lock:
            return self._jobs.get(scan_id)


def get_db_path(explicit: str | Path | None = None) -> str:
    """Resolve SQLite database path cleanly."""
    return str(
        explicit
        or os.environ.get("A11Y_DB_PATH")
        or ("data/a11y_audit.db" if Path("data/a11y_audit.db").exists() else "output/audit.db")
    )


_DB_INIT_LOCK = threading.Lock()
_INITIALIZED_DBS: set[str] = set()
_CACHE_LOCK = threading.Lock()
_SCAN_LOCKS: dict[tuple[str, int], threading.Lock] = {}
_CTX_CACHE: dict[tuple[str, int, str, str, int, str], dict[str, Any]] = {}
_QUEUE_CACHE: dict[tuple[str, int, str, int, str], dict[str, Any]] = {}


def _ensure_db_initialized(db_path: str | Path) -> str:
    resolved = str(Path(db_path).resolve())
    if resolved in _INITIALIZED_DBS:
        return resolved
    with _DB_INIT_LOCK:
        if resolved not in _INITIALIZED_DBS:
            conn = init_db(db_path)
            conn.close()
            _INITIALIZED_DBS.add(resolved)
    return resolved


@contextlib.contextmanager
def open_conn(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Open a thread-safe SQLite connection with guaranteed close on exit."""
    resolved = _ensure_db_initialized(db_path)
    conn = sqlite3.connect(resolved, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    try:
        yield conn
    finally:
        conn.close()


def _db_identity(conn: sqlite3.Connection) -> str:
    row = conn.execute("PRAGMA database_list").fetchone()
    return str(row[2] if row and row[2] else ":memory:")


def _scan_version_token(conn: sqlite3.Connection, scan_id: int) -> tuple[str, int, str]:
    s_row = conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if not s_row:
        return ("missing", 0, "")
    d_row = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM review_decisions WHERE scan_id = ?",
        (scan_id,),
    ).fetchone()
    return (str(s_row[0] or ""), int(d_row[0] or 0), str(d_row[1] or ""))


def _scan_lock(db_id: str, scan_id: int) -> threading.Lock:
    with _CACHE_LOCK:
        key = (db_id, scan_id)
        if key not in _SCAN_LOCKS:
            _SCAN_LOCKS[key] = threading.Lock()
        return _SCAN_LOCKS[key]


def invalidate_scan_cache(scan_id: int) -> None:
    """Clear cached scan context and review queue entries after writes."""
    with _CACHE_LOCK:
        for k in [k for k in _CTX_CACHE if k[1] == scan_id]:
            _CTX_CACHE.pop(k, None)
        for k in [k for k in _QUEUE_CACHE if k[1] == scan_id]:
            _QUEUE_CACHE.pop(k, None)


def cached_recalculate(
    conn: sqlite3.Connection,
    scan_id: int,
    *,
    compliance_profile: str | None = None,
) -> dict[str, Any]:
    """Single-flight cached recalculate_scan_outcomes keyed on DB version token."""
    db_id = _db_identity(conn)
    prof = compliance_profile or ""
    with _scan_lock(db_id, scan_id):
        status_tok, dec_cnt, max_ts = _scan_version_token(conn, scan_id)
        key = (db_id, scan_id, prof, status_tok, dec_cnt, max_ts)
        with _CACHE_LOCK:
            cached = _CTX_CACHE.get(key)
        if cached is not None:
            return cached
        ctx = recalculate_scan_outcomes(conn, scan_id, compliance_profile=compliance_profile)
        with _CACHE_LOCK:
            _CTX_CACHE[key] = ctx
        return ctx


def cached_review_queue(
    conn: sqlite3.Connection,
    scan_id: int,
    **filters: str | None,
) -> dict[str, Any]:
    """Single-flight cached review queue reusing cached_recalculate context."""
    ctx = cached_recalculate(conn, scan_id)
    if any(filters.values()):
        return list_review_queue(conn, scan_id, precomputed_ctx=ctx, **filters)
    db_id = _db_identity(conn)
    with _scan_lock(db_id, scan_id):
        status_tok, dec_cnt, max_ts = _scan_version_token(conn, scan_id)
        key = (db_id, scan_id, status_tok, dec_cnt, max_ts)
        with _CACHE_LOCK:
            cached = _QUEUE_CACHE.get(key)
        if cached is not None:
            return cached
        data = list_review_queue(conn, scan_id, precomputed_ctx=ctx)
        with _CACHE_LOCK:
            _QUEUE_CACHE[key] = data
        return data


def require_api_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> None:
    """Enforce optional API_KEY authentication when configured."""
    expected = os.environ.get("API_KEY", "").strip()
    if not expected:
        return
    token = (x_api_key or "").strip()
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if token != expected:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


async def iter_sse_events(
    job: ScanJobState | None,
    scan_row: dict[str, Any] | None,
) -> AsyncGenerator[str, None]:
    """Yield SSE-formatted data frames for a running or completed scan."""
    if job is None:
        row = scan_row or {}
        recorded = str(row.get("status") or "").lower()
        status = "completed" if recorded == "completed" else "error"
        if recorded == "completed":
            message = "Scan completed."
        elif recorded in {"failed", "error"}:
            message = "Scan failed. Check the saved results before retrying."
        else:
            message = "Scan progress was interrupted. No live worker is available."
        payload = {
            "scan_id": row.get("id"),
            "stage": status,
            "status": status,
            "message": message,
            "pages_done": 0,
            "pages_total": 0,
            "elapsed_seconds": round(float(row.get("runtime_seconds") or 0.0), 2),
        }
        yield f"data: {json.dumps(payload)}\n\n"
        return

    cursor = 0
    while True:
        events = await job.events_after(cursor)
        if not events:
            yield ": keep-alive\n\n"
        for evt in events:
            cursor = evt["event_id"]
            yield f"data: {json.dumps(evt)}\n\n"
            if evt["status"] in _TERMINAL_STATUSES:
                return
