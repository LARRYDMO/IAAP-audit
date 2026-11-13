"""Weighted finding severity calculation and engine impact mapping."""

from dataclasses import dataclass

AXE_IMPACT_MAP: dict[str, str] = {
    "critical": "CRITICAL",
    "serious": "HIGH",
    "moderate": "MEDIUM",
    "minor": "LOW",
}

VALID_SEVERITIES = frozenset({"CRITICAL", "HIGH", "MEDIUM", "LOW", "UNKNOWN", "NEEDS_TRIAGE"})


def map_engine_impact(impact: str | None, engine: str = "axe-core") -> str:
    """Map rule engine impact to normalized severity.

    Missing or unmapped impact returns 'UNKNOWN' or 'NEEDS_TRIAGE'.
    Missing or unmapped impact is NEVER silently upgraded to High.
    """
    if not impact:
        return "UNKNOWN"
    norm = str(impact).strip().lower()
    if engine.lower() in {"axe", "axe-core"}:
        return AXE_IMPACT_MAP.get(norm, "UNKNOWN")
    upper = norm.upper()
    if upper in VALID_SEVERITIES:
        return upper
    return "UNKNOWN"


def calculate_remediation_priority(
    severity: str,
    *,
    occurrences: int = 1,
    critical_journey: bool = False,
    is_shared_component: bool = False,
    rule_id: str | None = None,
) -> str:
    """Calculate remediation priority (P1-P4) separate from accessibility severity.

    P1 (Urgent): Critical severity, keyboard trap, or High severity on a critical journey
    or high-recurrence shared component.
    P2 (High): High severity, keyboard unreachable, or Medium severity on high recurrence.
    P3 (Normal): Medium severity or Low with high recurrence.
    P4 (Low): Low severity or Unknown/triage issues without blocking impact.
    """
    clean_rule = (rule_id or "").strip().lower()
    if clean_rule in {"keyboard-trap"}:
        return "P1"
    if clean_rule in {"keyboard-reachable"}:
        return "P2"

    sev = (severity or "UNKNOWN").upper()
    if sev == "CRITICAL":
        return "P1"
    if sev == "HIGH":
        if critical_journey or is_shared_component or occurrences >= 5:
            return "P1"
        return "P2"
    if sev == "MEDIUM":
        if critical_journey or (is_shared_component and occurrences >= 5):
            return "P2"
        return "P3"
    if sev == "LOW":
        if is_shared_component and occurrences >= 10:
            return "P3"
        return "P4"
    return "P4"


def severity_rationale(
    severity: str,
    rule_id: str = "",
    rule_engine: str = "",
    source: str = "",
) -> str:
    """Return a transparent explanation of the severity determination."""
    sev = (severity or "UNKNOWN").upper()
    is_ai = source.lower() == "ai-suggested" or "ai" in (rule_engine or "").lower()
    if is_ai:
        if sev in {"CRITICAL", "HIGH", "MEDIUM"}:
            return "AI-suggested advisory defect (capped at Medium until confirmed by human)."
        return "AI-suggested minor defect (advisory)."

    if sev == "CRITICAL":
        return (
            "Deterministic engine-asserted critical barrier that completely blocks "
            "assistive technology users."
        )
    if sev == "HIGH":
        return (
            "Deterministic engine-asserted serious barrier that substantially hinders "
            "task completion."
        )
    if sev == "MEDIUM":
        return "Moderate barrier creating noticeable friction or difficulty for some users."
    if sev == "LOW":
        return "Minor inconvenience or cosmetic conformance defect."
    is_axe = "axe" in (rule_id or "").lower()
    engine_label = rule_engine or ("axe-core" if is_axe else "custom check")
    return (
        f"Pending engineering triage: '{rule_id or 'heuristic'}' executed via {engine_label} "
        "without an upstream native severity mapping."
    )


@dataclass(frozen=True)
class SeverityWeights:
    """Configurable severity scoring weights."""

    wcag_level: float = 3.0
    user_impact: float = 4.0
    critical_journey: float = 3.0
    occurrences: float = 1.0
    disability_groups: float = 1.0


DEFAULT_WEIGHTS = SeverityWeights()


def calculate_severity(
    *,
    wcag_level: str,
    user_impact: str,
    critical_journey: bool,
    occurrences: int,
    disability_groups: int = 1,
    weights: SeverityWeights = DEFAULT_WEIGHTS,
) -> tuple[str, float]:
    """Return a severity label and weighted score.

    Missing or unmapped impact is not silently upgraded to High.
    """
    if not user_impact or user_impact.lower() in {"unknown", "needs_triage", "none"}:
        return "UNKNOWN", 0.0

    level_score = {"A": 1.0, "AA": 2.0, "AAA": 3.0}.get(wcag_level.upper(), 1.0)
    impact_map = {
        "minor": 1.0,
        "degrades": 2.0,
        "blocks": 3.0,
        "moderate": 2.0,
        "serious": 2.5,
        "critical": 3.0,
    }
    impact_score = impact_map.get(user_impact.lower())
    if impact_score is None:
        return "UNKNOWN", 0.0

    occurrence_score = min(max(occurrences, 1), 10) / 10
    group_score = min(max(disability_groups, 1), 5) / 5
    score = (
        weights.wcag_level * level_score
        + weights.user_impact * impact_score
        + weights.critical_journey * float(critical_journey)
        + weights.occurrences * occurrence_score
        + weights.disability_groups * group_score
    )
    if score >= 17:
        severity = "CRITICAL"
    elif score >= 12:
        severity = "HIGH"
    elif score >= 7:
        severity = "MEDIUM"
    else:
        severity = "LOW"
    return severity, score
