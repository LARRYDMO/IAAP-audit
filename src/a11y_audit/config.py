"""Configuration loading from YAML files."""

from pathlib import Path

import yaml
from pydantic import BaseModel


class AppConfig(BaseModel):
    """Application configuration loaded from config/default.yaml."""

    ollama_url: str = "http://localhost:11434"
    model: str = "qwen2.5:7b"
    vision_model: str | None = None
    ollama_timeout_seconds: float = 60.0
    ollama_seed: int = 42
    max_concurrent_pages: int = 2
    page_delay_seconds: float = 1.0
    max_pages_per_site: int = 50
    max_depth: int = 3
    page_timeout_ms: int = 30_000
    user_agent: str = "a11y-audit/0.1.0"
    confidence_threshold: float = 0.85
    database_path: str = "data/a11y_audit.db"
    output_dir: str = "output"
    evaluation_mode: bool = False


def load_config(config_path: str | Path = "config/default.yaml") -> AppConfig:
    """Load configuration from a YAML file.

    Falls back to defaults if the file does not exist.
    """
    path = Path(config_path)
    if not path.exists():
        return AppConfig()
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return AppConfig(**data)
