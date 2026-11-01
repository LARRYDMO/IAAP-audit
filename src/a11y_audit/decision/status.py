"""Controlled outcome statuses for checks, decision engine, and reporting."""

from enum import StrEnum


class OutcomeStatusStr(str):
    """String subclass that treats NEEDS_REVIEW and INCONCLUSIVE as equivalent for comparison."""

    def __eq__(self, other: object) -> bool:
        if isinstance(other, (str, OutcomeStatusStr)):
            s_self = str(self).upper()
            s_other = str(other).upper()
            if s_self in {"NEEDS_REVIEW", "INCONCLUSIVE"} and s_other in {
                "NEEDS_REVIEW",
                "INCONCLUSIVE",
            }:
                return True
            return s_self == s_other
        return super().__eq__(other)

    def __hash__(self) -> int:
        # Hash canonically to NEEDS_REVIEW if inconclusive
        if str(self).upper() in {"NEEDS_REVIEW", "INCONCLUSIVE"}:
            return hash("NEEDS_REVIEW")
        return super().__hash__()


class OutcomeStatus(StrEnum):
    """Controlled outcome statuses per IAAP / WCAG audit specification."""

    FAIL = "FAIL"
    PASS = "PASS"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NOT_TESTED = "NOT_TESTED"
    NOT_APPLICABLE = "NOT_APPLICABLE"
    ERROR = "ERROR"
    SKIPPED = "SKIPPED"
    AI_ERROR = "AI_ERROR"


class RemediationState(StrEnum):
    """Truthful lifecycle state of finding remediation."""

    DETECTED = "Detected"
    SUGGESTED = "Suggested"
    APPLIED = "Applied"


class VerificationState(StrEnum):
    """Truthful verification outcome when rechecked."""

    UNVERIFIED = "Unverified"
    VERIFICATION_PASSED = "Verification passed"
    VERIFICATION_FAILED = "Verification failed"
    VERIFICATION_INCONCLUSIVE = "Verification inconclusive"


# Set of canonical valid status strings
VALID_OUTCOME_STATUSES = frozenset(
    {
        OutcomeStatus.FAIL.value,
        OutcomeStatus.PASS.value,
        OutcomeStatus.NEEDS_REVIEW.value,
        OutcomeStatus.NOT_TESTED.value,
        OutcomeStatus.NOT_APPLICABLE.value,
        OutcomeStatus.ERROR.value,
        OutcomeStatus.SKIPPED.value,
        OutcomeStatus.AI_ERROR.value,
        "INCONCLUSIVE",  # Accepted for legacy data compatibility
    }
)


def normalize_status(status: str | None) -> OutcomeStatusStr:
    """Normalize a status value, translating legacy 'INCONCLUSIVE' to 'NEEDS_REVIEW'.

    Raises ValueError if status is not recognized.
    """
    raw = (status or "").strip().upper()
    if raw in {"INCONCLUSIVE", "NEEDS_REVIEW"}:
        return OutcomeStatusStr(OutcomeStatus.NEEDS_REVIEW.value)
    if raw in VALID_OUTCOME_STATUSES:
        return OutcomeStatusStr(raw)
    raise ValueError(
        f"Invalid outcome status: {status!r}. Must be one of {sorted(VALID_OUTCOME_STATUSES)}"
    )
