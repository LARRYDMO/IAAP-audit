"""Repository functions for database CRUD operations."""

import json
import sqlite3
from datetime import UTC, datetime
from typing import Any

from a11y_audit.decision.lifecycle import (
    get_finding_lifecycle,
    legacy_finding_status,
    validate_finding_lifecycle,
)


def create_scan(conn: sqlite3.Connection, urls: list[str], config: dict, output_dir: str) -> int:
    """Insert a new scan row and return its ID."""
    cursor = conn.execute(
        "INSERT INTO scans (urls, config_json, output_dir) VALUES (?, ?, ?)",
        (json.dumps(urls), json.dumps(config), output_dir),
    )
    conn.commit()
    return cursor.lastrowid


def create_page(
    conn: sqlite3.Connection,
    scan_id: int,
    url: str,
    render_quality: str | None = None,
    render_reasons: str | None = None,
    in_scope: bool = True,
    journeys: list[str] | str | None = None,
) -> int:
    """Insert a new page row and return its ID."""
    journeys_str = journeys if isinstance(journeys, str) else json.dumps(journeys or [])
    cursor = conn.execute(
        "INSERT INTO pages (scan_id, url, render_quality, render_reasons, in_scope, journeys) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (scan_id, url, render_quality, render_reasons, int(in_scope), journeys_str),
    )
    conn.commit()
    return cursor.lastrowid


def update_page_render_quality(
    conn: sqlite3.Connection,
    page_id: int,
    render_quality: str,
    render_reasons: str | None = None,
) -> None:
    """Update a page's render quality diagnosis and reasons."""
    conn.execute(
        "UPDATE pages SET render_quality = ?, render_reasons = ? WHERE id = ?",
        (render_quality, render_reasons, page_id),
    )
    conn.commit()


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
    try:
        cursor = conn.execute(
            "INSERT INTO check_results (page_id, rule_id, result, confidence, detail, criterion) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (page_id, rule_id, result, confidence, detail, criterion),
        )
    except sqlite3.IntegrityError:
        # Fallback for legacy DB tables with older CHECK constraints
        legacy_valid = {"PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE"}
        legacy_result = result if str(result).upper() in legacy_valid else "INCONCLUSIVE"
        cursor = conn.execute(
            "INSERT INTO check_results (page_id, rule_id, result, confidence, detail, criterion) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (page_id, rule_id, legacy_result, confidence, detail, criterion),
        )
    conn.commit()
    return cursor.lastrowid


def replace_scan_check_results(conn: sqlite3.Connection, scan_id: int) -> None:
    """Delete prior scan-level execution records and their linked findings."""
    conn.execute(
        "DELETE FROM findings WHERE scan_check_result_id IN "
        "(SELECT id FROM scan_check_results WHERE scan_id = ?)",
        (scan_id,),
    )
    conn.execute("DELETE FROM scan_check_results WHERE scan_id = ?", (scan_id,))
    conn.commit()


def add_scan_check_result(
    conn: sqlite3.Connection,
    scan_id: int,
    rule_id: str,
    result: str,
    confidence: float | None = None,
    detail: str | None = None,
    criterion: str | None = None,
) -> int:
    """Insert one scan-level execution record."""
    try:
        cursor = conn.execute(
            "INSERT INTO scan_check_results "
            "(scan_id, rule_id, result, confidence, detail, criterion) VALUES (?, ?, ?, ?, ?, ?)",
            (scan_id, rule_id, result, confidence, detail, criterion),
        )
    except sqlite3.IntegrityError:
        legacy_valid = {"PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE"}
        legacy_result = result if str(result).upper() in legacy_valid else "INCONCLUSIVE"
        cursor = conn.execute(
            "INSERT INTO scan_check_results "
            "(scan_id, rule_id, result, confidence, detail, criterion) VALUES (?, ?, ?, ?, ?, ?)",
            (scan_id, rule_id, legacy_result, confidence, detail, criterion),
        )
    conn.commit()
    return cursor.lastrowid


