"""Tests for database setup and repository operations."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from a11y_audit.db import models, repo
from a11y_audit.db.models import get_connection, init_db


def test_init_db_creates_tables(tmp_path):
    """init_db creates all required tables."""
    db_path = tmp_path / "test.db"
    conn = init_db(db_path)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    expected = {
        "scans",
        "pages",
        "check_results",
        "scan_check_results",
        "findings",
        "evidence",
        "ai_runs",
    }
    assert expected.issubset(tables)
    conn.close()


def test_init_db_migrates_existing_database_with_data(tmp_path):
    """The scan-level table and finding link are added without losing old rows."""
    db_path = tmp_path / "legacy.db"
    conn = get_connection(db_path)
    conn.executescript(
        """
        CREATE TABLE scans (id INTEGER PRIMARY KEY, urls TEXT, config_json TEXT, output_dir TEXT);
        CREATE TABLE pages (id INTEGER PRIMARY KEY, scan_id INTEGER, url TEXT);
        CREATE TABLE check_results (id INTEGER PRIMARY KEY, page_id INTEGER, rule_id TEXT,
          result TEXT, confidence REAL, detail TEXT, criterion TEXT);
        CREATE TABLE findings (id INTEGER PRIMARY KEY, check_result_id INTEGER,
          fingerprint TEXT, title TEXT);
        INSERT INTO scans VALUES (1, '[]', '{}', 'out');
        INSERT INTO pages VALUES (1, 1, 'https://example.test');
        INSERT INTO check_results VALUES (1, 1, 'legacy', 'PASS', 1.0, '{}', '1.1.1');
        INSERT INTO findings VALUES (1, 1, 'legacy-fp', 'Legacy finding');
        """
    )
    conn.commit()
    conn.close()

    migrated = init_db(db_path)
    assert migrated.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 1
    assert (
        migrated.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name = 'scan_check_results'"
        ).fetchone()[0]
        == 1
    )
    assert migrated.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    migrated.close()


def test_schema_and_indexes_share_one_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Avoid implicit per-table commits when creating a database on disk."""
    path = tmp_path / "batch.db"
    with closing(get_connection(path)) as conn:
        trace: list[str] = []
        conn.set_trace_callback(trace.append)
        monkeypatch.setattr(models, "get_connection", lambda _: conn)
        assert init_db(path) is conn
        sql = [statement.strip().upper() for statement in trace]
        assert [s for s in sql if s.startswith(("BEGIN", "COMMIT", "ROLLBACK"))] == [
            "BEGIN IMMEDIATE;", "COMMIT",
        ]
        start, finish = sql.index("BEGIN IMMEDIATE;"), sql.index("COMMIT")
        assert all(start < i < finish for i, s in enumerate(sql) if s.startswith("CREATE"))
        assert not conn.in_transaction
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert "PRAGMA FOREIGN_KEYS = OFF" not in sql


@pytest.mark.parametrize("invalid", ["bad_result", "missing_parent"])
def test_failed_legacy_migration_rolls_back_all_tables_and_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, invalid: str,
) -> None:
    """A late migration failure must preserve the original schema and evidence links."""
    path = tmp_path / "legacy.db"
    conn = get_connection(path)
    conn.executescript("""
        CREATE TABLE scans (id INTEGER PRIMARY KEY, urls TEXT);
        CREATE TABLE pages (id INTEGER PRIMARY KEY, scan_id INTEGER, url TEXT);
        CREATE TABLE check_results (id INTEGER PRIMARY KEY, page_id INTEGER,
            rule_id TEXT, result TEXT);
        CREATE TABLE scan_check_results (id INTEGER PRIMARY KEY, scan_id INTEGER,
            rule_id TEXT, result TEXT);
        CREATE TABLE findings (id INTEGER PRIMARY KEY,
            check_result_id INTEGER REFERENCES check_results(id) ON DELETE SET NULL,
            fingerprint TEXT, title TEXT);
        INSERT INTO scans VALUES (1, '[]');
        INSERT INTO pages VALUES (1, 1, 'https://example.test');
        INSERT INTO check_results VALUES (3, 1, 'old-check', 'FAIL');
        INSERT INTO findings VALUES (4, 3, 'legacy', 'Old finding');
    """)
    conn.execute(
        "INSERT INTO scan_check_results VALUES (5, ?, 'old-scan-check', ?)",
        (1, "INVALID") if invalid == "bad_result" else (999, "PASS"),
    )
    conn.commit()
    original = list(conn.iterdump())
    monkeypatch.setattr(models, "get_connection", lambda _: conn)
    with pytest.raises(sqlite3.IntegrityError):
        init_db(path)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        conn.execute("SELECT 1")
    with closing(get_connection(path)) as reopened:
        assert list(reopened.iterdump()) == original


