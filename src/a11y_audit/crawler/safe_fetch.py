"""Bounded HTTP downloads with explicit authorization on every redirect hop."""

from __future__ import annotations

import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..safety import SafetyError, validate_url


class FetchError(RuntimeError):
    """A sanitized fetch failure, safe to retain in reports and logs."""


@dataclass(frozen=True)
class FetchResult:
    """Downloaded bytes and transport metadata; URLs stay internal until sanitized."""

    content: bytes
    final_url: str
    content_type: str
    status: int
    redirect_count: int


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _browser_cookies(page: Any, url: str) -> http.cookiejar.CookieJar:
    """Copy only browser cookies applicable to the requested URL into a cookie jar."""
    jar = http.cookiejar.CookieJar()
    if page is None:
        return jar
    try:
        cookies = page.context.cookies([url])
    except Exception:
        return jar
    for item in cookies:
        domain = str(item.get("domain") or "")
        if not domain or not item.get("name"):
            continue
        expires = item.get("expires")
        jar.set_cookie(http.cookiejar.Cookie(
            version=0, name=str(item["name"]), value=str(item.get("value") or ""),
            port=None, port_specified=False, domain=domain, domain_specified=True,
            domain_initial_dot=domain.startswith("."), path=str(item.get("path") or "/"),
            path_specified=True, secure=bool(item.get("secure")),
            expires=int(expires) if isinstance(expires, (int, float)) and expires > 0 else None,
            discard=False, comment=None, comment_url=None, rest={}, rfc2109=False,
        ))
    return jar


def fetch_bytes(
    url: str,
    authorized: set[str],
    *,
    max_bytes: int,
    timeout_seconds: float = 15.0,
    max_redirects: int = 5,
    page: Any = None,
    validate: Any = None,
) -> FetchResult:
    """Fetch a small resource with bounded bytes, time, and validated redirect hops.

    Browser cookies and presigned query parameters are used only for transport. Redirects
    never inherit an Authorization header or a manually constructed Cookie header.
    """
    if max_bytes <= 0 or timeout_seconds <= 0 or max_redirects < 0:
        raise ValueError("Fetch limits must be positive and redirects nonnegative")
    validator = validate or validate_url
    jar = _browser_cookies(page, url)
    opener = urllib.request.build_opener(_NoRedirect(), urllib.request.HTTPCookieProcessor(jar))
    current = url
    seen: set[str] = set()
    deadline = monotonic() + timeout_seconds
    for hop in range(max_redirects + 1):
        try:
            validator(current, authorized)
        except (SafetyError, ValueError) as exc:
            raise FetchError("unauthorized or unsafe address") from exc
        if current in seen:
            raise FetchError("redirect loop")
        seen.add(current)
        for cookie in _browser_cookies(page, current):
            jar.set_cookie(cookie)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise FetchError("download deadline exceeded")
        request = urllib.request.Request(
            current, headers={"User-Agent": "a11y-audit/1.0", "Accept-Encoding": "identity"}
        )
        response = None
        try:
            try:
                response = opener.open(request, timeout=remaining)
            except urllib.error.HTTPError as exc:
                if exc.code not in {301, 302, 303, 307, 308}:
                    raise FetchError(f"HTTP {exc.code}") from exc
                response = exc
            with response:
                status = int(response.status)
                if status in {301, 302, 303, 307, 308}:
                    location = response.headers.get("Location")
                    if not location:
                        raise FetchError("redirect has no destination")
                    if hop >= max_redirects:
                        raise FetchError("redirect limit exceeded")
                    current = urllib.parse.urljoin(current, location)
                    continue
                if status != 200:
                    raise FetchError(f"HTTP {status}")
                declared = response.headers.get("Content-Length")
                if declared:
                    try:
                        if int(declared) > max_bytes:
                            raise FetchError("document exceeds size limit")
                    except ValueError:
                        raise FetchError("invalid Content-Length") from None
                chunks: list[bytes] = []
                count = 0
                while True:
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise FetchError("download deadline exceeded")
                    # Bound each blocking read too, including a slow streaming response.
                    with suppress(AttributeError):
                        response.fp.raw._sock.settimeout(remaining)
                    chunk = response.read(min(64 * 1024, max_bytes + 1 - count))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    count += len(chunk)
                    if count > max_bytes:
                        raise FetchError("document exceeds size limit")
                if monotonic() > deadline:
                    raise FetchError("download deadline exceeded")
                if declared and count != int(declared):
                    raise FetchError("incomplete response body")
                return FetchResult(
                    b"".join(chunks), current,
                    str(response.headers.get("Content-Type") or "").split(";", 1)[0].lower(),
                    status, hop,
                )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise FetchError("network request failed or timed out") from exc
    raise FetchError("redirect limit exceeded")
