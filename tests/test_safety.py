"""Tests for authorization and SSRF protections."""

from a11y_audit.safety import SafetyError, is_domain_authorized, validate_url


def test_subdomains_of_authorized_domain_are_allowed():
    """An authorized parent domain includes its subdomains."""
    assert is_domain_authorized("https://www.example.com/path", {"example.com"})


def test_unauthorized_domain_is_rejected():
    """Domains outside the allowlist are refused."""
    try:
        validate_url("https://example.com", {"owned.example"})
    except SafetyError as exc:
        assert "not authorized" in str(exc)
    else:
        raise AssertionError("Expected unauthorized URL to be rejected")


def test_metadata_address_is_rejected():
    """The cloud metadata endpoint cannot be scanned."""
    try:
        validate_url("http://169.254.169.254/", {"169.254.169.254"})
    except SafetyError as exc:
        assert "blocked" in str(exc)
    else:
        raise AssertionError("Expected metadata URL to be rejected")
