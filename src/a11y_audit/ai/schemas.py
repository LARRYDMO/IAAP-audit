"""Strict schemas for structured AI accessibility decisions."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Decision = Literal["PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE"]
Severity = Literal["CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO"]


class Remediation(BaseModel):
    """Machine-readable remediation proposed by the model."""

    model_config = ConfigDict(extra="forbid")

    description: str
    code: str | None = None


class AIDecision(BaseModel):
    """Validated output for one contextual accessibility check."""

    model_config = ConfigDict(extra="forbid")

    decision: Decision
    confidence: float = Field(ge=0.0, le=1.0)
    criterion: str
    severity: Severity
    reason: str
    evidence_refs: list[str]
    evidence: list[str]
    remediation: Remediation

    def with_confidence_threshold(self, threshold: float) -> "AIDecision":
        """Return an inconclusive decision when confidence is below the threshold."""
        if self.confidence >= threshold or self.decision == "INCONCLUSIVE":
            return self
        return self.model_copy(update={"decision": "INCONCLUSIVE"})
