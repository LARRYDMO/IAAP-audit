"""Repository functions for database CRUD operations."""

import json
import sqlite3
from typing import Any


def create_scan(conn: sqlite3.Connection, urls: list[str], config: dict, output_dir: str) -> int:
    """Insert a new scan row and return its ID."""
    cursor = conn.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(urls), json.dumps(config), output_dir),
    )
    conn.commit()
    return cursor.lastrowid


def create_page(conn: sqlite3.Connection, scan_id: int, url: str) -> int:
    """Insert a new page row and return its ID."""
    cursor = conn.execute("INSERT INTO pages (scan_id, url) VALUES (?, ?)", (scan_id, url))
    conn.commit()
    return cursor.lastrowid


def add_check_result(
    conn: sqlite3.Connection,
    page_id: int,
    rule_id: str,
    result: str,
    confidence: float | None = None,
    detail: str | None = None,
    criterion: str | None = None,
) -> int:
    """Insert a check result and return its ID."""
    cursor = conn.execute(
        "INSERT INTO check_results (page_id, rule_id, result, confidence, detail, criterion) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (page_id, rule_id, result, confidence, detail, criterion),
    )
    conn.commit()
    return cursor.lastrowid


def add_finding(
    conn: sqlite3.Connection,
    fingerprint: str,
    title: str,
    check_result_id: int | None = None,
    severity: str | None = None,
    description: str | None = None,
    recommendation: str | None = None,
    wcag_criterion: str | None = None,
    public_id: str | None = None,
    component_id: str | None = None,
    template_id: str | None = None,
    occurrence_count: int = 1,
) -> int:
    """Insert a finding and return its ID."""
    cursor = conn.execute(
        "INSERT INTO findings "
        "(public_id, check_result_id, fingerprint, component_id, template_id, "
        "occurrence_count, severity, title, description, recommendation, wcag_criterion) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            public_id, check_result_id, fingerprint, component_id, template_id,
            occurrence_count, severity, title, description, recommendation, wcag_criterion,
        ),
    )
    conn.commit()
    return cursor.lastrowid


def add_evidence(
    conn: sqlite3.Connection,
    evidence_type: str,
    finding_id: int | None = None,
    page_id: int | None = None,
    content: str | None = None,
    file_path: str | None = None,
    sha256: str | None = None,
) -> int:
    """Insert an evidence row and return its ID."""
    cursor = conn.execute(
        "INSERT INTO evidence "
        "(finding_id, page_id, evidence_type, content, file_path, sha256) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (finding_id, page_id, evidence_type, content, file_path, sha256),
    )
    conn.commit()
    return cursor.lastrowid


def add_ai_run(conn: sqlite3.Connection, values: dict[str, Any]) -> int:
    """Persist one AI evaluation record separately from check results."""
    columns = (
        "scan_id", "page_id", "element_id", "check_result_id", "analyzer", "rule_id",
        "criterion", "model_name", "prompt_version", "raw_model_output", "parsed_decision",
        "original_decision", "original_confidence", "confidence", "final_state",
        "malformed", "retried", "evidence_rejected",
        "low_confidence", "cache_hit", "latency_seconds",
    )
    placeholders = ", ".join("?" for _ in columns)
    cursor = conn.execute(
        f"INSERT INTO ai_runs ({', '.join(columns)}) VALUES ({placeholders})",
        tuple(values.get(column) for column in columns),
    )
    conn.commit()
    return cursor.lastrowid


def get_scan(conn: sqlite3.Connection, scan_id: int) -> sqlite3.Row | None:
    """Retrieve a scan by ID."""
    return conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()


def get_pages_for_scan(conn: sqlite3.Connection, scan_id: int) -> list[sqlite3.Row]:
    """Retrieve all pages belonging to a scan."""
    return conn.execute("SELECT * FROM pages WHERE scan_id = ?", (scan_id,)).fetchall()


def get_findings_for_scan(conn: sqlite3.Connection, scan_id: int) -> list[sqlite3.Row]:
    """Retrieve all findings for a given scan via page -> check_result -> finding join."""
    return conn.execute(
        """
        SELECT f.* FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ?
        """,
        (scan_id,),
    ).fetchall()


def replace_criterion_coverage(
    conn: sqlite3.Connection,
    scan_id: int,
    rows: list[dict[str, Any]],
) -> None:
    """Persist the complete per-scan criterion coverage matrix."""
    conn.execute("DELETE FROM criterion_coverage WHERE scan_id = ?", (scan_id,))
    for row in rows:
        conn.execute(
            """
            INSERT INTO criterion_coverage
              (scan_id, criterion, status, check_ids, evidence_ids, notes)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                scan_id,
                row["criterion"],
                row["status"],
                json.dumps(row.get("check_ids", [])),
                json.dumps(row.get("evidence_ids", [])),
                row.get("notes", ""),
            ),
        )
    conn.commit()
