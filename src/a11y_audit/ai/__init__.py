"""AI layer: schemas, call wrapper, ground rules, triage, tool-bug detector, and analyzers."""

from .call_wrapper import AICallBudgetExceeded, AICallError, AICallResult, AICallWrapper
from .decorative import (
    classify_decorative_vs_content,
    classify_image_purpose,
    classify_review_queue_images,
    is_auto_decorative_image,
)
from .ground_rules import GROUND_RULES, build_system_prompt
from .manual_review import draft_manual_review_item, get_human_decisions, log_human_decision
from .ollama_client import DecisionResponse, OllamaClient, OllamaError
from .schemas import (
    AIDecision,
    AISeverityProposal,
    ClusterRootCauseResult,
    ComputedProperties,
    DecorativeVsContentDecision,
    EvidencePacket,
    FindingClusterGroup,
    ImageAnalysisVerdict,
    ImagePurposeDecision,
    KeyboardToolBugAssessment,
    ManualReviewDraft,
    Remediation,
    TriageResult,
    ValidatedFixSuggestion,
)
from .tool_bug import interpret_keyboard_trace, looks_like_tool_bug, retest_keyboard
from .triage import route_triaged_findings, triage_finding

__all__ = [
    "GROUND_RULES",
    "AICallBudgetExceeded",
    "AICallError",
    "AICallResult",
    "AICallWrapper",
    "AIDecision",
    "AISeverityProposal",
    "ClusterRootCauseResult",
    "ComputedProperties",
    "DecisionResponse",
    "DecorativeVsContentDecision",
    "EvidencePacket",
    "FindingClusterGroup",
    "ImageAnalysisVerdict",
    "ImagePurposeDecision",
    "KeyboardToolBugAssessment",
    "ManualReviewDraft",
    "OllamaClient",
    "OllamaError",
    "Remediation",
    "TriageResult",
    "ValidatedFixSuggestion",
    "build_system_prompt",
    "classify_decorative_vs_content",
    "classify_image_purpose",
    "classify_review_queue_images",
    "draft_manual_review_item",
    "get_human_decisions",
    "interpret_keyboard_trace",
    "is_auto_decorative_image",
    "log_human_decision",
    "looks_like_tool_bug",
    "retest_keyboard",
    "route_triaged_findings",
    "triage_finding",
]
