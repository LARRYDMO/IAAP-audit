"""Tests for config loading."""

from a11y_audit.config import AppConfig, load_config


def test_load_config_defaults():
    """Config returns defaults when file does not exist."""
    config = load_config("nonexistent.yaml")
    assert config.ollama_url == "http://localhost:11434"
    assert config.model == "qwen2.5:7b"
    assert config.max_concurrent_pages == 2
    assert config.confidence_threshold == 0.85


def test_load_config_from_file():
    """Config loads values from a YAML file."""
    config = load_config("config/default.yaml")
    assert isinstance(config, AppConfig)
    assert config.ollama_url == "http://localhost:11434"
    assert config.max_pages_per_site == 50
