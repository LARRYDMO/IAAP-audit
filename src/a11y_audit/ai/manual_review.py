"""Draft manual review notes for human accessibility auditors.

Produces structured observations, suspected problems, and step-by-step manual checks.
The AI NEVER decides pass/fail for manual review items; every draft is labeled
'AI-suggested, unverified' and requires human auditor confirmation.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import UTC, datetime
from typing import Any

from .call_wrapper import AICallWrapper
from .schemas import ManualReviewDraft

LOGGER = logging.getLogger(__name__)

MANUAL_REVIEW_PROMPT_TEMPLATE = """Criterion: {sc_number} {sc_title}
Evidence:
- Target HTML: {target_html}
- Accessible Name: {accessible_name}
- Surrounding Text: {surrounding_text}
- Additional Details: {extra_details}

Draft a review note for a human auditor. State what you observe, what looks
fine, what looks suspect, and the exact check the human should do. You are
NOT giving a pass/fail.

Return ONLY JSON matching the schema."""


def draft_manual_review_item(
    caller: AICallWrapper,
    sc_number: str,
    sc_title: str,
    evidence: dict[str, Any],
    crop_b64: str | None = None,
) -> ManualReviewDraft:
    """Draft an advisory review note and test steps for a human auditor."""
    user_text = MANUAL_REVIEW_PROMPT_TEMPLATE.format(
        sc_number=sc_number,
        sc_title=sc_title,
        target_html=evidence.get("html") or evidence.get("target_html") or "",
        accessible_name=evidence.get("accessible_name") or "",
        surrounding_text=evidence.get("surrounding_text") or "",
        extra_details=json.dumps(
            {k: v for k, v in evidence.items() if k not in {"html", "target_html"}},
            default=str,
        )[:300],
    )

    system_instruction = (
        "You are assisting a professional accessibility auditor. You draft objective observations "
        "and concrete manual test steps. You NEVER declare compliance or pass/fail."
    )

    call_res = caller.ask(
        system=system_instruction,
        user_text=user_text,
        image_b64=crop_b64,
        schema_cls=ManualReviewDraft,
        prompt_version="manual-review-v1",
        task_name="draft_manual_review",
    )
    return call_res.data


def log_human_decision(
    conn: sqlite3.Connection,
    review_id: str,
    decision: str,
    reviewer: str = "auditor",
    notes: str = "",
) -> None:
    """Persist human confirmation (ACCEPT / REJECT) of an AI-suggested review item."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS human_review_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_id TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('ACCEPT', 'REJECT', 'MODIFY')),
            reviewer TEXT NOT NULL,
            notes TEXT,
            decided_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO human_review_decisions (review_id, decision, reviewer, notes, decided_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            review_id,
            decision.upper(),
            reviewer,
            notes,
            datetime.now(UTC).isoformat(),
        ),
    )
    conn.commit()


def get_human_decisions(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Retrieve all human review decisions mapped by review_id."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS human_review_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            review_id TEXT NOT NULL,
            decision TEXT NOT NULL CHECK(decision IN ('ACCEPT', 'REJECT', 'MODIFY')),
            reviewer TEXT NOT NULL,
            notes TEXT,
            decided_at TEXT NOT NULL
        )
        """
    )
    rows = conn.execute(
        """
        SELECT review_id, decision, reviewer, notes, decided_at
        FROM human_review_decisions
        ORDER BY id ASC
        """
    ).fetchall()
    decisions: dict[str, dict[str, Any]] = {}
    for r in rows:
        decisions[str(r[0])] = {
            "review_id": str(r[0]),
            "decision": str(r[1]),
            "reviewer": str(r[2]),
            "notes": str(r[3] or ""),
            "decided_at": str(r[4]),
        }
    return decisions
