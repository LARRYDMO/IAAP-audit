"""URL sanitization, redaction, and secret purging utilities.

Removes query strings, arbitrary fragments, and sensitive credentials/tokens from:
- Crawled URLs
- Stored finding and evidence records
- Rendered PDF, HTML, and JSON reports
- Embedded DOM snippets and HTML attributes (href, src, etc.)

Special handling:
- Preserves only known normative WCAG 2.2 criterion anchors from the local inventories.
- Preserves the human-readable 'title' parameter for /policy-viewer pages:
  e.g. '/policy-viewer?title=Risk%20Management%20Policy&token=secret' ->
       '/policy-viewer [Risk Management Policy]'
"""

from __future__ import annotations

import re
import urllib.parse
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote_plus, urlparse, urlunparse

import yaml

SENSITIVE_PARAM_NAMES = frozenset(
    {
        "token",
        "key",
        "apikey",
        "api_key",
        "signature",
        "sig",
        "secret",
        "auth",
        "session",
        "sessionid",
        "session_id",
        "access_token",
        "access_key",
        "credential",
    }
)


@lru_cache(maxsize=1)
def _wcag22_reference_fragments() -> frozenset[str]:
    """Allow only criterion anchors recorded in both local WCAG inventories.

    Use the repository-root config convention already used by criteria_map's
    fallback, so the working directory cannot supply a different allowlist.
    Missing or malformed inventories preserve no fragments.
    """
    fragments: set[str] = set()
    config_dir = Path(__file__).resolve().parents[2] / "config"
    try:
        for name in ("wcag22_criteria.yaml", "wcag22_aaa_criteria.yaml"):
            data = yaml.safe_load((config_dir / name).read_text(encoding="utf-8"))
            if not isinstance(data, dict) or not isinstance(data.get("criteria"), list):
                return frozenset()
            if not data["criteria"]:
                return frozenset()
            for criterion in data["criteria"]:
                if not isinstance(criterion, dict):
                    return frozenset()
                source = criterion.get("source_url")
                if not isinstance(source, str):
                    return frozenset()
                parsed = urlparse(source)
                if (
                    parsed.scheme != "https"
                    or parsed.netloc != "www.w3.org"
                    or parsed.path != "/TR/WCAG22/"
                    or parsed.params
                    or parsed.query
                    or not re.fullmatch(r"[a-z][a-z0-9-]*", parsed.fragment)
                ):
                    return frozenset()
                fragments.add(parsed.fragment)
    except (OSError, UnicodeError, ValueError, yaml.YAMLError):
        return frozenset()
    return frozenset(fragments)


def sanitize_url(url: str | None) -> str:
    """Strip queries and private fragments while preserving safe identifiers.

    - For /policy-viewer pages: keeps path plus percent-decoded 'title' parameter.
    - Specifically removes all X-Amz-* params, tokens, keys, and signatures.
    - Strips all queries; only known normative WCAG 2.2 anchors may remain.
    """
    if not url or not isinstance(url, str):
        return ""

    raw_url = url.strip()
    if not raw_url:
        return ""
    if raw_url == "Cross-page":
        return "Cross-page"

    # Already safe identifier format: e.g. "/policy-viewer [Risk Management Policy]"
    if re.search(r"/policy-viewer\s*\[[^\]]+\]", raw_url):
        return raw_url

    try:
        parsed = urlparse(raw_url)
    except Exception:
        return re.split(r"[?#]", raw_url)[0]

    path = parsed.path or "/"
    scheme = parsed.scheme.lower() if parsed.scheme else ""

    # Opaque link destinations have no network authority. Preserve their scheme
    # so redacted HTML and derived CSS selectors still identify the same link.
    if scheme in {"mailto", "tel"} and not parsed.netloc:
        return f"{scheme}:{parsed.path}"

    # Check for policy-viewer path
    if "policy-viewer" in path.lower():
        qs = urllib.parse.parse_qs(parsed.query)
        # Find human-readable title param if present
        title_val = None
        for k, v in qs.items():
            if k.lower() == "title" and v:
                title_val = v[0]
                break

        if title_val:
            decoded_title = unquote_plus(title_val).strip()
            # Clean out any brackets from inside the title itself
            decoded_title = decoded_title.replace("[", "").replace("]", "").strip()
            return f"{path} [{decoded_title}]"

        return path

    # User information can contain passwords even when the query string is empty.
    netloc = parsed.netloc.rsplit("@", 1)[-1] if parsed.netloc else ""
    netloc_lower = netloc.lower()

    # S3 bucket hostnames: show only sanitized title/filename, not bucket hostname
    is_s3 = (
        ".s3." in netloc_lower
        or "s3.amazonaws.com" in netloc_lower
        or netloc_lower.startswith("s3-")
        or netloc_lower.startswith("s3.")
        or ("s3" in netloc_lower and "amazonaws" in netloc_lower)
    )
    if is_s3:
        qs = urllib.parse.parse_qs(parsed.query)
        title_val = None
        for k, v in qs.items():
            if k.lower() == "title" and v:
                title_val = v[0]
                break
        if title_val:
            decoded_title = unquote_plus(title_val).replace("[", "").replace("]", "").strip()
            if decoded_title:
                return decoded_title
        file_part = unquote_plus(path.rstrip("/").split("/")[-1])
        if file_part:
            return file_part

    # Keep only known normative WCAG anchors; all query data is still removed.
    fragment = ""
    if (
        scheme == "https"
        and parsed.netloc == "www.w3.org"
        and path == "/TR/WCAG22/"
        and not parsed.params
        and parsed.fragment in _wcag22_reference_fragments()
    ):
        fragment = parsed.fragment
    if scheme and netloc:
        return urlunparse((scheme, netloc, path, "", "", fragment))
    return path


