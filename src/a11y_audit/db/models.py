"""SQLite schema definition and connection management."""

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'pending',
    urls TEXT NOT NULL,
    config_json TEXT,
    output_dir TEXT
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    title TEXT,
    template_id TEXT,
    crawled_at TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
);

CREATE TABLE IF NOT EXISTS check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    criterion TEXT,
    result TEXT NOT NULL CHECK (result IN ('PASS', 'FAIL', 'NOT_APPLICABLE', 'INCONCLUSIVE')),
    confidence REAL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT,
    check_result_id INTEGER REFERENCES check_results(id) ON DELETE SET NULL,
    fingerprint TEXT NOT NULL,
    component_id TEXT,
    template_id TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    severity TEXT,
    title TEXT NOT NULL,
    description TEXT,
    recommendation TEXT,
    wcag_criterion TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id INTEGER REFERENCES findings(id) ON DELETE CASCADE,
    page_id INTEGER REFERENCES pages(id) ON DELETE CASCADE,
    evidence_type TEXT NOT NULL,
    content TEXT,
    file_path TEXT,
    sha256 TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ai_decision_cache (
    cache_key TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ai_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    page_id INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    element_id TEXT,
    check_result_id INTEGER REFERENCES check_results(id) ON DELETE SET NULL,
    analyzer TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    criterion TEXT,
    model_name TEXT,
    prompt_version TEXT,
    raw_model_output TEXT,
    parsed_decision TEXT,
    original_decision TEXT,
    original_confidence REAL,
    confidence REAL,
    final_state TEXT NOT NULL,
    malformed INTEGER NOT NULL DEFAULT 0,
    retried INTEGER NOT NULL DEFAULT 0,
    evidence_rejected INTEGER NOT NULL DEFAULT 0,
    low_confidence INTEGER NOT NULL DEFAULT 0,
    cache_hit INTEGER NOT NULL DEFAULT 0,
    latency_seconds REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS criterion_coverage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    criterion TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('TESTED_AUTOMATED', 'TESTED_PARTIAL', 'NEEDS_MANUAL_REVIEW')
    ),
    check_ids TEXT NOT NULL,
    evidence_ids TEXT NOT NULL,
    notes TEXT,
    UNIQUE(scan_id, criterion)
);
"""


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Create a new database connection.

    Does not initialize the schema; call init_db for that.
    """
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | Path) -> sqlite3.Connection:
    """Initialize the database: create parent dirs, apply schema, return connection."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection(path)
    conn.executescript(SCHEMA)
    evidence_columns = {
        row[1] for row in conn.execute("PRAGMA table_info(evidence)")
    }
    if "sha256" not in evidence_columns:
        conn.execute("ALTER TABLE evidence ADD COLUMN sha256 TEXT")
    finding_columns = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    for column, definition in (
        ("public_id", "TEXT"),
        ("component_id", "TEXT"),
        ("template_id", "TEXT"),
        ("occurrence_count", "INTEGER NOT NULL DEFAULT 1"),
    ):
        if column not in finding_columns:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {column} {definition}")
    check_columns = {row[1] for row in conn.execute("PRAGMA table_info(check_results)")}
    if "criterion" not in check_columns:
        conn.execute("ALTER TABLE check_results ADD COLUMN criterion TEXT")
    page_columns = {row[1] for row in conn.execute("PRAGMA table_info(pages)")}
    if "template_id" not in page_columns:
        conn.execute("ALTER TABLE pages ADD COLUMN template_id TEXT")
    ai_run_columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_runs)")}
    for column, definition in (
        ("original_decision", "TEXT"),
        ("original_confidence", "REAL"),
    ):
        if column not in ai_run_columns:
            conn.execute(f"ALTER TABLE ai_runs ADD COLUMN {column} {definition}")
    conn.commit()
    return conn
