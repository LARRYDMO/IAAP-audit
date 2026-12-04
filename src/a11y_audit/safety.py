"""Safety checks: authorized domains and SSRF protection."""

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

from .url_utils import sanitize_html_snippet, sanitize_text, sanitize_url

__all__ = [
    "SafetyError",
    "load_authorized_domains",
    "is_domain_authorized",
    "is_safe_ip",
    "resolve_and_check_host",
    "is_test_staging_url",
    "sanitize_url",
    "sanitize_html_snippet",
    "sanitize_text",
]


class SafetyError(ValueError):
    """Raised when a URL fails authorization or SSRF safety checks."""


def load_authorized_domains(path: str | Path = "config/authorized_domains.txt") -> set[str]:
    """Load the set of authorized domains from a text file.

    Lines starting with '#' are treated as comments.
    """
    p = Path(path)
    if not p.exists():
        return set()
    domains = set()
    for line in p.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            domains.add(stripped.lower().rstrip("."))
    return domains


def is_domain_authorized(url: str, authorized: set[str]) -> bool:
    """Check that an HTTP(S) URL belongs to an authorized domain."""
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme.lower() not in {"http", "https"} or not hostname:
        return False
    return any(hostname == domain or hostname.endswith(f".{domain}") for domain in authorized)


def is_safe_ip(ip_str: str) -> bool:
    """Return True if the IP is not private, loopback, link-local, or cloud metadata."""
    ip = ipaddress.ip_address(ip_str)
    return not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
    )


def resolve_and_check_host(hostname: str) -> bool:
    """Resolve a hostname and verify all resolved IPs are safe."""
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return False
    return bool(infos) and all(is_safe_ip(info[4][0]) for info in infos)


TEST_STAGING_PATTERNS = frozenset(
    {"xss-test", "mass-assign", "security-audit", "verify-test", "security-tester"}
)


def is_test_staging_url(url: str) -> bool:
    """Return True if the URL path, query, or hostname matches test/staging fixture patterns."""
    parsed = urlparse(url)
    target = f"{parsed.hostname or ''}/{parsed.path or ''}?{parsed.query or ''}".lower()
    hostname = parsed.hostname or ""
    try:
        if not is_safe_ip(hostname):
            return True
    except ValueError:
        pass
    return bool(re.search(r"(?:^|[/.?=_-])(test|xss|nosql|mass-assign|lorem|dummy)(?:$|[/.?=_-])",
                          target)) or any(pattern in target for pattern in TEST_STAGING_PATTERNS)


def validate_url(url: str, authorized: set[str]) -> None:
    """Raise ``SafetyError`` unless a URL is authorized and SSRF-safe."""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.hostname:
        raise SafetyError("Only HTTP and HTTPS URLs are allowed.")
    if not is_domain_authorized(url, authorized):
        raise SafetyError(f"URL domain is not authorized: {parsed.hostname}")
    if not resolve_and_check_host(parsed.hostname):
        raise SafetyError(f"URL resolves to a blocked or unreachable address: {parsed.hostname}")
