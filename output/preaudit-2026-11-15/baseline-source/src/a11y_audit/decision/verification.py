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

from .lifecycle import get_finding_lifecycle, has_unique_live_target, transition_finding
from .status import VerificationState

LOGGER = logging.getLogger(__name__)


def evaluate_finding_verification(
    prior_finding: dict[str, Any],
    tested_pages: set[str],
    current_failures_by_key: dict[tuple[str, str], dict[str, Any]],
    current_check_errors_by_rule: dict[str, bool],
    *,
    current_successful_checks: set[tuple[str, str]] | None = None,
    current_successful_targets: set[tuple[str, str, str]] | None = None,
) -> tuple[str, str]:
    """Evaluate whether a prior finding passed, failed, or is inconclusive on rescan.

    Failure and error inputs must be scoped to the finding's page. A pass requires
    an explicit successful execution for that page and rule; absence is not proof.

    Returns:
        (verification_status, details_message)
    """
    rule_id = str(prior_finding.get("rule_id") or "")
    selector = str(prior_finding.get("selector") or "")
    fingerprint = str(prior_finding.get("fingerprint") or "")
    url = str(prior_finding.get("url") or prior_finding.get("page_url") or "")

    # Check if page was tested
    if not url or url not in tested_pages:
        return (
            VerificationState.VERIFICATION_INCONCLUSIVE.value,
            f"Page '{url}' was not re-crawled in subsequent scan.",
        )

    # Keep matches on the same page even if a caller supplies unfiltered rows.
    matching_failures = (
        current_failures_by_key.get((rule_id, fingerprint)),
        current_failures_by_key.get((rule_id, selector)),
    )
    still_failing = any(
        failure is not None and str(failure.get("url") or failure.get("page_url") or url) == url
        for failure in matching_failures
    )

    if still_failing:
        return (
            VerificationState.VERIFICATION_FAILED.value,
            f"Issue '{rule_id}' on '{selector}' remains present in subsequent scan.",
        )

    if current_check_errors_by_rule.get(rule_id, False):
        return (
            VerificationState.VERIFICATION_INCONCLUSIVE.value,
            f"Check '{rule_id}' could not be completed successfully on page '{url}'.",
        )

    if (
        (url, rule_id) not in (current_successful_checks or set())
        or (url, rule_id, selector) not in (current_successful_targets or set())
    ):
        return (
            VerificationState.VERIFICATION_INCONCLUSIVE.value,
            f"No successful execution of '{rule_id}' on the exact unique live target "
            f"'{selector}' was recorded for page '{url}'.",
        )

    # A successful execution on this page supports the absence of the prior defect.
    return (
        VerificationState.VERIFICATION_PASSED.value,
        f"Subsequent scan rechecked rule '{rule_id}' on '{selector}'; issue no longer reproduces.",
    )


