"""Finalize URL accounting against actual persisted page execution."""

from __future__ import annotations

import sqlite3
from typing import Any

from .ledger import persist_crawl_ledger, transition_crawl_url


def finalize_crawl_ledger(
    conn: sqlite3.Connection,
    scan_id: int,
    urls: list[str],
    items: list[dict[str, Any]],
    *,
    failed: bool = False,
) -> None:
    """Every discovered URL gets a final disposition; loading never proves inspection."""
    if not items:
        items = [{"url": url, "state": "DISCOVERED", "loaded": True} for url in urls]
    persist_crawl_ledger(conn, scan_id, items)
    pages = {
        row["url"]: dict(row)
        for row in conn.execute(
            "SELECT url,status,render_quality FROM pages WHERE scan_id=?", (scan_id,)
        )
    }
    for item in items:
        url = str(item.get("url") or "")
        if not url or item.get("state") not in {None, "DISCOVERED"}:
            continue
        row = pages.get(url)
        if row and row["status"] == "completed":
            state, reason = "INSPECTED", "Configured page checks executed; see criterion coverage."
        elif row and row["status"] == "skipped_template_cluster":
            state, reason = "SKIPPED", "Template sampling: this URL did not receive page checks."
        elif row and row["status"] == "error":
            state, reason = (
                "FAILED",
                "Page navigation or rendering failed; checks did not complete.",
            )
        elif failed:
            state, reason = "FAILED", "Scan aborted before this page's checks completed."
        else:
            state, reason = (
                "SKIPPED",
                "Not inspected within the selected scope or execution budget.",
            )
        transition_crawl_url(conn, scan_id, url, state, reason)
