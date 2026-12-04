"""Bounded HTTP downloads with explicit authorization on every redirect hop."""

from __future__ import annotations

import base64
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from time import monotonic
from typing import Any

from ..safety import SafetyError, validate_url
from ..url_utils import sanitize_text


class FetchError(RuntimeError):
    """A sanitized fetch failure, safe to retain in reports and logs."""

    def __init__(self, message: str, *, url: str = '') -> None:
        super().__init__(message)
        self.url = url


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
            raise FetchError(f"unsafe/unauthorized address: {sanitize_text(str(exc))}",
                             url=current) from exc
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
                    raise FetchError(f"HTTP {exc.code}", url=current) from exc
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
            raise FetchError("network request failed or timed out", url=current) from exc
    raise FetchError("redirect limit exceeded")


def browser_fetch_bytes(
    page: Any, url: str, authorized: set[str], *, max_bytes: int,
    timeout_seconds: float = 15.0, validate: Any = None,
) -> FetchResult:
    """Retry in the actual browser cookie/header context with streamed byte/time limits.

    Tries page.evaluate(fetch) first (honours page.route in tests); if CORS/network
    raises TypeError or page.evaluate is unavailable, falls back to page.request.get()
    using the context's cookies. Redirect following is disabled.
    """
    try:
        (validate or validate_url)(url, authorized)
    except (SafetyError, ValueError) as exc:
        raise FetchError(f"unsafe/unauthorized address: {sanitize_text(str(exc))}") from exc

    req_ctx = getattr(page, "request", None) or getattr(
        getattr(page, "context", None), "request", None
    )

    def _try_api_request() -> FetchResult:
        if req_ctx is None:
            raise FetchError("cross-origin or network fetch blocked by browser", url=url)
        try:
            resp = req_ctx.get(
                url,
                headers={"Accept": "application/pdf"},
                max_redirects=0,
                timeout=int(timeout_seconds * 1000),
            )
            status = int(resp.status)
            if 300 <= status < 400:
                raise FetchError(f"browser retry refuses redirect ({status})")
            if status != 200:
                raise FetchError(f"HTTP {status}")
            body = resp.body()
            if len(body) > max_bytes:
                raise FetchError("document exceeds size limit")
            ctype = str((resp.headers or {}).get("content-type") or "").split(";")[0].lower()
            final_url = str(resp.url or url)
            (validate or validate_url)(final_url, authorized)
            return FetchResult(body, final_url, ctype, 200, 0)
        except FetchError:
            raise
        except Exception as exc:
            raise FetchError(
                f"browser-context request failed ({type(exc).__name__})", url=url
            ) from exc

    if not hasattr(page, "evaluate"):
        return _try_api_request()

    value = page.evaluate("""async ({url,cap,timeout}) => {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), timeout);
      try {
        const response = await fetch(url, {credentials:'include', redirect:'manual',
          signal:controller.signal, headers:{'Accept':'application/pdf'}});
        if (response.type === 'opaqueredirect') return {error:'browser retry refuses redirect'};
        if (response.status !== 200) return {error:'HTTP ' + response.status};
        if (Number(response.headers.get('content-length') || 0) > cap)
          return {error:'document exceeds size limit'};
        const reader = response.body.getReader(); const chunks=[]; let size=0;
        while (true) {
          const {done,value} = await reader.read(); if (done) break;
          size += value.length;
          if (size > cap) {await reader.cancel(); return {error:'document exceeds size limit'};}
          chunks.push(value);
        }
        let binary='';
        for (const chunk of chunks) for (let i=0;i<chunk.length;i+=8192)
          binary += String.fromCharCode(...chunk.subarray(i,i+8192));
        return {data:btoa(binary), url:response.url, status:response.status,
          content_type:(response.headers.get('content-type') || '').split(';')[0].toLowerCase()};
      } catch(error) {
        if (error && error.name === 'TypeError') return {cors_or_network_error: true};
        return {error:'browser-context retry failed (' + (error?.name || 'Error') + ')'};
      }
      finally {clearTimeout(timer); controller.abort();}
    }""", {"url": url, "cap": max_bytes, "timeout": int(timeout_seconds * 1000)})
    if isinstance(value, dict) and value.get("cors_or_network_error"):
        return _try_api_request()
    if not isinstance(value, dict) or not isinstance(value.get('data'), str):
        reason = value.get('error') if isinstance(value, dict) else None
        raise FetchError(str(reason or 'browser-context retry returned no document'))
    content = base64.b64decode(value['data'], validate=True)
    if len(content) > max_bytes:
        raise FetchError('document exceeds size limit')
    final_url = str(value.get('url') or url)
    (validate or validate_url)(final_url, authorized)
    return FetchResult(content, final_url, str(value.get('content_type') or ''), 200, 0)
