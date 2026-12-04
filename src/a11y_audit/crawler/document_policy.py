"""Explicit document-host authorization, independent of HTML crawl scope."""

from __future__ import annotations

from urllib.parse import urlparse

from ..safety import SafetyError, is_domain_authorized, validate_url


def document_validator(seed_url: str, authorized: set[str], allowed_hosts: list[str] | None = None,
                       *, address_validator=None):
    """Allow the authorized seed's www/apex variants and explicitly configured CDN hosts.

    Every hop still passes the normal address/DNS safety policy. A redirect cannot
    use an untrusted intermediate host merely because its eventual target is allowed.
    """
    seed_host = (urlparse(seed_url).hostname or '').lower().rstrip('.')
    if seed_host and not is_domain_authorized(seed_url, authorized):
        raise SafetyError('Document seed host is not authorized')
    bases = {host.removeprefix('www.') for host in ([seed_host] if seed_host else authorized)}
    explicit = [host.lower().strip().rstrip('.') for host in (allowed_hosts or [])]

    def validate(url: str, unused: set[str]) -> None:
        parsed = urlparse(url)
        host = (parsed.hostname or '').lower().rstrip('.')
        seed_match = host.removeprefix('www.') in bases
        explicit_match = any(host == pattern or (
            pattern.startswith('*.') and host.endswith('.' + pattern[2:])
            and host != pattern[2:]
        ) for pattern in explicit)
        if parsed.scheme.lower() not in {'http', 'https'}:
            raise SafetyError('Document scheme is not HTTP or HTTPS')
        if parsed.username or parsed.password:
            raise SafetyError('Document URL contains embedded credentials')
        if not seed_match and not explicit_match:
            raise SafetyError(f'Document host mismatch: {host}; not seed/www/apex or allowed host')
        (address_validator or validate_url)(url, {host})

    return validate