def sanitize_html_snippet(html: str | None) -> str:
    """Sanitize HTML snippets by purging sensitive URL parameters and query strings."""
    if not html or not isinstance(html, str):
        return ""

    # 1. Sanitize standard URL-bearing attributes: href, src, action, poster
    def _replace_attr(match: re.Match[str]) -> str:
        attr = match.group(1)
        quote = match.group(2)
        val = match.group(3)
        # Quoted source is escaped by the report renderer. Preserve its
        # script scheme only after text redaction removes URL queries/fragments.
        # Unparsed script syntax keeps the existing conservative URL redaction.
        if re.match(r"(?i)^\s*javascript:", val):
            sanitized_val = sanitize_text(val)
            if "?" in sanitized_val or "#" in sanitized_val:
                sanitized_val = sanitize_url(sanitized_val)
        else:
            sanitized_val = sanitize_url(val)
        return f"{attr}={quote}{sanitized_val}{quote}"

    sanitized = re.sub(
        r'\b(href|src|action|poster)\s*=\s*(["\'])(.*?)\2',
        _replace_attr,
        html,
        flags=re.IGNORECASE,
    )

    # 2. Specifically remove any remaining X-Amz-*, tokens, keys, signatures, AKIA
    sanitized = re.sub(r"X-Amz-[A-Za-z0-9_-]+=[^\s&\"'>]+", "", sanitized, flags=re.IGNORECASE)
    sanitized = re.sub(
        r"(?i)\b(token|key|signature|access_key|api_key|secret)=[a-zA-Z0-9_\-\.%]+",
        "",
        sanitized,
    )
    sanitized = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_KEY]", sanitized)

    # Clean up dangling query separators like '?&' or '?'
    sanitized = re.sub(r"\?[&]+", "?", sanitized)
    sanitized = re.sub(r"[?&][\"']", lambda m: m.group(0)[-1], sanitized)
    return sanitized


def sanitize_text(text: str | None) -> str:
    """Sanitize plain text strings by stripping sensitive tokens, signatures, and query params."""
    if not text or not isinstance(text, str):
        return ""

    # Replace absolute URLs containing query strings
    def _replace_url(match: re.Match[str]) -> str:
        full_url = match.group(0)
        return sanitize_url(full_url)

    sanitized = re.sub(r"(?:https?://|mailto:|tel:)[^\s\"'<>\\\\]+", _replace_url, text,
                       flags=re.IGNORECASE)
    sanitized = re.sub(r"X-Amz-[A-Za-z0-9_-]+=[^\s&\"'>]+", "", sanitized, flags=re.IGNORECASE)
    sanitized = re.sub(
        r"(?i)\b(token|key|signature|access_key|api_key|secret)=[a-zA-Z0-9_\-\.%]+",
        "",
        sanitized,
    )
    sanitized = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_KEY]", sanitized)
    return sanitized
