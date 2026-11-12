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


class FindingStatus(StrEnum):
    """Disposition of an observation, independent of its proposed fix."""

    OPEN = "OPEN"
    CONFIRMED = "CONFIRMED"
    FALSE_POSITIVE = "FALSE_POSITIVE"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    RESOLVED = "RESOLVED"


class RemediationStatus(StrEnum):
    """Source implementation progress; browser previews do not advance this state."""

    NOT_STARTED = "NOT_STARTED"
    SUGGESTED = "SUGGESTED"
    IN_PROGRESS = "IN_PROGRESS"
    IMPLEMENTED = "IMPLEMENTED"
    VERIFIED = "VERIFIED"


class VerificationStatus(StrEnum):
    """Result of a fresh verification of an explicitly implemented change."""

    NOT_VERIFIED = "NOT_VERIFIED"
    PENDING = "PENDING"
    PASSED = "PASSED"
    FAILED = "FAILED"
    MANUAL_REVIEW_REQUIRED = "MANUAL_REVIEW_REQUIRED"


class ManualObservationStatus(StrEnum):
    """Human audit register states; FIXED requires new verification evidence."""

    OPEN = "OPEN"
    IN_PROGRESS = "IN_PROGRESS"
    FIXED = "FIXED"
    PARTIALLY_FIXED = "PARTIALLY_FIXED"
    NOT_FIXED = "NOT_FIXED"
    NOT_VERIFIED = "NOT_VERIFIED"
    NOT_APPLICABLE = "NOT_APPLICABLE"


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
