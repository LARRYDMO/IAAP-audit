"""Truthful finding verification and audit history across scans.

Implements the truthful state model:
- Detected: issue found during a scan.
- Suggested: remediation generated, not applied.
- Applied: an explicit remediation action was actually performed.
- Verification passed: subsequent scan rechecked issue; confirmed resolved.
- Verification failed: the issue remains.
- Verification inconclusive: the relevant page or check could not be completed.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from .status import VerificationState

LOGGER = logging.getLogger(__name__)


def evaluate_finding_verification(
    prior_finding: dict[str, Any],
    tested_pages: set[str],
    current_failures_by_key: dict[tuple[str, str], dict[str, Any]],
    current_check_errors_by_rule: dict[str, bool],
) -> tuple[str, str]:
    """Evaluate whether a prior finding passed, failed, or is inconclusive on rescan.

    Returns:
        (verification_status, details_message)
    """
    rule_id = str(prior_finding.get("rule_id") or "")
    selector = str(prior_finding.get("selector") or "")
    fingerprint = str(prior_finding.get("fingerprint") or "")
    url = str(prior_finding.get("url") or prior_finding.get("page_url") or "")

    # Check if page was tested
    if url and url not in tested_pages:
        return (
            VerificationState.VERIFICATION_INCONCLUSIVE.value,
            f"Page '{url}' was not re-crawled in subsequent scan.",
        )

    # Check if the check failed with an error
    if current_check_errors_by_rule.get(rule_id, False):
        return (
            VerificationState.VERIFICATION_INCONCLUSIVE.value,
            f"Check '{rule_id}' could not be completed due to execution error.",
        )

    # Check if the same issue still reproduces in current scan
    still_failing = (rule_id, fingerprint) in current_failures_by_key or (
        rule_id,
        selector,
    ) in current_failures_by_key

    if still_failing:
        return (
            VerificationState.VERIFICATION_FAILED.value,
            f"Issue '{rule_id}' on '{selector}' remains present in subsequent scan.",
        )

    # If the page and rule were tested and the issue is not present, it passed
    return (
        VerificationState.VERIFICATION_PASSED.value,
        f"Subsequent scan rechecked rule '{rule_id}' on '{selector}'; issue no longer reproduces.",
    )


def recheck_prior_scan_findings(
    conn: sqlite3.Connection,
    current_scan_id: int,
) -> dict[str, int]:
    """Compare current scan against the immediate prior scan for the same target domain(s).

    Preserves previous finding records and verification evidence for complete audit history.
    """
    # 1. Identify previous scan
    current_scan_row = conn.execute(
        "SELECT urls FROM scans WHERE id = ?", (current_scan_id,)
    ).fetchone()
    if not current_scan_row:
        return {"rechecked": 0, "passed": 0, "failed": 0, "inconclusive": 0}

    urls_val = current_scan_row[0]
    prior_scan_row = conn.execute(
        """
        SELECT id FROM scans
        WHERE id < ? AND (urls = ? OR urls IS NOT NULL)
        ORDER BY id DESC LIMIT 1
        """,
        (current_scan_id, urls_val),
    ).fetchone()

    if not prior_scan_row:
        return {"rechecked": 0, "passed": 0, "failed": 0, "inconclusive": 0}

    prior_scan_id = prior_scan_row[0]

    # 2. Gather tested pages in current scan
    current_pages = {
        row[0]
        for row in conn.execute(
            "SELECT url FROM pages WHERE scan_id = ?", (current_scan_id,)
        ).fetchall()
        if row[0]
    }

    # 3. Gather current failures
    current_failures_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    current_f_rows = conn.execute(
        """
        SELECT f.id, f.rule_id, f.fingerprint, f.selector
        FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND cr.result = 'FAIL'
        UNION ALL
        SELECT f.id, f.rule_id, f.fingerprint, f.selector
        FROM findings f
        JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
        WHERE scr.scan_id = ? AND scr.result = 'FAIL'
        """,
        (current_scan_id, current_scan_id),
    ).fetchall()
    for row in current_f_rows:
        current_failures_by_key[(row["rule_id"], row["fingerprint"])] = dict(row)
        if row["selector"]:
            current_failures_by_key[(row["rule_id"], row["selector"])] = dict(row)

    # 4. Check for errors in current scan
    err_rows = conn.execute(
        """
        SELECT DISTINCT cr.rule_id FROM check_results cr
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND cr.result = 'ERROR'
        """,
        (current_scan_id,),
    ).fetchall()
    errors_by_rule = {r[0]: True for r in err_rows if r[0]}

    # 5. Fetch open prior findings
    prior_findings = conn.execute(
        """
        SELECT f.id, f.rule_id, f.fingerprint, f.selector, f.status, f.recommendation,
               f.remediation_verification, p.url
        FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND f.status = 'OPEN'
        """,
        (prior_scan_id,),
    ).fetchall()

    stats = {"rechecked": 0, "passed": 0, "failed": 0, "inconclusive": 0}
    for pf in prior_findings:
        p_dict = dict(pf)
        status, details = evaluate_finding_verification(
            prior_finding=p_dict,
            tested_pages=current_pages,
            current_failures_by_key=current_failures_by_key,
            current_check_errors_by_rule=errors_by_rule,
        )

        stats["rechecked"] += 1
        if status == VerificationState.VERIFICATION_PASSED.value:
            stats["passed"] += 1
        elif status == VerificationState.VERIFICATION_FAILED.value:
            stats["failed"] += 1
        else:
            stats["inconclusive"] += 1

        existing_verif: dict[str, Any] = {}
        if p_dict.get("remediation_verification"):
            try:
                existing_verif = json.loads(p_dict["remediation_verification"])
            except Exception:
                existing_verif = {}

        existing_verif["verification_status"] = status
        existing_verif["details"] = details
        existing_verif["rechecked_in_scan_id"] = current_scan_id

        # Update prior finding with verification result
        conn.execute(
            """
            UPDATE findings
            SET remediation_verification = ?
            WHERE id = ?
            """,
            (json.dumps(existing_verif), p_dict["id"]),
        )

    conn.commit()
    return stats
