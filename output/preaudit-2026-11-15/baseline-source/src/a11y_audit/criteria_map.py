"""Authoritative rule to WCAG success criteria mapping loaded from criteria_map.yaml."""

from __future__ import annotations

import fnmatch
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

DEFAULT_CRITERIA_MAP_PATH = Path("config/criteria_map.yaml")


@lru_cache(maxsize=1)
def load_criteria_map(path: str | Path | None = None) -> dict[str, Any]:
    """Load criteria mapping file, caching the parsed YAML dictionary."""
    p = Path(path) if path else DEFAULT_CRITERIA_MAP_PATH
    if not p.is_file():
        # Fallback to repo root config if run from a subdirectory
        alt = Path(__file__).resolve().parent.parent.parent / "config" / "criteria_map.yaml"
        if alt.is_file():
            p = alt

    if not p.is_file():
        return {}

    with open(p, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    return data.get("rules", {}) if isinstance(data, dict) else {}


def get_criteria_for_rule(rule_id: str, path: str | Path | None = None) -> list[dict[str, Any]]:
    """Return all WCAG criteria mapped to a rule with confidence ratings.

    Exact matches take precedence over wildcard patterns (e.g. 'aria-*').
    """
    clean_rule = (rule_id or "").strip().lower()
    mapping = load_criteria_map(path)
    if not mapping:
        return []

    # 1. Exact match
    if clean_rule in mapping:
        rule_data = mapping[clean_rule]
        if isinstance(rule_data, dict) and "criteria" in rule_data:
            return list(rule_data["criteria"])

    # 2. Glob / wildcard match (e.g. 'aria-*')
    for pattern, rule_data in mapping.items():
        if (
            ("*" in pattern or "?" in pattern)
            and fnmatch.fnmatch(clean_rule, pattern)
            and isinstance(rule_data, dict)
            and "criteria" in rule_data
        ):
            return list(rule_data["criteria"])

    return []


def get_primary_criterion(rule_id: str, path: str | Path | None = None) -> str | None:
    """Return the primary (highest confidence / first) criterion for a rule."""
    criteria = get_criteria_for_rule(rule_id, path)
    if not criteria:
        return None
    # Sort by confidence descending
    sorted_criteria = sorted(criteria, key=lambda c: float(c.get("confidence", 0.0)), reverse=True)
    return str(sorted_criteria[0]["criterion"])