def add_finding(
    conn: sqlite3.Connection,
    fingerprint: str,
    title: str,
    check_result_id: int | None = None,
    scan_check_result_id: int | None = None,
    severity: str | None = None,
    description: str | None = None,
    recommendation: str | None = None,
    wcag_criterion: str | None = None,
    public_id: str | None = None,
    component_id: str | None = None,
    template_id: str | None = None,
    occurrence_count: int = 1,
    priority: str | None = None,
    impact: str | None = None,
    status: str = "OPEN",
    rule_engine: str | None = None,
    rule_id: str | None = None,
    selector: str | None = None,
    dom_snippet: str | None = None,
    expected_condition: str | None = None,
    observed_condition: str | None = None,
    reproduction_steps: str | None = None,
    remediation_verification: str | None = None,
    affected_urls: str | None = None,
    source: str = "heuristic",
    model_name: str | None = None,
    prompt_version: str | None = None,
    confidence: float | None = None,
    cluster_key: str | None = None,
    quality_gate_passed: int = 1,
    triage_verdict: str | None = None,
    triage_confidence: float | None = None,
    triage_reason: str | None = None,
    occurrence_id: str | None = None,
    in_scope: bool = True,
    journeys: list[str] | str | None = None,
    finding_status: str | None = None,
    remediation_status: str | None = None,
    verification_status: str = "NOT_VERIFIED",
    record_occurrence: bool = True,
) -> int:
    """Insert an observation with independent canonical lifecycle fields.

    ``status`` remains a compatibility input. New callers use ``finding_status``;
    implementation and repair must subsequently go through transition_finding.
    """
    journeys_str = journeys if isinstance(journeys, str) else json.dumps(journeys or [])
    lifecycle = get_finding_lifecycle(
        {
            "finding_status": finding_status or legacy_finding_status(status),
            "remediation_status": remediation_status,
            "verification_status": verification_status,
            "recommendation": recommendation,
            "lifecycle_updated_at": datetime.now(UTC).isoformat(),
        }
    )
    validate_finding_lifecycle(lifecycle)
    if lifecycle["remediation_status"] in {"IMPLEMENTED", "VERIFIED"}:
        raise ValueError("New findings cannot claim implementation without a lifecycle transition")
    cursor = conn.execute(
        "INSERT INTO findings "
        "(public_id, occurrence_id, check_result_id, fingerprint, component_id, template_id, "
        "scan_check_result_id, occurrence_count, severity, priority, impact, "
        "status, rule_engine, rule_id, title, description, recommendation, "
        "wcag_criterion, selector, dom_snippet, expected_condition, "
        "observed_condition, reproduction_steps, remediation_verification, "
        "affected_urls, source, model_name, prompt_version, confidence, "
        "cluster_key, quality_gate_passed, triage_verdict, triage_confidence, "
        "triage_reason, in_scope, journeys, finding_status, remediation_status, "
        "verification_status, lifecycle_updated_at) VALUES "
        f"({', '.join('?' for _ in range(40))})",
        (
            public_id,
            occurrence_id,
            check_result_id,
            fingerprint,
            component_id,
            template_id,
            scan_check_result_id,
            occurrence_count,
            severity,
            priority,
            impact,
            lifecycle["finding_status"] if finding_status else status,
            rule_engine,
            rule_id,
            title,
            description,
            recommendation,
            wcag_criterion,
            selector,
            dom_snippet,
            expected_condition,
            observed_condition,
            reproduction_steps,
            remediation_verification,
            affected_urls,
            source,
            model_name,
            prompt_version,
            confidence,
            cluster_key,
            quality_gate_passed,
            triage_verdict,
            triage_confidence,
            triage_reason,
            int(in_scope),
            journeys_str,
            lifecycle["finding_status"],
            lifecycle["remediation_status"],
            lifecycle["verification_status"],
            lifecycle["lifecycle_updated_at"],
        ),
    )
    conn.execute(
        "INSERT INTO finding_lifecycle_events "
        "(finding_id, current_state, actor, reason) VALUES (?, ?, ?, ?)",
        (cursor.lastrowid, json.dumps(lifecycle), source, "Finding recorded"),
    )
    from a11y_audit.decision.occurrences import record_finding_occurrences

    if record_occurrence:
        record_finding_occurrences(
            conn,
            cursor.lastrowid,
            check_result_id=check_result_id,
            scan_check_result_id=scan_check_result_id,
            selector=selector or "",
            html=dom_snippet or "",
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
        "scan_id",
        "page_id",
        "element_id",
        "check_result_id",
        "analyzer",
        "rule_id",
        "criterion",
        "model_name",
        "prompt_version",
        "raw_model_output",
        "parsed_decision",
        "original_decision",
        "original_confidence",
        "confidence",
        "final_state",
        "malformed",
        "retried",
        "evidence_rejected",
        "low_confidence",
        "cache_hit",
        "latency_seconds",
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
        LEFT JOIN check_results cr ON f.check_result_id = cr.id
        LEFT JOIN pages p ON cr.page_id = p.id
        LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
        WHERE p.scan_id = ? OR scr.scan_id = ?
        """,
        (scan_id, scan_id),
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
