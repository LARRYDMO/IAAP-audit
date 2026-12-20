"""SQLite schema definition and connection management."""

import json
import sqlite3
import threading
from collections.abc import Callable
from contextlib import nullcontext
from functools import wraps
from pathlib import Path
from time import perf_counter
from typing import Any, Concatenate, ParamSpec, TypeVar

_Params = ParamSpec("_Params")
_Result = TypeVar("_Result")


def serialized_write(
    operation: Callable[Concatenate[sqlite3.Connection, _Params], _Result],
) -> Callable[Concatenate[sqlite3.Connection, _Params], _Result]:
    """Keep a read/merge/write sequence indivisible across concurrent page checks."""
    @wraps(operation)
    def locked(conn: sqlite3.Connection, *args: _Params.args, **kwargs: _Params.kwargs) -> _Result:
        with getattr(conn, "statement_lock", nullcontext()):
            return operation(conn, *args, **kwargs)

    return locked


class _PageCursor(sqlite3.Cursor):
    """Exhaust a page query under the connection lock before another worker runs.

    SQLite's native mutex does not protect Python's prepared statement cache
    between execute() and fetchone(). Page queries return only page-local rows.
    """

    def execute(self, sql: str, parameters: Any = ()) -> "_PageCursor":
        super().execute(sql, parameters)
        if self.description is not None:
            self._rows = iter(super().fetchall())
        else:
            self._rows = iter(())
        return self

    def __next__(self) -> Any:
        return next(self._rows)

    def fetchone(self) -> Any:
        return next(self._rows, None)

    def fetchall(self) -> list[Any]:
        return list(self._rows)

    def fetchmany(self, size: int | None = None) -> list[Any]:
        from itertools import islice

        return list(islice(self._rows, self.arraysize if size is None else size))


class InstrumentedConnection(sqlite3.Connection):
    """SQLite connection that records time spent committing writes."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        super().__init__(*args, **kwargs)
        self.commit_seconds = 0.0
        self.defer_commits = False
        self.parallel_pages = False
        self.statement_lock = threading.RLock()
        self.document_lock = threading.Lock()

    def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
        """Keep statement preparation, execution and retrieval of lastrowid together.

        Parallel scans require SQLite's serialized mode. Each worker consumes its own
        cursors and the coordinator alone commits after all workers have drained.
        """
        if not self.parallel_pages:
            return super().execute(sql, parameters)
        with self.statement_lock:
            return self.cursor(factory=_PageCursor).execute(sql, parameters)

    def commit(self) -> None:
        """Commit the active transaction and accumulate its elapsed time."""
        if self.defer_commits:
            return
        started = perf_counter()
        try:
            super().commit()
        finally:
            self.commit_seconds += perf_counter() - started


SCHEMA = """
CREATE TABLE IF NOT EXISTS scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    status TEXT NOT NULL DEFAULT 'pending',
    urls TEXT NOT NULL,
    config_json TEXT,
    output_dir TEXT,
    runtime_seconds REAL
);

CREATE TABLE IF NOT EXISTS pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    title TEXT,
    template_id TEXT,
    crawled_at TEXT,
    render_quality TEXT,
    render_reasons TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    in_scope INTEGER DEFAULT 1,
    journeys TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    criterion TEXT,
    result TEXT NOT NULL CHECK (
        result IN (
            'PASS', 'FAIL', 'NOT_APPLICABLE', 'INCONCLUSIVE',
            'NEEDS_REVIEW', 'NOT_TESTED', 'ERROR', 'SKIPPED', 'AI_ERROR'
        )
    ),
    confidence REAL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS scan_check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    rule_id TEXT NOT NULL,
    criterion TEXT,
    result TEXT NOT NULL CHECK (
        result IN (
            'PASS', 'FAIL', 'NOT_APPLICABLE', 'INCONCLUSIVE',
            'NEEDS_REVIEW', 'NOT_TESTED', 'ERROR', 'SKIPPED', 'AI_ERROR'
        )
    ),
    confidence REAL,
    detail TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    public_id TEXT,
    occurrence_id TEXT,
    check_result_id INTEGER REFERENCES check_results(id) ON DELETE SET NULL,
    scan_check_result_id INTEGER REFERENCES scan_check_results(id) ON DELETE SET NULL,
    fingerprint TEXT NOT NULL,
    component_id TEXT,
    template_id TEXT,
    occurrence_count INTEGER NOT NULL DEFAULT 1,
    severity TEXT,
    priority TEXT,
    impact TEXT,
    status TEXT NOT NULL DEFAULT 'OPEN',
    finding_status TEXT NOT NULL DEFAULT 'OPEN',
    remediation_status TEXT NOT NULL DEFAULT 'NOT_STARTED',
    verification_status TEXT NOT NULL DEFAULT 'NOT_VERIFIED',
    lifecycle_updated_at TEXT,
    implementation_scan_floor INTEGER,
    rule_engine TEXT,
    rule_id TEXT,
    title TEXT NOT NULL,
    description TEXT,
    recommendation TEXT,
    wcag_criterion TEXT,
    selector TEXT,
    dom_snippet TEXT,
    expected_condition TEXT,
    observed_condition TEXT,
    reproduction_steps TEXT,
    remediation_verification TEXT,
    before_code TEXT,
    after_code TEXT,
    affected_urls TEXT,
    source TEXT DEFAULT 'heuristic',
    model_name TEXT,
    prompt_version TEXT,
    confidence REAL,
    cluster_key TEXT,
    quality_gate_passed INTEGER DEFAULT 1,
    triage_verdict TEXT,
    triage_confidence REAL,
    triage_reason TEXT,
    in_scope INTEGER DEFAULT 1,
    journeys TEXT DEFAULT '[]',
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

