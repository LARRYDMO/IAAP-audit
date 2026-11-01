"""Prompt construction with explicit untrusted-data boundaries."""

from pathlib import Path

PROMPT_DIR = Path(__file__).parent / "prompts"


def contextual_decision_prompt(
    page_content: str,
    criterion: str,
    evidence_package: str = "",
) -> str:
    """Build a contextual prompt that treats page content as untrusted data."""
    template = (PROMPT_DIR / "contextual_decision.txt").read_text(encoding="utf-8")
    return (
        template.replace("{{ page_content }}", page_content).replace("{{ criterion }}", criterion)
        + f"\n\nEvidence package:\n{evidence_package}"
    )