def recheck_prior_scan_findings(
    conn: sqlite3.Connection,
    current_scan_id: int,
) -> dict[str, int]:
    """Compare current scan against the immediate prior scan with the same target URLs.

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
        WHERE id < ? AND urls = ?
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
    failures_by_page: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    current_f_rows = conn.execute(
        """
        SELECT f.id, COALESCE(NULLIF(f.rule_id, ''), cr.rule_id) AS rule_id,
               f.fingerprint, f.selector, p.url
        FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND cr.result = 'FAIL'
        """,
        (current_scan_id,),
    ).fetchall()
    for row in current_f_rows:
        page_failures = failures_by_page.setdefault(row["url"], {})
        page_failures[(row["rule_id"], row["fingerprint"])] = dict(row)
        if row["selector"]:
            page_failures[(row["rule_id"], row["selector"])] = dict(row)

    # 4. Require positive execution evidence on the same page and rule. Review,
    # skipped and error outcomes prevent a success claim even beside a PASS row.
    execution_rows = conn.execute(
        """
        SELECT cr.id, p.url, cr.rule_id, cr.result, cr.detail FROM check_results cr
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ?
        """,
        (current_scan_id,),
    ).fetchall()
    successful_checks: set[tuple[str, str]] = set()
    errors_by_page: dict[str, dict[str, bool]] = {}
    for row in execution_rows:
        result = str(row["result"]).upper()
        if result in {"PASS", "NOT_APPLICABLE"}:
            successful_checks.add((row["url"], row["rule_id"]))
        else:
            errors_by_page.setdefault(row["url"], {})[row["rule_id"]] = True

    # 5. Fetch open prior findings
    prior_findings = conn.execute(
        """
        SELECT f.*, COALESCE(NULLIF(f.rule_id, ''), cr.rule_id) AS verification_rule_id, p.url
        FROM findings f
        JOIN check_results cr ON f.check_result_id = cr.id
        JOIN pages p ON cr.page_id = p.id
        WHERE p.scan_id = ? AND f.finding_status NOT IN ('FALSE_POSITIVE', 'RESOLVED')
        """,
        (prior_scan_id,),
    ).fetchall()

    stats = {"rechecked": 0, "passed": 0, "failed": 0, "inconclusive": 0}
    for pf in prior_findings:
        p_dict = dict(pf)
        p_dict["rule_id"] = p_dict.pop("verification_rule_id")
        locations = [(p_dict['url'], p_dict.get('selector') or '', {})]
        for location in conn.execute(
            'SELECT COALESCE(p.url,o.page_url) AS url,o.selector,o.detail '
            'FROM finding_occurrences o LEFT JOIN pages p ON p.id=o.page_id '
            'WHERE o.finding_id=?', (p_dict['id'],)):
            try:
                original_detail = json.loads(location['detail'] or '{}')
            except (TypeError, ValueError):
                original_detail = {'selector_supported': False}
            locations.append((location['url'], location['selector'], original_detail))
        observations = []
        target_check_ids = []
        for url, selector, original_detail in locations:
            ids = [row['id'] for row in execution_rows
                   if row['url'] == url and row['rule_id'] == p_dict['rule_id']
                   and row['result'] == 'PASS' and has_unique_live_target(row['detail'], selector)]
            if (not isinstance(original_detail, dict)
                    or original_detail.get('selector_supported') is False
                    or (original_detail.get('target_path')
                        and original_detail['target_path'] != [selector])):
                ids = []
            target_check_ids.extend(ids)
            observations.append(evaluate_finding_verification(
                prior_finding={**p_dict, 'url': url, 'selector': selector},
                tested_pages=current_pages,
                current_failures_by_key=failures_by_page.get(url, {}),
                current_check_errors_by_rule=errors_by_page.get(url, {}),
                current_successful_checks=successful_checks,
                current_successful_targets={(url, p_dict['rule_id'], selector)} if ids else set(),
            ))
        outcomes = {outcome for outcome, _ in observations}
        status = (VerificationState.VERIFICATION_FAILED.value
                  if VerificationState.VERIFICATION_FAILED.value in outcomes
                  else VerificationState.VERIFICATION_INCONCLUSIVE.value
                  if VerificationState.VERIFICATION_INCONCLUSIVE.value in outcomes
                  else VerificationState.VERIFICATION_PASSED.value)
        details = ' '.join(dict.fromkeys(message for _, message in observations))
        target_check_ids = sorted(set(target_check_ids))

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
                parsed_verif = json.loads(p_dict["remediation_verification"])
                if isinstance(parsed_verif, dict):
                    existing_verif = parsed_verif
            except (TypeError, ValueError):
                existing_verif = {}

        existing_verif["verification_status"] = status
        existing_verif["details"] = details
        existing_verif["rechecked_in_scan_id"] = current_scan_id
        existing_verif['verification_scope'] = 'live_target_rescan'
        existing_verif['source_revision'] = None
        existing_verif['deployment_identifier'] = None
        check_ids = target_check_ids
        conn.execute(
            "INSERT INTO finding_verification_observations "
            "(finding_id, scan_id, outcome, details, check_ids) VALUES (?, ?, ?, ?, ?)",
            (p_dict["id"], current_scan_id, status, details, json.dumps(check_ids)),
        )
        # An observed disappearance is not proof that a suggested source change
        # was implemented. Promote only explicit implementations with fresh PASS
        # evidence; retain inconclusive/failed observations and original evidence.
        if get_finding_lifecycle(p_dict)["remediation_status"] == "IMPLEMENTED":
            canonical = {
                VerificationState.VERIFICATION_FAILED.value: "FAILED",
                VerificationState.VERIFICATION_INCONCLUSIVE.value: "MANUAL_REVIEW_REQUIRED",
            }.get(status, "PASSED" if check_ids else "MANUAL_REVIEW_REQUIRED")
            try:
                transition_finding(
                    conn,
                    p_dict["id"],
                    verification_status=canonical,
                    actor="scan_verification",
                    reason=details,
                    verified_scan_id=current_scan_id,
                    verification_check_ids=check_ids,
                    commit=False,
                )
            except ValueError as exc:
                # An old/running scan or mixed execution cannot verify repair.
                # Preserve the observed legacy outcome and record the limitation.
                LOGGER.info("Canonical verification was not established: %s", exc)
                transition_finding(
                    conn,
                    p_dict["id"],
                    verification_status="MANUAL_REVIEW_REQUIRED",
                    actor="scan_verification",
                    reason="Fresh successful verification was not established.",
                    verified_scan_id=current_scan_id,
                    commit=False,
                )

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
