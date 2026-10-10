"""Stable finding fingerprints and public identifiers."""

import hashlib
import re


def normalize_selector(selector: str) -> str:
    """Normalize volatile selector details while preserving element identity."""
    normalized = selector.strip().lower()
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r":nth-(?:child|of-type)\(\d+\)", ":nth-*", normalized)
    return normalized


def finding_fingerprint(rule_id: str, selector: str, template_or_component_id: str) -> str:
    """Hash the rule, normalized selector, and template/component identity."""
    value = "|".join(
        (rule_id.strip().lower(), normalize_selector(selector), template_or_component_id.strip())
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()
