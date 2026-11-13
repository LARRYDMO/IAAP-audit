"""Decision, finding grouping, and automated coverage engine."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..ai.schemas import AIDecision
from ..db import repo
from .fingerprint import finding_fingerprint
from .occurrences import observed_occurrence_summary, record_finding_occurrences
from .severity import SeverityWeights, calculate_remediation_priority, calculate_severity
from .status import OutcomeStatusStr, normalize_status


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

    result: OutcomeStatusStr
    confidence: float | None
    reason: str


def resolve_decision(item: DecisionInput, confidence_threshold: float = 0.85) -> ResolvedDecision:
    """Apply the section 13.1 decision table using controlled outcome statuses."""
    if not item.applicable:
        return ResolvedDecision(OutcomeStatusStr("NOT_APPLICABLE"), None, "Rule does not apply.")
    hard = (item.deterministic_result or "").upper()
    if hard == "FAIL":
        return ResolvedDecision(OutcomeStatusStr("FAIL"), 1.0, "Deterministic check failed.")
    if hard == "PASS":
        return ResolvedDecision(OutcomeStatusStr("PASS"), 1.0, "Deterministic check passed.")
    if hard == "ERROR":
        return ResolvedDecision(
            OutcomeStatusStr("ERROR"), None, "Check encountered execution error."
        )
    if hard == "SKIPPED":
        return ResolvedDecision(OutcomeStatusStr("SKIPPED"), None, "Check execution was skipped.")
    if hard in {"NEEDS_REVIEW", "INCONCLUSIVE"}:
        return ResolvedDecision(
            OutcomeStatusStr("NEEDS_REVIEW"), None, "Deterministic check requires human review."
        )
    if hard == "AI_ERROR":
        return ResolvedDecision(OutcomeStatusStr("AI_ERROR"), None, "AI execution error.")
    if item.ai_decision is None:
        return ResolvedDecision(
            OutcomeStatusStr("NEEDS_REVIEW"), None, "No deterministic or AI decision."
        )
    ai = item.ai_decision
    reason_lower = (ai.reason or "").lower()
    has_err = getattr(ai, "is_error", False)
    is_failed_call = "call failed" in reason_lower or "malformed" in reason_lower
    if ai.confidence == 0.0 or has_err or is_failed_call:
        return ResolvedDecision(
            OutcomeStatusStr("AI_ERROR"), 0.0, f"AI execution error: {ai.reason}"
        )
    if not item.evidence_refs_valid:
        return ResolvedDecision(
            OutcomeStatusStr("NEEDS_REVIEW"), ai.confidence, "Evidence references do not resolve."
        )
    if ai.criterion != item.criterion:
        return ResolvedDecision(
            OutcomeStatusStr("NEEDS_REVIEW"), ai.confidence, "AI criterion does not match."
        )
    if ai.confidence < confidence_threshold:
        return ResolvedDecision(
            OutcomeStatusStr("NEEDS_REVIEW"), ai.confidence, "AI confidence is below threshold."
        )
    return ResolvedDecision(normalize_status(ai.decision), ai.confidence, ai.reason)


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
            str(resolved.result),
            resolved.confidence,
            json.dumps({"reason": resolved.reason}),
            item.criterion,
        )
        if resolved.result != "FAIL":
            return resolved

        # Query page context
        page_row = self.conn.execute(
            "SELECT scan_id, url, template_id FROM pages WHERE id = ?", (page_id,)
        ).fetchone()
        scan_id = page_row["scan_id"] if page_row else None
        page_url = page_row["url"] if page_row else ""
        template_id = item.template_id or (page_row["template_id"] if page_row else "")
        group_id = item.component_id or template_id or ""

        fingerprint = finding_fingerprint(item.rule_id, item.selector, group_id)
        existing = None
        if scan_id is not None:
            existing = self.conn.execute(
                """
                SELECT f.id, f.public_id, f.occurrence_count, f.affected_urls, f.severity
                FROM findings f
                JOIN check_results cr ON cr.id = f.check_result_id
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ? AND f.fingerprint = ?
                LIMIT 1
                """,
                (scan_id, fingerprint),
            ).fetchone()

        if existing:
            record_finding_occurrences(
                self.conn,
                existing["id"],
                check_result_id=check_id,
                page_id=page_id,
                page_url=page_url,
                selector=item.selector,
                detail={"description": item.description, "recommendation": item.recommendation},
            )
            new_count, observed_urls = observed_occurrence_summary(self.conn, existing["id"])
            urls = []
            if existing["affected_urls"]:
                try:
                    urls = json.loads(existing["affected_urls"])
                except Exception:
                    urls = [existing["affected_urls"]]
            if page_url and page_url not in urls:
                urls.append(page_url)
            urls = observed_urls

            priority = calculate_remediation_priority(
                existing["severity"] or "UNKNOWN",
                occurrences=new_count,
                critical_journey=item.critical_journey,
                is_shared_component=bool(group_id),
            )
            self.conn.execute(
                "UPDATE findings SET occurrence_count = ?, affected_urls = ?, priority = ? "
                "WHERE id = ?",
                (new_count, json.dumps(urls), priority, existing["id"]),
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
        priority = calculate_remediation_priority(
            severity,
            occurrences=1,
            critical_journey=item.critical_journey,
            is_shared_component=bool(group_id),
        )
        from ..url_utils import sanitize_url

        clean_url = sanitize_url(page_url)
        public_id = f"A11Y-{self.year:04d}-{self._next_number():06d}"
        occurrence_id = f"OCC-{self._next_number():06d}"
        repo.add_finding(
            self.conn,
            fingerprint=fingerprint,
            public_id=public_id,
            occurrence_id=occurrence_id,
            component_id=item.component_id or None,
            template_id=template_id or None,
            title=item.title or item.rule_id,
            check_result_id=check_id,
            severity=severity,
            priority=priority,
            description=item.description,
            recommendation=item.recommendation,
            rule_id=item.rule_id,
            wcag_criterion=item.criterion,
            selector=item.selector,
            affected_urls=json.dumps([clean_url]) if clean_url else None,
        )
        return resolved

    def _next_number(self) -> int:
        """Return the next public finding sequence number for this scan database."""
        row = self.conn.execute(
            "SELECT COUNT(*) AS count FROM findings WHERE public_id LIKE ?",
            (f"A11Y-{self.year:04d}-%",),
        ).fetchone()
        return int(row["count"]) + 1

    def metrics(self, scan_id: int) -> dict[str, Any]:
        """Compute authoritative check, finding, and coverage metrics from stored outcomes."""
        rows = self.conn.execute(
            """
            SELECT cr.result, cr.rule_id, cr.criterion
            FROM check_results cr
            JOIN pages p ON p.id = cr.page_id
            WHERE p.scan_id = ?
            UNION ALL
            SELECT scr.result, scr.rule_id, scr.criterion
            FROM scan_check_results scr
            WHERE scr.scan_id = ?
            """,
            (scan_id, scan_id),
        ).fetchall()

        pass_count = sum(row["result"] == "PASS" for row in rows)
        fail_count = sum(row["result"] == "FAIL" for row in rows)
        needs_review_count = sum(row["result"] in {"NEEDS_REVIEW", "INCONCLUSIVE"} for row in rows)
        error_count = sum(row["result"] == "ERROR" for row in rows)
        skipped_count = sum(row["result"] == "SKIPPED" for row in rows)
        ai_error_count = sum(row["result"] == "AI_ERROR" for row in rows)
        not_applicable_count = sum(row["result"] == "NOT_APPLICABLE" for row in rows)
        not_tested_count = sum(row["result"] == "NOT_TESTED" for row in rows)

        evaluated_check_denominator = pass_count + fail_count + needs_review_count + error_count
        pass_rate = (
            pass_count / evaluated_check_denominator if evaluated_check_denominator > 0 else None
        )
        failure_rate = (
            fail_count / evaluated_check_denominator if evaluated_check_denominator > 0 else None
        )
        needs_review_rate = (
            needs_review_count / evaluated_check_denominator
            if evaluated_check_denominator > 0
            else None
        )
        error_rate = (
            error_count / evaluated_check_denominator if evaluated_check_denominator > 0 else 0.0
        )

        # Unique root-cause findings vs total element occurrences
        finding_rows = self.conn.execute(
            """
            SELECT f.id, f.occurrence_count
            FROM findings f
            LEFT JOIN check_results cr ON f.check_result_id = cr.id
            LEFT JOIN pages p ON cr.page_id = p.id
            LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
            WHERE p.scan_id = ? OR scr.scan_id = ?
            """,
            (scan_id, scan_id),
        ).fetchall()
        unique_findings_count = len(finding_rows)
        total_occurrences = sum(row["occurrence_count"] or 1 for row in finding_rows)

        executed_criteria = {
            row["criterion"] or row["rule_id"]
            for row in rows
            if row["result"] in {"PASS", "FAIL", "NEEDS_REVIEW", "INCONCLUSIVE"}
        }
        target_criteria = self._target_criteria(scan_id)

        # Backwards-compatible fields
        automated_pass_rate = (
            pass_count / (pass_count + fail_count) if pass_count + fail_count else 0.0
        )
        automated_coverage = (
            len(executed_criteria & target_criteria) / len(target_criteria)
            if target_criteria
            else 0.0
        )

        pass_rate_formula = (
            "PASS / (PASS + FAIL + NEEDS_REVIEW + ERROR)"
            if error_count > 0
            else "PASS / (PASS + FAIL + NEEDS_REVIEW)"
        )
        return {
            # New transparent metrics
            "pass_count": pass_count,
            "fail_count": fail_count,
            "needs_review_count": needs_review_count,
            "inconclusive_count": needs_review_count,
            "error_count": error_count,
            "ai_error_count": ai_error_count,
            "skipped_count": skipped_count,
            "not_applicable_count": not_applicable_count,
            "not_tested_count": not_tested_count,
            "evaluated_check_denominator": evaluated_check_denominator,
            "pass_rate": pass_rate,
            "failure_rate": failure_rate,
            "needs_review_rate": needs_review_rate,
            "error_rate": error_rate,
            "pass_rate_formula": pass_rate_formula,
            "unique_findings_count": unique_findings_count,
            "total_occurrences": total_occurrences,
            # Backwards-compatible keys
            "automated_pass_rate": automated_pass_rate,
            "automated_coverage": automated_coverage,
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
            row["criterion"] or row["rule_id"]
            for row in self.conn.execute(
                """
                SELECT cr.rule_id, cr.criterion
                FROM check_results cr
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ?
                UNION
                SELECT scr.rule_id, scr.criterion
                FROM scan_check_results scr
                WHERE scr.scan_id = ?
                """,
                (scan_id, scan_id),
            ).fetchall()
        }
