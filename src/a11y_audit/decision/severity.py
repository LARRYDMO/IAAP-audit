"""Weighted finding severity calculation."""

from dataclasses import dataclass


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
    """Return a severity label and weighted score."""
    level_score = {"A": 1.0, "AA": 2.0, "AAA": 3.0}.get(wcag_level.upper(), 1.0)
    impact_score = {
        "minor": 1.0,
        "degrades": 2.0,
        "blocks": 3.0,
    }.get(user_impact.lower(), 1.0)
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
