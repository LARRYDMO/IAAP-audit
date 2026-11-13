"""Per-URL crawl accounting, independent of whether accessibility checks ran."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import Counter
from typing import Any

from ..url_utils import sanitize_text, sanitize_url


def _ensure_table(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS crawl_url_ledger (
            scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
            url_key TEXT NOT NULL,
            url TEXT NOT NULL,
            state TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            final_url TEXT,
            http_status INTEGER,
            loaded INTEGER NOT NULL DEFAULT 0,
            referrers TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            PRIMARY KEY (scan_id, url_key)
        )
    """)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(crawl_url_ledger)")}
    if "category" not in columns:
        conn.execute("ALTER TABLE crawl_url_ledger ADD COLUMN category TEXT NOT NULL DEFAULT ''")


def _url_key(url: str) -> str:
    # Keep query-distinct resources separate without persisting credentials or signatures.
    return hashlib.sha256(url.split("#", 1)[0].encode()).hexdigest()


def _state(value: str) -> str:
    if value.startswith("SKIPPED_") or value == "OUT_OF_SCOPE":
        return "SKIPPED"
    return value


def persist_crawl_ledger(
    conn: sqlite3.Connection, scan_id: int, items: list[dict[str, Any]],
) -> int:
    """Persist sanitized discovery accounting; loading alone never means inspected."""
    _ensure_table(conn)
    for item in items:
        url = str(item.get("url") or "")
        if not url:
            continue
        conn.execute("""
            INSERT INTO crawl_url_ledger (
                scan_id, url_key, url, state, category, reason, final_url, http_status,
                loaded, referrers
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scan_id, url_key) DO UPDATE SET
                state=excluded.state, category=excluded.category, reason=excluded.reason,
                final_url=excluded.final_url,
                http_status=excluded.http_status, loaded=excluded.loaded,
                referrers=excluded.referrers, updated_at=datetime('now')
        """, (
            scan_id, _url_key(url), sanitize_url(url),
            _state(str(item.get("state") or "DISCOVERED")),
            str(item.get("category") or item.get("state") or "DISCOVERED"),
            sanitize_text(str(item.get("reason") or "")),
            sanitize_url(str(item.get("final_url") or "")), item.get("http_status"),
            int(bool(item.get("loaded"))),
            json.dumps(sorted({sanitize_url(str(ref)) for ref in item.get("referrers", [])})),
        ))
    conn.commit()
    return len(items)


def transition_crawl_url(
    conn: sqlite3.Connection, scan_id: int, url: str, state: str, reason: str = "",
    *, http_status: int | None = None,
) -> None:
    """Record the final audit disposition, for example INSPECTED or SKIPPED with a reason."""
    _ensure_table(conn)
    row = conn.execute(
        "SELECT url_key FROM crawl_url_ledger WHERE scan_id = ? AND url_key = ?",
        (scan_id, _url_key(url)),
    ).fetchone()
    if row is None:
        persist_crawl_ledger(conn, scan_id, [{"url": url, "state": state, "reason": reason,
                                           "http_status": http_status}])
        return
    conn.execute(
        "UPDATE crawl_url_ledger SET state = ?, category = ?, reason = ?, "
        "http_status = COALESCE(?, http_status), updated_at = datetime('now') "
        "WHERE scan_id = ? AND url_key = ?",
        (_state(state), state, sanitize_text(reason), http_status, scan_id, _url_key(url)),
    )
    conn.commit()


def load_crawl_ledger(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    """Return a report-ready ledger and counts with no inferred successful inspection."""
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='crawl_url_ledger'"
    ).fetchone():
        return {'items': [], 'counts': {}, 'total': 0, 'inspected': 0, 'not_inspected': 0}
    columns = [
        "url_key", "url", "state", "category", "reason", "final_url", "http_status", "loaded",
        "referrers",
    ]
    items = []
    for row in conn.execute(
        "SELECT url_key, url, state, category, reason, final_url, http_status, loaded, referrers "
        "FROM crawl_url_ledger WHERE scan_id = ? ORDER BY url, url_key", (scan_id,)
    ):
        item = dict(zip(columns, row, strict=True))
        item["loaded"] = bool(item["loaded"])
        item["referrers"] = json.loads(item["referrers"] or "[]")
        items.append(item)
    from .execution import load_page_execution

    executions = {value['requested_url_hash']: value
                  for value in load_page_execution(conn, scan_id).values()}
    for item in items:
        execution = executions.get(item['url_key'])
        item['audit_completeness'] = execution['coverage'] if execution else 'NOT_ATTEMPTED'
        item['audit_mode'] = execution.get('audit_mode') if execution else None
    counts = dict(Counter(item["state"] for item in items))
    return {"items": items, "counts": counts, "total": len(items),
            "inspected": counts.get("INSPECTED", 0),
            "not_inspected": len(items) - counts.get("INSPECTED", 0)}
