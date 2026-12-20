"""Tests for authorization and SSRF protections."""

import pytest

from a11y_audit.safety import (
    SafetyError,
    authorize_scan_target,
    authorize_scan_targets,
    has_scan_authorization,
    is_domain_authorized,
    is_safe_ip,
    scan_target_host,
    validate_url,
)


def test_one_scan_hosts_remain_distinct_from_configured_domains(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only configured domains grant blanket approval to subdomains."""
    configured = {"existing.example"}
    confirmed = ["https://www.Site.example/", "https://bücher.example:8443/"]
    checked: list[str] = []

    def resolve(host: str) -> bool:
        checked.append(host)
        return True

    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", resolve)
    with pytest.raises(SafetyError, match="not authorized"):
        authorize_scan_targets(confirmed, configured)
    assert not checked
    scoped = authorize_scan_targets(confirmed, configured, authorize_target=True)
    assert checked == ["www.site.example", "xn--bcher-kva.example"]
    assert configured == {"existing.example"}
    assert has_scan_authorization(scoped) and not has_scan_authorization(configured)
    assert is_domain_authorized("https://site.example/", scoped)
    assert is_domain_authorized("https://www.xn--bcher-kva.example/", scoped)
    assert is_domain_authorized("https://api.existing.example/", scoped)
    assert not is_domain_authorized("https://admin.site.example/", scoped)
    assert not is_domain_authorized("https://site.example.other/", scoped)
    assert not is_domain_authorized("https://site.example/", configured)
    monkeypatch.setattr("a11y_audit.safety.resolve_and_check_host", lambda _: False)
    with pytest.raises(SafetyError, match="blocked"):
        validate_url(confirmed[0], scoped)


@pytest.mark.parametrize("address", ["127.0.0.1", "169.254.169.254", "10.1.2.3", "100.65.1.2",
                                     "224.1.1.1", "::1", "fe80::1", "fc00::1"])
def test_nonpublic_address_refused_even_with_permission(address: str) -> None:
    """Explicit permission cannot allow a nonpublic address."""
    assert not is_safe_ip(address)
    host = f"[{address}]" if ":" in address else address
    with pytest.raises(SafetyError, match="blocked"):
        authorize_scan_target(f"https://{host}/")


@pytest.mark.parametrize("url", [
    "https://user:secret@new.example/", "javascript:alert(1)", "https://../",
    "https://[bad", "https://example.test:", "https://example.test:65536",
    "https://example.test:0/", "https://public.example\\elsewhere/", "https://%00/",
    "https://example..test", "https://ex\nample.test", "https://[::1]other.example/",
])
def test_invalid_target_rejected_before_authorization(url: str) -> None:
    """Malformed targets cannot become output paths or scan grants."""
    with pytest.raises(SafetyError):
        scan_target_host(url)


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
