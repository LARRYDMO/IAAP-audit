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
    screenshot_capture: dict[str, Any] = Field(default_factory=dict)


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
    model_reported_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    assessment: dict[str, Any] | None = None
    ai_status: str | None = None
    ai_error: dict[str, Any] | None = None


class TriageAssessment(BaseModel):
    """Evidence-grounded advisory assessment, independent of detector status."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal[
        "CONFIRMED", "LIKELY_CONFIRMED", "LIKELY_FALSE_POSITIVE", "FALSE_POSITIVE",
        "INSUFFICIENT_EVIDENCE", "NEEDS_MANUAL_REVIEW",
    ]
    confidence: float | None = Field(ge=0.0, le=1.0)
    reasoning: str = Field(min_length=1)
    evidence_used: list[str]
    false_positive_reason: str | None = None
    root_cause: str | None = None
    remediation: str | None = None
    manual_review_required: bool
    wcag_relevance: str

    @model_validator(mode="before")
    @classmethod
    def adapt_legacy(cls, data: Any) -> Any:
        """Read old stored/model triage without treating absent evidence as proof."""
        if isinstance(data, dict) and data.get("verdict") in {
            "confirmed", "likely_false_positive", "needs_human"
        }:
            verdict = {
                "confirmed": "CONFIRMED", "likely_false_positive": "LIKELY_FALSE_POSITIVE",
                "needs_human": "NEEDS_MANUAL_REVIEW",
            }[data["verdict"]]
            return {
                "verdict": verdict, "confidence": data.get("confidence"),
                "reasoning": data.get("reason") or "Legacy advisory assessment.",
                "evidence_used": data.get("evidence_used") or [],
                "false_positive_reason": None, "root_cause": None, "remediation": None,
                "manual_review_required": verdict == "NEEDS_MANUAL_REVIEW",
                "wcag_relevance": data.get("wcag_relevance") or "Not supplied by legacy model",
            }
        return data

    def to_legacy(self, allowed_evidence: set[str]) -> TriageResult:
        """Ground references and retain the old public/report interface."""
        def _normalize_ref(ref: str) -> str:
            r = (ref or "").strip()
            if r.startswith("computed.") or r in {
                "computed_styles", "color", "background_color", "background-color",
                "text_decoration", "text-decoration", "border_bottom", "border-bottom",
                "font_weight", "font-weight",
            }:
                return "computed"
            if r.startswith("target_html.") or r in {"html", "dom_snippet"}:
                return "target_html"
            if r.startswith("ancestor_chain.") or r == "ancestors":
                return "ancestor_chain"
            if r.startswith("surrounding_text.") or r == "context":
                return "surrounding_text"
            if r.startswith("screenshot_crop_b64.") or r == "screenshot":
                return "screenshot_crop_b64"
            return r

        normalized_refs = {_normalize_ref(r) for r in self.evidence_used if r}
        grounded = bool(normalized_refs) and normalized_refs.issubset(allowed_evidence)
        uncertain = (
            self.manual_review_required or not grounded
            or self.verdict in {"INSUFFICIENT_EVIDENCE", "NEEDS_MANUAL_REVIEW"}
        )
        verdict = "needs_human" if uncertain else (
            "likely_false_positive" if self.verdict in {"FALSE_POSITIVE", "LIKELY_FALSE_POSITIVE"}
            else "confirmed"
        )
        return TriageResult(
            verdict=verdict,
            confidence=(
                self.confidence
                if not uncertain and self.confidence is not None and self.confidence < 1
                else None
            ),
            model_reported_confidence=self.confidence,
            reason=self.reasoning if grounded else (
                "Insufficient grounded evidence references. " + self.reasoning
            ),
            missing_evidence=None if grounded else "grounded_evidence_references",
            assessment=self.model_dump(),
        )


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
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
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
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    model_reported_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    reason: str = Field(min_length=1)
    suggested_alt: str | None = None
    support_level: Literal["MEDIUM", "LOW", "NONE"] = "LOW"
    uses_visible_evidence: bool = True
    ai_status: str | None = None
    ai_error: dict[str, Any] | None = None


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
