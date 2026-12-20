"""Parallel page audits against the real repository, without network access."""

import json
import sqlite3
import threading
from contextlib import closing, contextmanager, nullcontext
from pathlib import Path
from typing import Any

import pytest

from a11y_audit import scan
from a11y_audit.checks._common import persist_result
from a11y_audit.config import AppConfig
from a11y_audit.db.models import init_db


@pytest.mark.parametrize(
    ("workers", "dashboard"), [(1, False), (2, False), (5, False), (10, False),
                               (5, True), (2, True)],
)
def test_parallel_workers_preserve_shared_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, workers: int, dashboard: bool,
) -> None:
    """Concurrent identical failures must share a root and retain every page's evidence."""
    if workers > 1 and sqlite3.threadsafety != 3:
        pytest.skip("This build only permits serial SQLite scans")
    urls = [f"https://fixture.example/item/{i}" for i in range(10)]
    db = tmp_path / "scan.db"
    cfg = AppConfig(database_path=str(db), page_delay_seconds=0)
    if not dashboard or workers == 2:
        cfg.max_concurrent_pages = workers
    scan_id = None
    if dashboard:
        monkeypatch.setattr(scan, "dashboard_workers", lambda n: min(n, 5))
        with closing(init_db(db)) as conn:
            scan_id = scan.repo.create_scan(
                conn, urls, {"preallocated_api_scan": True}, str(tmp_path),
            )
            # The dashboard commits its reservation as running before dispatch.
            conn.execute("UPDATE scans SET status='running' WHERE id=?", (scan_id,))
            conn.commit()
    barrier = threading.Barrier(workers, timeout=15)
    threads: set[int] = set()
    closed: list[str] = []

    @contextmanager
    def browser(_config: AppConfig):
        owner = threading.get_ident()
        yield owner
        assert threading.get_ident() == owner

    class Page:
        audit_navigation = {"http_status": 200, "render_quality": "OK"}

        def __init__(self, owner: int, url: str, *_: object, **kwargs: object) -> None:
            self.owner = owner
            self.url = url

        def title(self) -> str:
            return self.url

        def evaluate(self, script: str) -> Any:
            return 100 if "timeOrigin" in script else {"h1": self.url, "nav": [], "help": []}

        def close(self) -> None:
            assert threading.get_ident() == self.owner
            closed.append(self.url)

    def check(
        page: Page, conn: sqlite3.Connection, page_id: int, *args: Any, **kwargs: Any,
    ) -> None:
        assert threading.get_ident() == page.owner
        threads.add(page.owner)
        barrier.wait()
        for i in ("help", "basket", "settings"):
            selector = f"#action-{i}"
            persist_result(
                conn, page_id, rule_id=f"fixture-{i}", result="FAIL", criterion="4.1.2",
                selector=selector, detail={"title": "Name missing", "selector": selector},
                dom_snippet=f'<button id="action-{i}"></button>',
            )
        conn.execute("UPDATE pages SET render_quality='OK' WHERE id=?", (page_id,))

    monkeypatch.setattr(scan, "discover", lambda *a, **k: urls)
    monkeypatch.setattr(scan, "chromium_context", browser)
    monkeypatch.setattr(scan, "load_page", Page)
    monkeypatch.setattr(scan, "_run_deterministic", check)
    monkeypatch.setattr("a11y_audit.provenance.engine_provenance", lambda: {})
    for name in (
        "evidence.capture.capture_missing_finding_targets",
        "evidence.inventory.record_page_image_inventory",
        "evidence.packet.enrich_page_findings_evidence",
        "checks.pdf_checker.audit_discovered_pdf_documents",
    ):
        monkeypatch.setattr(f"a11y_audit.{name}", lambda *a, **k: None)
    messages: list[str] = []
    result = scan.run_scan(
        urls, cfg, authorized={"fixture.example"}, output_dir=tmp_path, mode="axe-only",
        preallocated_scan_id=scan_id, progress=messages.append,
    )
    assert not any("worker(s)" in line or "pages in parallel" in line for line in messages)
    assert len(threads) == workers == result.timings["page_workers"]
    assert sorted(closed) == urls
    assert [p["page_url"] for p in result.timings["page_durations"]] == urls
    with sqlite3.connect(db) as conn:
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert conn.execute("SELECT url,status FROM pages ORDER BY id").fetchall() == [
            (url, "completed") for url in urls
        ]
        rows = conn.execute(
            "SELECT occurrence_count,affected_urls FROM findings WHERE rule_id LIKE 'fixture-%'"
        ).fetchall()
        assert len(rows) == 3
        assert all(n == 10 and sorted(json.loads(affected)) == urls for n, affected in rows)
        bound = conn.execute(
            "SELECT COUNT(*) FROM finding_occurrences o "
            "JOIN check_results c ON c.id=o.check_result_id AND c.page_id=o.page_id "
            "JOIN evidence e ON e.finding_id=o.finding_id AND e.page_id=o.page_id "
            "WHERE e.evidence_type='check_detail' AND e.id IN "
            "(SELECT value FROM json_each(o.evidence_ids))"
        ).fetchone()
        assert bound == (30,)


def test_worker_failure_drains_the_batch_before_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unexpected worker exception cannot leave late writes or a disabled commit."""
    cfg = AppConfig(page_delay_seconds=0)
    release = threading.Event()
    finished = threading.Event()

    def write(context: object, task: scan._PageTask, audit: scan._Audit) -> None:
        if task.index == 1:
            release.set()
            raise RuntimeError("coordinator failed")
        assert release.wait(10)
        audit.conn.execute("INSERT INTO scans (urls) VALUES ('[]')")
        audit.conn.commit()
        finished.set()

    monkeypatch.setattr(scan, "_inspect_page", write)
    tasks = [scan._PageTask(i, i, "https://fixture.example/", "t", {}) for i in (1, 2)]
    with closing(init_db(tmp_path / "rollback.db")) as conn:
        audit = scan._Audit(cfg, 1, conn, set(), tmp_path, "axe-only", None, False, 2, None)
        with scan.BrowserWorkerPool(cfg, context_factory=lambda _: nullcontext()) as pool:
            with pytest.raises(RuntimeError, match="coordinator failed"):
                scan._run_page_batch(None, pool, audit, tasks)
            assert finished.is_set()
            assert not conn.parallel_pages and not conn.defer_commits
            assert not conn.in_transaction
            assert conn.execute("SELECT COUNT(*) FROM scans").fetchone()[0] == 0
