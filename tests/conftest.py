"""Shared pytest fixtures."""

import pytest


@pytest.fixture()
def sample_urls() -> list[str]:
    """Return a small list of sample URLs for testing."""
    return ["https://example.com", "https://example.com/about"]
