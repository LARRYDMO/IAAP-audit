"""Configuration loading from YAML files."""

import contextlib
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field


class AppConfig(BaseModel):
    """Application configuration loaded from config/default.yaml."""

    model_config = ConfigDict(allow_inf_nan=False)

    wcag_level: Literal["AA", "AAA"] = "AA"
    ollama_url: str = Field(default="http://localhost:11434", min_length=1)
    model: str = Field(default="qwen3-vl:8b-instruct", min_length=1)
    # Fast-batch option: qwen3-vl:4b
    vision_model: str | None = "qwen3-vl:8b-instruct"
    ollama_timeout_seconds: float = Field(default=60.0, gt=0)
    ollama_cold_start_timeout_seconds: float = Field(default=180.0, gt=0)
    ai_model_preflight: bool = True
    ai_max_inference_calls: int = Field(default=500, ge=0)
    ai_budget_seconds: float | None = Field(default=3600.0, gt=0)
    ai_wall_budget_fraction: float | None = Field(default=None, ge=0, le=1)
    ai_enabled_rules: list[str] = Field(default_factory=lambda: [
        "alt-text-quality", "image-alt", "images-of-text", "color-alone",
        "link-button-clarity", "heading-label-quality", "form-error-helpfulness",
        "pause-stop-hide",
    ])
    ai_max_input_characters: int = Field(default=32000, ge=1000)
    ai_max_output_tokens: int = Field(default=1024, ge=1, le=8192)
    ai_escalation_model: str | None = None
    ollama_seed: int = 42
    max_concurrent_pages: int = Field(default=2, ge=1, le=10)
    per_page_budget_seconds: float | None = Field(default=None, gt=0)
    total_budget_seconds: float | None = Field(default=None, gt=0)
    page_delay_seconds: float = Field(default=1.0, ge=0)
    max_pages_per_site: int | None = Field(default=None, ge=1)
    max_pages_per_cluster: int | None = Field(default=None, ge=1)
    max_depth: int | None = Field(default=None, ge=0)
    page_timeout_ms: int = Field(default=90_000, ge=1)
    minimum_rendered_text_characters: int = Field(default=200, ge=0)
    allowed_document_hosts: list[str] = Field(default_factory=list)
    user_agent: str = "a11y-audit/0.1.0"
    confidence_threshold: float = Field(default=0.85, ge=0, le=1)
    database_path: str = "data/a11y_audit.db"
    output_dir: str = "output"
    evaluation_mode: bool = False
    skip_link_max_focusables: int = Field(default=5, ge=1)
    axe_incomplete_cap_per_rule: int = Field(default=20, ge=0)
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
    env_model = os.getenv("OLLAMA_MODEL")
    if env_model and env_model.strip():
        data["model"] = env_model.strip()
    env_vision_model = os.getenv("OLLAMA_VISION_MODEL")
    if env_vision_model and env_vision_model.strip():
        data["vision_model"] = env_vision_model.strip()
    env_max_calls = os.getenv("AI_MAX_CALLS")
    if env_max_calls is not None and env_max_calls.strip():
        with contextlib.suppress(ValueError):
            data["ai_max_inference_calls"] = max(0, int(env_max_calls.strip()))
    env_deadline = os.getenv("AI_DEADLINE_SECONDS")
    if env_deadline is not None and env_deadline.strip():
        with contextlib.suppress(ValueError):
            val = float(env_deadline.strip())
            if val > 0:
                data["ai_budget_seconds"] = val
    return AppConfig(**data)
