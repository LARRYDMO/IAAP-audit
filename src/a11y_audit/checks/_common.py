"""Shared result and evidence persistence for deterministic checks."""

import json
import sqlite3
from typing import Any

from ..db import repo

RESULT_STATES = {"PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE"}


def persist_result(
    conn: sqlite3.Connection | None,
    page_id: int | None,
    *,
    rule_id: str,
    result: str,
    detail: dict[str, Any],
    selector: str = "",
    criterion: str | None = None,
) -> dict[str, Any]:
    """Validate, persist, and return one standard check result."""
    if result not in RESULT_STATES:
        raise ValueError(f"Invalid check result state: {result}")
    output: dict[str, Any] = {
        "rule_id": rule_id,
        "result": result,
        "selector": selector,
        "criterion": criterion,
        "detail": detail,
        "evidence_ids": [],
    }
    if conn is None or page_id is None:
        return output

    check_id = repo.add_check_result(
        conn,
        page_id,
        rule_id,
        result,
        confidence=1.0 if result in {"PASS", "FAIL", "NOT_APPLICABLE"} else None,
        detail=json.dumps(detail, sort_keys=True),
        criterion=criterion,
    )
    output["check_result_id"] = check_id
    if result == "FAIL" or result == "INCONCLUSIVE":
        finding_id = repo.add_finding(
            conn,
            fingerprint=f"{rule_id}:{selector}",
            title=detail.get("title", rule_id),
            check_result_id=check_id,
            severity="high" if result == "FAIL" else "medium",
            description=detail.get("description"),
            recommendation=detail.get("recommendation"),
            wcag_criterion=criterion,
        )
        evidence_id = repo.add_evidence(
            conn,
            finding_id=finding_id,
            page_id=page_id,
            evidence_type="check_detail",
            content=json.dumps(detail, sort_keys=True),
        )
        output["finding_id"] = finding_id
        output["evidence_ids"] = [evidence_id]
    return output
