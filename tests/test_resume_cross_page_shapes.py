"""Resume regressions for stored scan-level comparison inputs and findings."""

import json
import sqlite3
from contextlib import nullcontext
from pathlib import Path
from typing import Any

import pytest

from a11y_audit import scan
from a11y_audit.checks.cross_page import check_cross_page
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db


class _RecordedPage:
    """Deterministic page double used only through the scanner's normal loader seam."""

    last_response_status = 200

    def __init__(self, url: str) -> None:
        self.url = url
        self.closed = False

    def title(self) -> str:
        """Return the duplicate title shared by the synthetic pages."""
        return "Example"

    def evaluate(self, script: str) -> dict[str, Any]:
        """Return comparison inputs without opening a browser or network connection."""
        return {"h1": "Example", "nav": ["Home"], "help": []}

    def close(self) -> None:
        """Record that the synthetic page was released."""
        self.closed = True


def _shape(url: str) -> dict[str, Any]:
    return {
        "url": url,
        "title": "Example",
        "h1": "Example",
        "nav": ["Home"],
        "help": [],
        "render_quality": "OK",
    }


def _seed_scan(
    tmp_path: Path,
    urls: list[str],
    completed_urls: list[str],
    *,
    save_shapes: bool,
    mode: str = "axe-only",
) -> tuple[sqlite3.Connection, AppConfig, int]:
    conn = init_db(tmp_path / "resume.db")
    config = AppConfig(database_path=str(tmp_path / "resume.db"))
    from a11y_audit.provenance import engine_provenance, resume_identity
    from a11y_audit.scope import derive_draft_scope

    recorded_config = {
        **config.model_dump(),
        "execution_mode": mode,
        "ai_analysis_enabled": False,
        "scope_only": False,
        "scope": derive_draft_scope(pages=[{"url": u} for u in urls]).to_dict(),
        "engine_provenance": engine_provenance(),
        "execution_policy_version": 1,
    }
    recorded_config["resume_identity"] = resume_identity(urls, recorded_config, tmp_path / "output")
    scan_id = repo.create_scan(conn, urls, recorded_config, str(tmp_path / "output"))
    for url in completed_urls:
        page_id = repo.create_page(conn, scan_id, url)
        conn.execute(
            "UPDATE pages SET status = 'completed', title = 'Example', render_quality = 'OK' "
            "WHERE id = ?",
            (page_id,),
        )
        if save_shapes:
            repo.add_evidence(
                conn, page_id=page_id, evidence_type="page_shape", content=json.dumps(_shape(url))
            )
    conn.commit()
    check_cross_page([_shape(url) for url in completed_urls], conn, scan_id)
    return conn, config, scan_id


def _stub_scan_io(
    monkeypatch: pytest.MonkeyPatch, loaded_urls: list[str], checked_urls: list[str]
) -> None:
    """Keep real SQLite/check aggregation while replacing browser and document I/O."""
    from a11y_audit.checks import pdf_checker
    from a11y_audit.crawler import clustering
    from a11y_audit.evidence import capture, packet

    def load(context: Any, url: str, config: Any, authorized: set[str], **kwargs: Any) -> Any:
        assert authorized == {"example.test"}
        loaded_urls.append(url)
        return _RecordedPage(url)

    def deterministic(page: Any, conn: Any, page_id: int, *args: Any, **kwargs: Any) -> dict:
        checked_urls.append(page.url)
        conn.execute("UPDATE pages SET render_quality = 'OK' WHERE id = ?", (page_id,))
        return {}

    monkeypatch.setattr(scan, "discover", lambda urls, *args, **kwargs: list(urls))
    monkeypatch.setattr(scan, "chromium_context", lambda config: nullcontext(object()))
    monkeypatch.setattr(scan, "load_page", load)
    monkeypatch.setattr(scan, "_run_deterministic", deterministic)
    monkeypatch.setattr(clustering, "extract_dom_skeleton", lambda page: "body()")
    # Target capture is browser I/O, outside this recorded-page comparison fixture.
    monkeypatch.setattr(capture, "capture_missing_finding_targets",
                        lambda *args, **kwargs: None)
    monkeypatch.setattr(packet, "enrich_page_findings_evidence", lambda *args, **kwargs: None)
    monkeypatch.setattr(pdf_checker, "audit_discovered_pdf_documents", lambda *args, **kwargs: [])


