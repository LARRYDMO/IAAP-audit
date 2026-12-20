"""Safety checks: authorized domains and SSRF protection."""

import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlparse

from .url_utils import sanitize_html_snippet, sanitize_text, sanitize_url

__all__ = [
    "SafetyError",
    "authorize_scan_target",
    "authorize_scan_targets",
    "has_scan_authorization",
    "scan_target_host",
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


class _ScanDomains(set[str]):
    """Only domains taken from the permanent list also authorize subdomains."""

    def __init__(self, existing: set[str], hosts: set[str]) -> None:
        super().__init__(existing | hosts)
        self.configured = (
            existing.configured if isinstance(existing, _ScanDomains) else frozenset(existing)
        )


def scan_target_host(url: str) -> str:
    """Validate a supplied web URL and return its canonical hostname without credentials."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").removesuffix(".").encode("idna").decode("ascii").lower()
        port = parsed.port
    except ValueError as exc:
        raise SafetyError("Enter a valid web address and port.") from exc
    if (
        parsed.scheme not in {"http", "https"} or not host or parsed.username is not None
        or port == 0 or parsed.netloc.endswith(":") or "\\" in url
        or any(ord(char) < 32 or ord(char) == 127 for char in url)
    ):
        raise SafetyError("Enter an HTTP or HTTPS website URL without credentials.")
    if ":" in host:
        if not re.fullmatch(r"\[[a-fA-F0-9:.]+\](?::\d+)?", parsed.netloc):
            raise SafetyError("Enter a valid IPv6 address without a zone identifier.")
    elif len(host) > 253 or any(
        not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
        for label in host.split(".")
    ):
        raise SafetyError("Enter a valid website hostname.")
    return host


def authorize_scan_target(url: str, authorized: set[str] | None = None) -> set[str]:
    """Add an explicitly confirmed site to this scan only, including its www alias."""
    host = scan_target_host(url)
    hosts = {host}
    try:
        ipaddress.ip_address(host)
    except ValueError:
        base = host.removeprefix("www.")
        if "." in base:
            hosts.update({base, f"www.{base}"})
    scoped = _ScanDomains(authorized or set(), hosts)
    validate_url(url, scoped)
    return scoped


def authorize_scan_targets(
    urls: list[str], authorized: set[str], *, authorize_target: bool = False,
) -> set[str]:
    """Apply explicit one-run approval only to the submitted, unlisted URLs."""
    scoped = authorized
    for url in urls:
        if is_domain_authorized(url, authorized):
            continue
        if not authorize_target:
            raise SafetyError("A target domain is not authorized in config/authorized_domains.txt.")
        scoped = authorize_scan_target(url, scoped)
    return scoped


def has_scan_authorization(authorized: set[str]) -> bool:
    """Whether explicit per-scan approval extended this set of configured domains."""
    return isinstance(authorized, _ScanDomains)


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
            domains.add(stripped.rstrip(".").encode("idna").decode("ascii").lower())
    return domains


def _host_authorized(hostname: str, authorized: set[str]) -> bool:
    configured = authorized.configured if isinstance(authorized, _ScanDomains) else authorized
    return hostname in authorized or any(hostname.endswith(f".{domain}") for domain in configured)


def is_domain_authorized(url: str, authorized: set[str]) -> bool:
    """Check that an HTTP(S) URL belongs to an authorized domain."""
    try:
        return _host_authorized(scan_target_host(url), authorized)
    except SafetyError:
        return False


def is_safe_ip(ip_str: str) -> bool:
    """Return True if the IP is not private, loopback, link-local, or cloud metadata."""
    ip = ipaddress.ip_address(ip_str)
    return ip.is_global and not (
        ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast
    )


def resolve_and_check_host(hostname: str) -> bool:
    """Resolve a hostname and verify all resolved IPs are safe."""
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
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
    host = scan_target_host(url)
    if not _host_authorized(host, authorized):
        raise SafetyError(f"URL domain is not authorized: {host}")
    if not resolve_and_check_host(host):
        raise SafetyError(f"URL resolves to a blocked or unreachable address: {host}")