CREATE TABLE IF NOT EXISTS finding_lifecycle_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    previous_state TEXT,
    current_state TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_ids TEXT NOT NULL DEFAULT '[]',
    implementation_reference TEXT,
    verified_scan_id INTEGER REFERENCES scans(id) ON DELETE SET NULL,
    verification_check_ids TEXT NOT NULL DEFAULT '[]',
    verification_scan_check_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS finding_verification_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    outcome TEXT NOT NULL,
    details TEXT NOT NULL,
    check_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS finding_occurrences (
    id TEXT PRIMARY KEY,
    finding_id INTEGER NOT NULL REFERENCES findings(id) ON DELETE CASCADE,
    check_result_id INTEGER REFERENCES check_results(id) ON DELETE SET NULL,
    scan_check_result_id INTEGER REFERENCES scan_check_results(id) ON DELETE SET NULL,
    page_id INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    page_url TEXT NOT NULL DEFAULT '',
    selector TEXT NOT NULL DEFAULT '',
    html TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '{}',
    evidence_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS manual_observations (
    id TEXT PRIMARY KEY,
    scan_id INTEGER REFERENCES scans(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    url TEXT NOT NULL,
    wcag_criterion TEXT NOT NULL,
    evidence TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'OPEN' CHECK(status IN
        ('OPEN','IN_PROGRESS','FIXED','PARTIALLY_FIXED','NOT_FIXED','NOT_VERIFIED','NOT_APPLICABLE')),
    assigned_reviewer TEXT,
    remediation_notes TEXT NOT NULL DEFAULT '',
    verification_evidence TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_observation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    observation_id TEXT NOT NULL REFERENCES manual_observations(id) ON DELETE CASCADE,
    previous_state TEXT,
    current_state TEXT NOT NULL,
    actor TEXT NOT NULL,
    reason TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS schema_migrations (
    name TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS ai_decision_cache (
    cache_key TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    model_name TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS template_clusters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    template_id TEXT NOT NULL,
    path_pattern TEXT,
    cluster_size INTEGER NOT NULL DEFAULT 1,
    sampled_count INTEGER NOT NULL DEFAULT 1,
    urls TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS crawl_coverage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    discovered_count INTEGER NOT NULL DEFAULT 0,
    sampled_count INTEGER NOT NULL DEFAULT 0,
    skipped_template_count INTEGER NOT NULL DEFAULT 0,
    blocked_count INTEGER NOT NULL DEFAULT 0,
    blocked_urls TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS document_audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    page_id INTEGER REFERENCES pages(id) ON DELETE SET NULL,
    url TEXT NOT NULL,
    file_name TEXT,
    title TEXT,
    page_count INTEGER,
    file_size_bytes INTEGER,
    is_tagged INTEGER DEFAULT 0,
    has_struct_tree INTEGER DEFAULT 0,
    has_title INTEGER DEFAULT 0,
    display_doc_title INTEGER DEFAULT 0,
    catalog_lang TEXT,
    detected_lang TEXT,
    lang_match INTEGER DEFAULT 0,
    is_image_only INTEGER DEFAULT 0,
    has_alt_tags INTEGER DEFAULT 0,
    forms_have_tooltips INTEGER DEFAULT 1,
    has_bookmarks INTEGER DEFAULT 1,
    accessibility_permission INTEGER DEFAULT 1,
    raw_details TEXT,
    in_scope INTEGER DEFAULT 1,
    journeys TEXT DEFAULT '[]',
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

CREATE TABLE IF NOT EXISTS review_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL CHECK (target_type IN ('finding', 'review_task', 'criterion')),
    target_id TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (
        decision IN (
            'PENDING', 'CONFIRMED_FAIL', 'PASS', 'FALSE_POSITIVE', 'NOT_APPLICABLE', 'DEFERRED'
        )
    ),
    auditor_name TEXT NOT NULL DEFAULT '',
    auditor_certification_id TEXT NOT NULL DEFAULT '',
    auditor_notes TEXT NOT NULL DEFAULT '',
    evidence_attachments TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(scan_id, target_type, target_id)
);

CREATE TABLE IF NOT EXISTS branding_profiles (
    id TEXT PRIMARY KEY,
    organization_name TEXT NOT NULL,
    logo_file TEXT NOT NULL DEFAULT '',
    primary_hex_color TEXT NOT NULL DEFAULT '#0284c7',
    secondary_hex_color TEXT NOT NULL DEFAULT '#0f172a',
    footer_disclaimer_text TEXT NOT NULL DEFAULT '',
    contact_email TEXT NOT NULL DEFAULT '',
    auditor_signature_block TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def get_connection(db_path: str | Path) -> sqlite3.Connection:
    """Create a new database connection.

    Does not initialize the schema; call init_db for that.
    """
    conn = sqlite3.connect(str(db_path), factory=InstrumentedConnection, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _legacy_check_tables(conn: sqlite3.Connection) -> set[str]:
    """Identify result tables that need their old CHECK constraint replaced."""
    rows = conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' "
        "AND name IN ('check_results', 'scan_check_results')"
    )
    return {row["name"] for row in rows if "NEEDS_REVIEW" not in row["sql"]}


def init_db(db_path: str | Path) -> sqlite3.Connection:
    """Create or migrate the schema atomically and return a ready connection."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = get_connection(path)
    try:
        # Only replacement of legacy parent tables requires suppressing ON DELETE
        # actions. SQLite ignores foreign_keys changes inside a transaction.
        rebuilding = bool(_legacy_check_tables(conn))
        if rebuilding:
            conn.execute("PRAGMA foreign_keys = OFF")

        # executescript commits a pending transaction first. Start inside the
        # script so every CREATE, migration and index shares one durable commit.
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        legacy = _legacy_check_tables(conn)
        if legacy and conn.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise sqlite3.OperationalError("Cannot safely replace legacy check tables")
        _migrate_schema(conn, legacy)
        if rebuilding and conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise sqlite3.IntegrityError("Invalid foreign key after check table migration")
        conn.commit()
        if rebuilding:
            conn.execute("PRAGMA foreign_keys = ON")
        if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise sqlite3.OperationalError("Foreign key enforcement is unavailable")
        return conn
    except BaseException:
        try:
            conn.rollback()
        finally:
            conn.close()
        raise


def _migrate_schema(conn: sqlite3.Connection, legacy: set[str]) -> None:
    """Apply additive changes, rebuild legacy tables and create indexes."""
    page_columns = {row[1] for row in conn.execute("PRAGMA table_info(pages)")}
    if "render_quality" not in page_columns:
        conn.execute("ALTER TABLE pages ADD COLUMN render_quality TEXT")
    if "render_reasons" not in page_columns:
        conn.execute("ALTER TABLE pages ADD COLUMN render_reasons TEXT")
    if "in_scope" not in page_columns:
        conn.execute("ALTER TABLE pages ADD COLUMN in_scope INTEGER DEFAULT 1")
    if "journeys" not in page_columns:
        conn.execute("ALTER TABLE pages ADD COLUMN journeys TEXT DEFAULT '[]'")
    evidence_columns = {row[1] for row in conn.execute("PRAGMA table_info(evidence)")}
    if "sha256" not in evidence_columns:
        conn.execute("ALTER TABLE evidence ADD COLUMN sha256 TEXT")
    finding_columns = {row[1] for row in conn.execute("PRAGMA table_info(findings)")}
    for column, definition in (
        ("public_id", "TEXT"),
        ("component_id", "TEXT"),
        ("template_id", "TEXT"),
        ("occurrence_count", "INTEGER NOT NULL DEFAULT 1"),
        ("severity", "TEXT"),
        ("priority", "TEXT"),
        ("impact", "TEXT"),
        ("recommendation", "TEXT"),
        ("created_at", "TEXT"),
        ("status", "TEXT NOT NULL DEFAULT 'OPEN'"),
        ("rule_engine", "TEXT"),
        ("rule_id", "TEXT"),
        ("selector", "TEXT"),
        ("dom_snippet", "TEXT"),
        ("expected_condition", "TEXT"),
        ("observed_condition", "TEXT"),
        ("reproduction_steps", "TEXT"),
        ("remediation_verification", "TEXT"),
        ("before_code", "TEXT"),
        ("after_code", "TEXT"),
        ("affected_urls", "TEXT"),
        ("source", "TEXT DEFAULT 'heuristic'"),
        ("model_name", "TEXT"),
        ("prompt_version", "TEXT"),
        ("confidence", "REAL"),
        ("cluster_key", "TEXT"),
        ("quality_gate_passed", "INTEGER DEFAULT 1"),
        ("triage_verdict", "TEXT"),
        ("triage_confidence", "REAL"),
        ("triage_reason", "TEXT"),
        ("occurrence_id", "TEXT"),
        ("in_scope", "INTEGER DEFAULT 1"),
        ("journeys", "TEXT DEFAULT '[]'"),
    ):
        if column not in finding_columns:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {column} {definition}")
    if "scan_check_result_id" not in finding_columns:
        conn.execute(
            "ALTER TABLE findings ADD COLUMN scan_check_result_id INTEGER "
            "REFERENCES scan_check_results(id) ON DELETE SET NULL"
        )
    # Additive lifecycle migration: retain every legacy value and preview, and
    # never infer source implementation/repair from a successful browser preview.
    for column in (
        "finding_status",
        "remediation_status",
        "verification_status",
        "lifecycle_updated_at",
    ):
        if column not in finding_columns:
            conn.execute(f"ALTER TABLE findings ADD COLUMN {column} TEXT")
    if "implementation_scan_floor" not in finding_columns:
        conn.execute("ALTER TABLE findings ADD COLUMN implementation_scan_floor INTEGER")
    legacy_lifecycle_rows = conn.execute(
        "SELECT id, status, remediation_verification FROM findings WHERE finding_status IS NULL"
    ).fetchall()
    conn.execute(
        "UPDATE findings SET finding_status = CASE UPPER(status) "
        "WHEN 'OPEN' THEN 'OPEN' WHEN 'CONFIRMED' THEN 'CONFIRMED' "
        "WHEN 'FALSE_POSITIVE' THEN 'FALSE_POSITIVE' ELSE 'NEEDS_REVIEW' END "
        "WHERE finding_status IS NULL"
    )
    conn.execute(
        "UPDATE findings SET remediation_status = CASE "
        "WHEN TRIM(COALESCE(recommendation, '')) != '' THEN 'SUGGESTED' ELSE 'NOT_STARTED' END "
        "WHERE remediation_status IS NULL"
    )
    conn.execute(
        "UPDATE findings SET verification_status = 'NOT_VERIFIED' WHERE verification_status IS NULL"
    )
    conn.execute(
        "UPDATE findings SET lifecycle_updated_at = COALESCE(created_at, datetime('now')) "
        "WHERE lifecycle_updated_at IS NULL"
    )
    for legacy_row in legacy_lifecycle_rows:
        canonical_row = conn.execute(
            "SELECT finding_status, remediation_status, verification_status, lifecycle_updated_at "
            "FROM findings WHERE id = ?",
            (legacy_row["id"],),
        ).fetchone()
        conn.execute(
            "INSERT INTO finding_lifecycle_events "
            "(finding_id, previous_state, current_state, actor, reason) VALUES (?, ?, ?, ?, ?)",
            (
                legacy_row["id"],
                json.dumps(dict(legacy_row)),
                json.dumps(dict(canonical_row)),
                "migration",
                "Legacy lifecycle adapted without claiming source implementation or repair",
            ),
        )
    conn.execute("INSERT OR IGNORE INTO schema_migrations (name) VALUES ('finding_lifecycle_v1')")
    doc_columns = {row[1] for row in conn.execute("PRAGMA table_info(document_audits)")}
    if "in_scope" not in doc_columns:
        conn.execute("ALTER TABLE document_audits ADD COLUMN in_scope INTEGER DEFAULT 1")
    if "journeys" not in doc_columns:
        conn.execute("ALTER TABLE document_audits ADD COLUMN journeys TEXT DEFAULT '[]'")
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
    scan_columns = {row[1] for row in conn.execute("PRAGMA table_info(scans)")}
    if "runtime_seconds" not in scan_columns:
        conn.execute("ALTER TABLE scans ADD COLUMN runtime_seconds REAL")
    cache_columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_decision_cache)")}
    if "model_name" not in cache_columns:
        conn.execute("ALTER TABLE ai_decision_cache ADD COLUMN model_name TEXT")

    # Migrate older check_results / scan_check_results CHECK constraints
    if "check_results" in legacy:
        conn.execute(
            """
            CREATE TABLE check_results_migrated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                page_id INTEGER NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
                rule_id TEXT NOT NULL,
                criterion TEXT,
                result TEXT NOT NULL CHECK (
                    result IN (
                        'PASS', 'FAIL', 'NOT_APPLICABLE', 'INCONCLUSIVE',
                        'NEEDS_REVIEW', 'NOT_TESTED', 'ERROR', 'SKIPPED', 'AI_ERROR'
                    )
                ),
                confidence REAL,
                detail TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        cr_cols = [r[1] for r in conn.execute("PRAGMA table_info(check_results)").fetchall()]
        cr_col_str = ", ".join(cr_cols)
        conn.execute(
            f"INSERT INTO check_results_migrated ({cr_col_str}) "
            f"SELECT {cr_col_str} FROM check_results"
        )
        conn.execute("DROP TABLE check_results")
        conn.execute("ALTER TABLE check_results_migrated RENAME TO check_results")

    if "scan_check_results" in legacy:
        conn.execute(
            """
            CREATE TABLE scan_check_results_migrated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                scan_id INTEGER NOT NULL REFERENCES scans(id) ON DELETE CASCADE,
                rule_id TEXT NOT NULL,
                criterion TEXT,
                result TEXT NOT NULL CHECK (
                    result IN (
                        'PASS', 'FAIL', 'NOT_APPLICABLE', 'INCONCLUSIVE',
                        'NEEDS_REVIEW', 'NOT_TESTED', 'ERROR', 'SKIPPED', 'AI_ERROR'
                    )
                ),
                confidence REAL,
                detail TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        scr_cols = [r[1] for r in conn.execute("PRAGMA table_info(scan_check_results)").fetchall()]
        scr_col_str = ", ".join(scr_cols)
        conn.execute(
            f"INSERT INTO scan_check_results_migrated ({scr_col_str}) "
            f"SELECT {scr_col_str} FROM scan_check_results"
        )
        conn.execute("DROP TABLE scan_check_results")
        conn.execute("ALTER TABLE scan_check_results_migrated RENAME TO scan_check_results")

    for index_sql in (
        "CREATE INDEX IF NOT EXISTS idx_pages_scan_id ON pages(scan_id)",
        "CREATE INDEX IF NOT EXISTS idx_check_results_page_id ON check_results(page_id)",
        "CREATE INDEX IF NOT EXISTS idx_findings_cr_id ON findings(check_result_id)",
        "CREATE INDEX IF NOT EXISTS idx_findings_cluster ON findings(cluster_key)",
        "CREATE INDEX IF NOT EXISTS idx_findings_fingerprint ON findings(fingerprint)",
        "CREATE INDEX IF NOT EXISTS idx_findings_public_id ON findings(public_id COLLATE NOCASE)",
        "CREATE INDEX IF NOT EXISTS idx_findings_scr_id ON findings(scan_check_result_id)",
        "CREATE INDEX IF NOT EXISTS idx_evidence_finding_id ON evidence(finding_id)",
        "CREATE INDEX IF NOT EXISTS idx_evidence_page_id ON evidence(page_id)",
        # The capture ledger repeatedly reads the latest execution for one
        # page. Skip the intervening screenshots and scan rowids in reverse.
        "CREATE INDEX IF NOT EXISTS idx_evidence_page_type ON evidence(page_id, evidence_type)",
        "CREATE INDEX IF NOT EXISTS idx_fo_finding_id ON finding_occurrences(finding_id)",
        "CREATE INDEX IF NOT EXISTS idx_doc_audits_scan_id ON document_audits(scan_id)",
        "CREATE INDEX IF NOT EXISTS idx_review_dec_scan_id ON review_decisions(scan_id)",
        "CREATE INDEX IF NOT EXISTS idx_ai_runs_scan_id ON ai_runs(scan_id)",
    ):
        conn.execute(index_sql)