def _assert_duplicate_title_review(conn: sqlite3.Connection, scan_id: int) -> None:
    result = conn.execute(
        "SELECT result FROM scan_check_results WHERE scan_id = ? AND rule_id = 'unique-page-title'",
        (scan_id,),
    ).fetchone()
    assert result["result"] == "NEEDS_REVIEW"
    findings = repo.get_findings_for_scan(conn, scan_id)
    assert any(finding["rule_id"] == "unique-page-title" for finding in findings)


def test_all_completed_resume_reuses_saved_shapes_without_losing_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Skipping every completed page must not turn known duplicate titles into NOT_TESTED."""
    urls = ["https://example.test/about", "https://example.test/contact"]
    conn, config, scan_id = _seed_scan(tmp_path, urls, urls, save_shapes=True)
    loaded_urls: list[str] = []
    checked_urls: list[str] = []
    _stub_scan_io(monkeypatch, loaded_urls, checked_urls)
    try:
        result = scan.run_scan(
            urls,
            config,
            authorized={"example.test"},
            output_dir=tmp_path / "output",
            mode="axe-only",
        )
        assert result.scan_id == scan_id
        assert loaded_urls == checked_urls == []
        _assert_duplicate_title_review(conn, scan_id)
        shape_count = conn.execute(
            "SELECT COUNT(*) FROM evidence WHERE evidence_type = 'page_shape'"
        ).fetchone()[0]
        assert shape_count == 2
    finally:
        conn.close()


def test_mixed_resume_compares_new_page_with_saved_completed_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The new page is compared with prior completed pages instead of being tested alone."""
    urls = ["https://example.test/about", "https://example.test/contact"]
    conn, config, scan_id = _seed_scan(tmp_path, urls, urls[:1], save_shapes=True)
    loaded_urls: list[str] = []
    checked_urls: list[str] = []
    _stub_scan_io(monkeypatch, loaded_urls, checked_urls)
    try:
        scan.run_scan(
            urls,
            config,
            authorized={"example.test"},
            output_dir=tmp_path / "output",
            mode="axe-only",
        )
        assert loaded_urls == checked_urls == urls[1:]
        _assert_duplicate_title_review(conn, scan_id)
        saved = conn.execute(
            "SELECT content FROM evidence WHERE evidence_type = 'page_shape' ORDER BY id"
        ).fetchall()
        assert [json.loads(row["content"])["url"] for row in saved] == urls
    finally:
        conn.close()


