"""Decision, finding grouping, and automated coverage engine."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime

from ..ai.schemas import AIDecision
from ..db import repo
from .fingerprint import finding_fingerprint
from .severity import SeverityWeights, calculate_severity


@dataclass(frozen=True)
class DecisionInput:
    """Inputs needed to resolve one deterministic or AI-assisted check."""

    rule_id: str
    criterion: str
    applicable: bool
    deterministic_result: str | None = None
    ai_decision: AIDecision | None = None
    evidence_refs_valid: bool = True
    component_id: str = ""
    template_id: str = ""
    selector: str = ""
    title: str = ""
    description: str = ""
    recommendation: str = ""
    wcag_level: str = "AA"
    user_impact: str = "degrades"
    critical_journey: bool = False
    disability_groups: int = 1


@dataclass(frozen=True)
class ResolvedDecision:
    """Decision-table result with optional finding metadata."""

    result: str
    confidence: float | None
    reason: str


def resolve_decision(item: DecisionInput, confidence_threshold: float = 0.85) -> ResolvedDecision:
    """Apply the section 13.1 decision table."""
    if not item.applicable:
        return ResolvedDecision("NOT_APPLICABLE", None, "Rule does not apply.")
    hard = (item.deterministic_result or "").upper()
    if hard == "FAIL":
        return ResolvedDecision("FAIL", 1.0, "Deterministic check failed.")
    if hard == "PASS":
        return ResolvedDecision("PASS", 1.0, "Deterministic check passed.")
    if item.ai_decision is None:
        return ResolvedDecision("INCONCLUSIVE", None, "No deterministic or AI decision.")
    ai = item.ai_decision
    if not item.evidence_refs_valid:
        return ResolvedDecision(
            "INCONCLUSIVE", ai.confidence, "Evidence references do not resolve."
        )
    if ai.criterion != item.criterion:
        return ResolvedDecision("INCONCLUSIVE", ai.confidence, "AI criterion does not match.")
    if ai.confidence < confidence_threshold:
        return ResolvedDecision("INCONCLUSIVE", ai.confidence, "AI confidence is below threshold.")
    return ResolvedDecision(ai.decision, ai.confidence, ai.reason)


class DecisionEngine:
    """Persist resolved decisions and deduplicate findings across pages."""

    def __init__(
        self,
        conn: sqlite3.Connection,
        *,
        year: int | None = None,
        confidence_threshold: float = 0.85,
        severity_weights: SeverityWeights | None = None,
    ) -> None:
        self.conn = conn
        self.year = year or datetime.now().year
        self.confidence_threshold = confidence_threshold
        self.severity_weights = severity_weights or SeverityWeights()

    def evaluate(self, page_id: int, item: DecisionInput) -> ResolvedDecision:
        """Resolve and persist one check result, grouping repeated failures."""
        resolved = resolve_decision(item, self.confidence_threshold)
        check_id = repo.add_check_result(
            self.conn,
            page_id,
            item.rule_id,
            resolved.result,
            resolved.confidence,
            json.dumps({"reason": resolved.reason}),
            item.criterion,
        )
        if resolved.result != "FAIL":
            return resolved

        group_id = item.template_id or item.component_id
        fingerprint = finding_fingerprint(item.rule_id, item.selector, group_id)
        existing = self.conn.execute(
            "SELECT id, public_id, occurrence_count FROM findings WHERE fingerprint = ?",
            (fingerprint,),
        ).fetchone()
        if existing:
            self.conn.execute(
                "UPDATE findings SET occurrence_count = occurrence_count + 1 WHERE id = ?",
                (existing["id"],),
            )
            self.conn.commit()
            return resolved

        severity, _score = calculate_severity(
            wcag_level=item.wcag_level,
            user_impact=item.user_impact,
            critical_journey=item.critical_journey,
            occurrences=1,
            disability_groups=item.disability_groups,
            weights=self.severity_weights,
        )
        public_id = f"A11Y-{self.year:04d}-{self._next_number():06d}"
        repo.add_finding(
            self.conn,
            fingerprint=fingerprint,
            public_id=public_id,
            component_id=item.component_id or None,
            template_id=item.template_id or None,
            title=item.title or item.rule_id,
            check_result_id=check_id,
            severity=severity,
            description=item.description,
            recommendation=item.recommendation,
            wcag_criterion=item.criterion,
        )
        return resolved

    def _next_number(self) -> int:
        """Return the next public finding sequence number for this scan database."""
        row = self.conn.execute(
            "SELECT COUNT(*) AS count FROM findings WHERE public_id LIKE ?",
            (f"A11Y-{self.year:04d}-%",),
        ).fetchone()
        return int(row["count"]) + 1

    def metrics(self, scan_id: int) -> dict[str, float | int]:
        """Compute section 13.4 automated pass rate and coverage."""
        rows = self.conn.execute(
            """
            SELECT cr.result, cr.rule_id, cr.criterion, p.scan_id, f.wcag_criterion
            FROM check_results cr
            JOIN pages p ON p.id = cr.page_id
            LEFT JOIN findings f ON f.check_result_id = cr.id
            WHERE p.scan_id = ?
            """,
            (scan_id,),
        ).fetchall()
        pass_count = sum(row["result"] == "PASS" for row in rows)
        fail_count = sum(row["result"] == "FAIL" for row in rows)
        executed_criteria = {
            row["criterion"] or row["wcag_criterion"] or row["rule_id"]
            for row in rows
            if row["result"] in {"PASS", "FAIL", "INCONCLUSIVE"}
        }
        target_criteria = self._target_criteria(scan_id)
        return {
            "automated_pass_rate": (
                pass_count / (pass_count + fail_count)
                if pass_count + fail_count
                else 0.0
            ),
            "automated_coverage": (
                len(executed_criteria & target_criteria) / len(target_criteria)
                if target_criteria
                else 0.0
            ),
            "pass_count": pass_count,
            "fail_count": fail_count,
            "inconclusive_count": sum(row["result"] == "INCONCLUSIVE" for row in rows),
            "not_applicable_count": sum(
                row["result"] == "NOT_APPLICABLE" for row in rows
            ),
        }

    def _target_criteria(self, scan_id: int) -> set[str]:
        """Read target criteria from scan configuration, defaulting to executed criteria."""
        row = self.conn.execute("SELECT config_json FROM scans WHERE id = ?", (scan_id,)).fetchone()
        if row and row["config_json"]:
            config = json.loads(row["config_json"])
            criteria = config.get("target_criteria")
            if criteria:
                return set(criteria)
        return {
            row["criterion"] or row["wcag_criterion"] or row["rule_id"]
            for row in self.conn.execute(
                """
                SELECT cr.rule_id, cr.criterion, f.wcag_criterion
                FROM check_results cr
                JOIN pages p ON p.id = cr.page_id
                LEFT JOIN findings f ON f.check_result_id = cr.id
                WHERE p.scan_id = ?
                """,
                (scan_id,),
            ).fetchall()
        }
