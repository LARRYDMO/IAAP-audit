"""Tests for config loading."""

from a11y_audit.config import AppConfig, load_config


def test_load_config_defaults():
    """Config returns defaults when file does not exist."""
    config = load_config("nonexistent.yaml")
    assert config.ollama_url == "http://localhost:11434"
    assert config.model == "qwen3-vl:8b-instruct"
    assert config.vision_model == "qwen3-vl:8b-instruct"
    assert config.ai_max_inference_calls == 500
    assert config.ai_budget_seconds == 3600.0
    assert config.ai_wall_budget_fraction is None
    assert config.ai_max_output_tokens == 1024
    assert config.max_concurrent_pages == 2
    assert config.page_delay_seconds == 1.0
    assert config.confidence_threshold == 0.85


def test_load_config_from_file():
    """Config loads values from a YAML file."""
    config = load_config("config/default.yaml")
    assert isinstance(config, AppConfig)
    assert config.max_concurrent_pages == 2
    assert config.page_delay_seconds == 1.0
    assert config.ollama_url == "http://localhost:11434"
    assert config.max_pages_per_site is None
    assert config.max_pages_per_cluster is None
    assert config.max_depth is None
    assert config.page_timeout_ms == 90_000
    assert config.per_page_budget_seconds is None
    assert config.total_budget_seconds is None