def test_page_execution_lookup_uses_type_and_page_index(tmp_path: Path) -> None:
    """The latest execution lookup skips accumulated screenshot payloads."""
    with closing(init_db(tmp_path / "ledger.db")) as conn:
        plan = conn.execute(
            "EXPLAIN QUERY PLAN SELECT content FROM evidence WHERE page_id=? "
            "AND evidence_type='page_execution' ORDER BY id DESC LIMIT 1",
            (1,),
        ).fetchall()
        assert any("idx_evidence_page_type" in row["detail"] for row in plan)
        assert not any("TEMP B-TREE" in row["detail"] for row in plan)


def test_create_scan_and_pages(tmp_path):
    """Creating a scan and pages persists them correctly."""
    conn = init_db(tmp_path / "test.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, "output")
    repo.create_page(conn, scan_id, "https://example.com")

    scan = repo.get_scan(conn, scan_id)
    assert scan is not None
    assert scan["status"] == "pending"

    pages = repo.get_pages_for_scan(conn, scan_id)
    assert len(pages) == 1
    assert pages[0]["url"] == "https://example.com"
    conn.close()


def test_add_check_result_and_finding(tmp_path):
    """Check results and findings can be added and linked."""
    conn = init_db(tmp_path / "test.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, "output")
    page_id = repo.create_page(conn, scan_id, "https://example.com")

    result_id = repo.add_check_result(conn, page_id, "axe-image-alt", "FAIL")
    repo.add_finding(
        conn,
        fingerprint="abc123",
        title="Image missing alt text",
        check_result_id=result_id,
        severity="critical",
        wcag_criterion="1.1.1",
    )

    findings = repo.get_findings_for_scan(conn, scan_id)
    assert len(findings) == 1
    assert findings[0]["title"] == "Image missing alt text"
    assert findings[0]["wcag_criterion"] == "1.1.1"
    conn.close()


def test_add_evidence(tmp_path):
    """Evidence can be stored with a finding link."""
    conn = init_db(tmp_path / "test.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, "output")
    page_id = repo.create_page(conn, scan_id, "https://example.com")
    result_id = repo.add_check_result(conn, page_id, "axe-image-alt", "FAIL")
    finding_id = repo.add_finding(
        conn, fingerprint="abc123", title="Test", check_result_id=result_id
    )

    ev_id = repo.add_evidence(
        conn,
        evidence_type="dom_snippet",
        finding_id=finding_id,
        page_id=page_id,
        content="<img src='photo.jpg'>",
    )
    assert ev_id > 0

    row = conn.execute("SELECT * FROM evidence WHERE id = ?", (ev_id,)).fetchone()
    assert row["content"] == "<img src='photo.jpg'>"
    assert row["finding_id"] == finding_id
    conn.close()


def test_scan_check_results_are_idempotently_replaced(tmp_path):
    """Recomputing scan-level checks does not accumulate duplicate executions."""
    conn = init_db(tmp_path / "test.db")
    scan_id = repo.create_scan(conn, ["https://example.com"], {}, "output")
    repo.add_scan_check_result(conn, scan_id, "consistent-help", "PASS", criterion="3.2.6")
    repo.replace_scan_check_results(conn, scan_id)
    repo.add_scan_check_result(conn, scan_id, "consistent-help", "PASS", criterion="3.2.6")
    rows = conn.execute(
        "SELECT rule_id FROM scan_check_results WHERE scan_id = ?", (scan_id,)
    ).fetchall()
    assert [row["rule_id"] for row in rows] == ["consistent-help"]
    conn.close()