def test_legacy_completed_pages_restore_shapes_through_existing_safe_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Older scans reconstruct only comparison inputs and retain completed check records."""
    urls = ["https://example.test/about", "https://example.test/contact"]
    conn, config, scan_id = _seed_scan(tmp_path, urls, urls, save_shapes=False)
    loaded_urls: list[str] = []
    checked_urls: list[str] = []
    _stub_scan_io(monkeypatch, loaded_urls, checked_urls)
    try:
        scan.run_scan(
            urls,
            config,
            authorized={"example.test"},
            output_dir=tmp_path / "output",
            mode="axe-only",
        )
        assert loaded_urls == urls
        assert checked_urls == []
        _assert_duplicate_title_review(conn, scan_id)
        assert scan._stored_page_shape(conn, 1)["url"] == urls[0]
        assert scan._stored_page_shape(conn, 2)["url"] == urls[1]
    finally:
        conn.close()


def test_failed_legacy_shape_restore_retains_prior_results_and_discloses_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unavailable old pages must not erase their previously recorded comparison findings."""
    urls = ["https://example.test/about", "https://example.test/contact"]
    conn, config, scan_id = _seed_scan(tmp_path, urls, urls, save_shapes=False)
    before = [dict(row) for row in conn.execute("SELECT * FROM scan_check_results ORDER BY id")]
    original_finding_ids = [row["id"] for row in repo.get_findings_for_scan(conn, scan_id)]
    _stub_scan_io(monkeypatch, [], [])

    def unavailable(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("Synthetic page unavailable")

    monkeypatch.setattr(scan, "load_page", unavailable)
    progress: list[str] = []
    try:
        scan.run_scan(
            urls,
            config,
            authorized={"example.test"},
            output_dir=tmp_path / "output",
            mode="axe-only",
            progress=progress.append,
        )
        after = [dict(row) for row in conn.execute("SELECT * FROM scan_check_results ORDER BY id")]
        assert after == before
        resumed_ids = [row["id"] for row in repo.get_findings_for_scan(conn, scan_id)]
        assert resumed_ids == original_finding_ids
        assert any("comparisons were not refreshed" in message for message in progress)
        _assert_duplicate_title_review(conn, scan_id)
    finally:
        conn.close()


def test_new_page_shape_failure_retains_checks_and_previous_comparison_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Unavailable new-page comparison inputs do not stop results or recommendation stages."""
    urls = ["https://example.test/about", "https://example.test/contact"]
    conn, config, scan_id = _seed_scan(tmp_path, urls, urls, save_shapes=True, mode="deterministic")
    page_id = conn.execute("SELECT id FROM pages WHERE url = ?", (urls[1],)).fetchone()[0]
    conn.execute("UPDATE pages SET status = 'pending' WHERE id = ?", (page_id,))
    conn.commit()
    before = [dict(row) for row in conn.execute("SELECT * FROM scan_check_results ORDER BY id")]
    prior_ids = [row["id"] for row in repo.get_findings_for_scan(conn, scan_id)]
    _stub_scan_io(monkeypatch, [], [])
    recommendation_stages: list[int] = []

    def malformed_page(*args: Any, **kwargs: Any) -> _RecordedPage:
        page = _RecordedPage(urls[1])
        page.evaluate = lambda script: ""
        return page

    def deterministic(
        page: Any, database: Any, current_page_id: int, *args: Any, **kw: Any
    ) -> dict:
        repo.add_check_result(database, current_page_id, "page-title", "PASS", criterion="2.4.2")
        return {}

    monkeypatch.setattr(scan, "load_page", malformed_page)
    monkeypatch.setattr(scan, "_run_deterministic", deterministic)
    monkeypatch.setattr(
        scan,
        "_recommend",
        lambda database, current_scan_id, *args: recommendation_stages.append(current_scan_id),
    )
    progress: list[str] = []
    try:
        result = scan.run_scan(
            urls,
            config,
            authorized={"example.test"},
            output_dir=tmp_path / "output",
            mode="deterministic",
            progress=progress.append,
        )
        assert result.scan_id == scan_id
        assert (
            conn.execute("SELECT status FROM scans WHERE id = ?", (scan_id,)).fetchone()[0]
            == "completed"
        )
        assert (
            conn.execute(
                "SELECT result FROM check_results WHERE page_id = ?", (page_id,)
            ).fetchone()[0]
            == "PASS"
        )
        after = [dict(row) for row in conn.execute("SELECT * FROM scan_check_results ORDER BY id")]
        assert after == before
        assert [row["id"] for row in repo.get_findings_for_scan(conn, scan_id)] == prior_ids
        assert recommendation_stages == [scan_id]
        assert any("comparison inputs unavailable" in message for message in progress)
        assert any("comparisons were not refreshed" in message for message in progress)
    finally:
        conn.close()
