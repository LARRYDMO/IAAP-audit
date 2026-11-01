"""Strict schemas for structured AI accessibility decisions, triage, fixes, and reviews."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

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


class ComputedProperties(BaseModel):
    """Computed styles, layout context, and accessibility tree data for an element."""

    model_config = ConfigDict(extra="ignore")

    accessible_name: str = ""
    role: str = ""
    text_decoration: str = "none"
    color: str = ""
    parent_text_color: str = ""
    in_nav: bool = False
    in_footer: bool = False
    in_text_block: bool = False
    in_card: bool = False
    parent_link_button_name: str = ""
    src_filename: str = ""
    is_inside_text_block: bool = False
    is_inside_nav_or_footer: bool = False
    landmark_context: str = "none"
    contrast_ratio: float | None = None

    @model_validator(mode="after")
    def sync_context_flags(self) -> "ComputedProperties":
        """Keep context flags and legacy properties synchronized."""
        if self.is_inside_text_block and not self.in_text_block:
            self.in_text_block = True
        elif self.in_text_block and not self.is_inside_text_block:
            self.is_inside_text_block = True

        if self.is_inside_nav_or_footer and not (self.in_nav or self.in_footer):
            self.in_nav = True
        elif (self.in_nav or self.in_footer) and not self.is_inside_nav_or_footer:
            self.is_inside_nav_or_footer = True
        return self


class EvidencePacket(BaseModel):
    """Complete evidence packet constructed for one finding."""

    model_config = ConfigDict(extra="ignore")

    finding_id: str
    wcag: str
    rule: str
    page_url: str
    target_html: str
    ancestor_chain: list[str] = Field(default_factory=list)
    surrounding_text: str = ""
    computed: ComputedProperties = Field(default_factory=ComputedProperties)
    screenshot_crop_b64: str | None = None


class TriageResult(BaseModel):
    """Decision whether an automated finding is a true WCAG issue or false positive."""

    model_config = ConfigDict(extra="ignore")

    verdict: Literal["confirmed", "likely_false_positive", "needs_human"]
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str
    missing_evidence: str | None = None
    suggested_severity: Literal["critical", "high", "medium", "low"] | None = None
    source: str | None = None
    model_name: str | None = None


class KeyboardToolBugAssessment(BaseModel):
    """Interpretation of keyboard navigation trace to distinguish tool bugs from traps."""

    model_config = ConfigDict(extra="ignore")

    claim_supported: Literal["yes", "no", "inconclusive"]
    explanation: str
    likely_tool_artifact: bool
    recommended_retest: str | None = None


class DecorativeVsContentDecision(BaseModel):
    """Classification of low-contrast text as content vs purely decorative."""

    model_config = ConfigDict(extra="ignore")

    classification: Literal["content", "decorative", "unclear"]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str
    if_decorative_fix: str | None = None
    if_content_fix_needed: bool = True


class ImageAnalysisVerdict(BaseModel):
    """Constrained vision model verdict under WCAG 1.1.1 and 1.4.5."""

    model_config = ConfigDict(extra="ignore")

    verdict: Literal["decorative", "informative", "functional", "contains_text", "unknown"]
    confidence: float | None = None
    suggested_alt: str | None = None
    reason: str = Field(default="", min_length=1)
    uses_visible_evidence: bool = True

    @model_validator(mode="before")
    @classmethod
    def populate_verdict(cls, data: Any) -> Any:
        if isinstance(data, dict) and "verdict" not in data and "classification" in data:
            raw = str(data["classification"]).lower()
            if raw in ("image_of_text", "text"):
                data["verdict"] = "contains_text"
            elif raw == "needs_human":
                data["verdict"] = "unknown"
            else:
                data["verdict"] = raw
        return data


class ImagePurposeDecision(BaseModel):
    """Classification of image purpose by the vision model."""

    model_config = ConfigDict(extra="ignore")

    classification: Literal[
        "decorative",
        "informative",
        "functional",
        "image_of_text",
        "text",
        "contains_text",
        "needs_human",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str = Field(min_length=1)
    suggested_alt: str | None = None
    support_level: Literal["MEDIUM", "LOW", "NONE"] = "LOW"
    uses_visible_evidence: bool = True


class ValidatedFixSuggestion(BaseModel):
    """Smallest validated fix proposal for an element defect."""

    model_config = ConfigDict(extra="ignore")

    fix_type: Literal["attribute", "markup", "css", "needs_design_decision"]
    before: str
    after: str
    js_patch: str
    explanation: str
    risk: Literal["none", "visual_change", "behavior_change"]
    verification_status: Literal[
        "verified_by_rescan",
        "unverified",
        "Verification passed",
        "Verification failed",
        "Verification inconclusive",
    ] = "unverified"


class AISeverityProposal(BaseModel):
    """AI proposed impact factors evaluated by the deterministic priority rubric."""

    model_config = ConfigDict(extra="ignore")

    blocks_task: bool
    affects_assistive_tech: Literal[
        "screen_reader", "keyboard", "low_vision", "cognitive", "multiple"
    ]
    on_critical_flow: bool
    rationale: str


class FindingClusterGroup(BaseModel):
    """Group of findings sharing a single underlying root cause and fix."""

    model_config = ConfigDict(extra="ignore")

    title: str
    finding_ids: list[str]
    root_cause: str
    single_fix: str
    related_wcag: list[str] = Field(default_factory=list)


class ClusterRootCauseResult(BaseModel):
    """Root-cause clustered groups across duplicate findings."""

    model_config = ConfigDict(extra="ignore")

    groups: list[FindingClusterGroup] = Field(default_factory=list)


class ManualReviewDraft(BaseModel):
    """Drafted observation and manual test procedure for a human auditor."""

    model_config = ConfigDict(extra="ignore")

    observations: list[str] = Field(default_factory=list)
    suspected_problem: str | None = None
    human_check: str
    suggested_status_for_human: Literal["likely_ok", "likely_issue", "unclear"]
