"""Tests for UI-independent helpers."""

from a11y_audit.ui import parse_urls


def test_parse_urls_ignores_blank_and_comments() -> None:
    """Pasted URL content is normalized into scan inputs."""
    assert parse_urls("  https://example.com  \n# local note\n\nhttps://example.com/about") == [
        "https://example.com",
        "https://example.com/about",
    ]
