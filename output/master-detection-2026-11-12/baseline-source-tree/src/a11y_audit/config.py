"""Configuration loading from YAML files."""

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class AppConfig(BaseModel):
    """Application configuration loaded from config/default.yaml."""

    ollama_url: str = "http://localhost:11434"
    model: str = "qwen2.5:7b"
    vision_model: str | None = None
    ollama_timeout_seconds: float = 60.0
    ollama_cold_start_timeout_seconds: float = Field(default=180.0, gt=0)
    ai_model_preflight: bool = True
    ai_max_inference_calls: int = Field(default=250, ge=0)
    ai_budget_seconds: float | None = Field(default=300.0, gt=0)
    ollama_seed: int = 42
    max_concurrent_pages: int = 4
    per_page_budget_seconds: float = 60.0
    total_budget_seconds: float | None = None
    page_delay_seconds: float = 1.0
    max_pages_per_site: int = 50
    max_pages_per_cluster: int = 3
    max_depth: int = 3
    page_timeout_ms: int = 30_000
    user_agent: str = "a11y-audit/0.1.0"
    confidence_threshold: float = 0.85
    database_path: str = "data/a11y_audit.db"
    output_dir: str = "output"
    evaluation_mode: bool = False
    skip_link_max_focusables: int = 5
    axe_incomplete_cap_per_rule: int = 20
    ai_analysis_enabled: bool = False
    hosted_vision_model: str | None = None
    hosted_vision_api_url: str | None = None
    hosted_vision_api_key: str | None = None
    use_hosted_vision: bool = False
    redact_evidence: bool = True
    scope_file: str | None = None
    scope_only: bool = False
    contrast_safety_margin: float = Field(default=0.5, ge=0, le=18)


_AI_TRUE = frozenset({"1", "true", "yes", "on"})
_AI_FALSE = frozenset({"0", "false", "no", "off", ""})


def parse_ai_env_value(value: str | None) -> bool | None:
    """Parse AI_ANALYSIS_ENABLED.
    True for 1/true; False for 0/false; None if unset or unrecognized.
    """
    if value is None:
        return None
    cleaned = value.strip().lower()
    if cleaned in _AI_TRUE:
        return True
    if cleaned in _AI_FALSE:
        return False
    # Unrecognized values should be treated as not set
    return None


def resolve_ai_enabled(
    *,
    cli_ai: bool = False,
    cli_no_ai: bool = False,
    config: AppConfig | None = None,
) -> bool:
    """Resolve whether AI analysis should run.

    Precedence: ``--no-ai`` > ``--ai`` > environment/YAML on ``config`` > disabled.
    """
    if cli_no_ai:
        return False
    if cli_ai:
        return True
    if config is not None:
        return bool(config.ai_analysis_enabled)
    return False


def load_config(config_path: str | Path = "config/default.yaml") -> AppConfig:
    """Load configuration from a YAML file.

    Falls back to defaults if the file does not exist.
    Environment ``AI_ANALYSIS_ENABLED`` overrides the YAML value.
    """
    path = Path(config_path)
    if not path.exists():
        data: dict[str, Any] = {}
    else:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    env_ai = parse_ai_env_value(os.getenv("AI_ANALYSIS_ENABLED"))
    if env_ai is not None:
        data["ai_analysis_enabled"] = env_ai
    return AppConfig(**data)
