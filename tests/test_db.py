"""Tests for database setup and repository operations."""

from a11y_audit.db import repo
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
