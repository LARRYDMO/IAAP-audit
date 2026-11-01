"""Ground rules and system prompt builder for the accessibility pre-audit AI layer.

Rule: The model NEVER declares WCAG or IAAP conformance and NEVER marks a
criterion as passed. It only classifies, explains, or drafts. A human auditor
makes every final decision.
"""

GROUND_RULES = (
    "You are an assistant inside an accessibility pre-audit tool. You NEVER declare\n"
    "WCAG or IAAP conformance and NEVER mark a criterion as passed. You only\n"
    "classify, explain, or draft. A human auditor makes every final decision.\n"
    "Use ONLY the evidence provided. If evidence is insufficient, answer\n"
    '"needs_human" and say what is missing. Return JSON only, matching the schema.'
)


def build_system_prompt(specific_instructions: str | None = None) -> str:
    """Build a system prompt starting with the mandatory ground rules."""
    if not specific_instructions:
        return GROUND_RULES
    return f"{GROUND_RULES}\n\n{specific_instructions.strip()}"
