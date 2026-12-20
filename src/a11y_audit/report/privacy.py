"""One public-data boundary shared by HTML, PDF and JSON exports."""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
from collections import OrderedDict
from collections.abc import Callable, Mapping
from copy import deepcopy
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..crawler.execution import url_identity
from ..url_utils import sanitize_html_snippet, sanitize_text, sanitize_url


def safe_csv_cell(value: Any) -> Any:
    """Keep untrusted exported text from becoming a spreadsheet formula."""
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


_SECRET = re.compile(
    r"(?:password|secret|credential|api[_-]?key|access[_-]?token|authorization|cookie)", re.I
)
_PRIVATE_PATH_KEYS = {
    "file_path",
    "output_dir",
    "db_path",
    "database",
    "storage_state",
    "scope_file",
    "browser_path",
    "executable_path",
    "download_path",
    "local_path",
    "artifact_path",
}
_PUBLIC_CONFIG = {
    "wcag_level",
    "execution_mode",
    "mode",
    "ai_enabled",
    "ai_mode",
    "max_pages",
    "max_depth",
    "sample_size",
    "enable_ai",
    "ai_analysis_enabled",
    "text_model",
    "vision_model",
    "ollama_model",
    "contrast_safety_margin",
    "ai_max_inference_calls",
    "ai_budget_seconds",
    "scope",
    "allowed_domains",
    "model",
    "ollama_seed",
    "ollama_timeout_seconds",
    "ollama_cold_start_timeout_seconds",
    "ai_max_input_characters",
    "ai_max_output_tokens",
    "ai_escalation_model",
    "max_pages_per_site",
    "max_pages_per_cluster",
    "page_delay_seconds",
    "page_timeout_ms",
    "max_concurrent_pages",
    "per_page_budget_seconds",
    "total_budget_seconds",
    "axe_incomplete_cap_per_rule",
    "skip_link_max_focusables",
    "confidence_threshold",
    "user_agent",
    "scope_only",
    "engine_provenance",
    "execution_policy_version",
}
_USERINFO = re.compile(r"((?:https?:)?//)[^/\s\"'<>]*@", re.I)
_URL_KEYS = {
    "url",
    "page_url",
    "document_url",
    "urls",
    "urls_list",
    "pages_tested",
    "page_urls",
    "affected_urls_list",
    "document_urls",
    "display_host_urls",
    "requested_url",
    "final_url",
    "verified_page_urls",
}
_WINDOWS_PATH = re.compile(r"(?<![\w/])[A-Za-z]:[\\/][^\s\"'<>]*")
_UNC_PATH = re.compile(r"\\\\[^\\\s]+\\[^\s\"'<>]*")
_POSIX_PATH = re.compile(
    r"(?<![:/\w])/(?:home|Users|tmp|var|mnt|workspace|private|root)/[^\s\"'<>]*"
)
_AUTH_HEADER = re.compile(
    r"\b(?:Authorization:\s*(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+|Bearer\s+[A-Za-z0-9._~+/=-]{8,})",
    re.I,
)
_STATIC_CATALOGUE_KEYS = frozenset(
    {
        "requires",
        "automation_limits",
        "manual_checks",
        "fix_pattern",
        "impact",
        "not_applicable_when",
        "verdict_meaning",
        "checks_desc",
        "applies_to",
    }
)
_URL_MAPPING_KEY = re.compile(r"^(?:https?://|mailto:|tel:|//)", re.I)


# A report context repeats the same finding objects across criteria, actions and
# readable sections. Reuse completed privacy work within this traversal only;
# callers still receive independent mutable public containers at every location.
_REPORT_CONTAINER_MEMO_LIMIT = 4096
_REPORT_JSON_MEMO_LIMIT = 1024
_CHECKED_NAME_LIMIT = 1024
_MEMO_MISS = object()


class _ReportTraversalMemo:
    def __init__(self) -> None:
        self.unsafe_generation = 0
        self.containers: OrderedDict[tuple, tuple[Any, Any]] = OrderedDict()
        self.json_text: OrderedDict[tuple, tuple[Any, Any]] = OrderedDict()

    def mark_unsafe(self) -> None:
        self.unsafe_generation += 1
        # Dynamic traversal can mutate an earlier cached source container.
        self.containers.clear()

    def note_unchanged(self, value: Any) -> None:
        # Catalogue/private shortcuts can return original mutable objects.
        # A defensive copy of their parent must not clone those objects.
        if type(value) not in (str, int, float, bool, type(None)):
            self.mark_unsafe()

    def get(self, value: Any, context: tuple, *, json_text: bool = False) -> Any:
        cache = self.json_text if json_text else self.containers
        entry = cache.get((id(value), *context))
        if entry is None or entry[0] is not value:
            return _MEMO_MISS
        cache.move_to_end((id(value), *context))
        return entry[1] if json_text else deepcopy(entry[1])

    def put(self, value: Any, result: Any, context: tuple, *, json_text: bool = False) -> None:
        cache = self.json_text if json_text else self.containers
        limit = _REPORT_JSON_MEMO_LIMIT if json_text else _REPORT_CONTAINER_MEMO_LIMIT
        if limit <= 0:
            return
        identity = (id(value), *context)
        # Keep the source alive and verify identity on lookup; ids alone can be
        # recycled, and equal values from different occurrences are not a hit.
        cache[identity] = (value, result)
        cache.move_to_end(identity)
        while len(cache) > limit:
            cache.popitem(last=False)


_REPORT_CAPTURE_PNG_MEMO_MAX_ENTRIES = 1024
_REPORT_CAPTURE_PNG_MEMO_MAX_TEXT_BYTES = 32 * 1024 * 1024


class _CapturePngMemo:
    """Reuse only pure validation decisions for immutable encoded PNG values."""

    def __init__(self) -> None:
        self.values: OrderedDict[str, bool] = OrderedDict()
        self.retained_text_bytes = 0

    def valid(self, value: str) -> bool:
        limit = _REPORT_CAPTURE_PNG_MEMO_MAX_TEXT_BYTES
        entries = _REPORT_CAPTURE_PNG_MEMO_MAX_ENTRIES
        if (
            type(value) is not str or not value.isascii() or len(value) > limit
            or limit <= 0 or entries <= 0
        ):
            return _validated_capture_png(value)
        if value in self.values:
            self.values.move_to_end(value)
            return self.values[value]
        result = _validated_capture_png(value)
        # ASCII eligibility makes the encoded-text byte budget exact. Neither
        # decoded pixels nor finding/evidence associations are stored here.
        while self.values and (
            len(self.values) >= entries or self.retained_text_bytes + len(value) > limit
        ):
            old, _ = self.values.popitem(last=False)
            self.retained_text_bytes -= len(old)
        self.values[value] = result
        self.retained_text_bytes += len(value)
        return result


def _public_mapping(
    value: Mapping[Any, Any], *, key: str,
    trust_catalogue: bool, sanitize_html: bool,
    text_transform: Callable[[str, str], str] | None,
    memo: _ReportTraversalMemo | None = None,
    png_memo: _CapturePngMemo | None = None,
    checked_names: set[str] | None = None,
) -> dict[str, Any]:
    """Sanitize dynamic keys while retaining counts and private URL identities."""
    result: dict[str, Any] = {}
    for original, item in value.items():
        if memo is not None and type(original) not in (str, int, float, bool, type(None)):
            memo.mark_unsafe()
        name = str(original)
        is_url = bool(_URL_MAPPING_KEY.match(name))
        # Repeated schema names account for most text redactions in a large
        # evidence packet. Retain only short, unchanged identifier keys for
        # this traversal. Each associated value still crosses every field gate.
        if checked_names is not None and type(original) is str and name in checked_names:
            public_name = name
        else:
            public_name = _public_data(
                name, trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
                text_transform=None, memo=memo, png_memo=png_memo, checked_names=checked_names,
            )
            if (
                checked_names is not None and len(checked_names) < _CHECKED_NAME_LIMIT
                and type(original) is str and len(name) <= 96 and name.isidentifier()
                and public_name == name
            ):
                checked_names.add(name)
        if public_name != name:
            # Redaction can make different source keys identical. Publish only
            # a stable digest, never the private query/userinfo it represents.
            identity = (
                url_identity(name)
                if is_url and key == "page_breakdown"
                else hashlib.sha256(name.encode()).hexdigest()
            )
            public_name += f" [identity: {identity}]"
        # A URL containing access-key/token parameters is data, not a secret
        # schema field. Passing it as the field hint would erase numeric counts.
        public_item = _public_data(
            item, key="" if is_url else name,
            trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
            text_transform=text_transform, memo=memo, png_memo=png_memo,
            checked_names=checked_names,
        )
        if public_name in result:
            if (
                key == "page_breakdown"
                and type(public_item) is int
                and type(result[public_name]) is int
            ):
                # Fragment variants share the existing canonical page identity.
                result[public_name] += public_item
                continue
            public_name += f" [entry: {hashlib.sha256(name.encode()).hexdigest()}]"
        result[public_name] = public_item
    return result


def _redact_form_values(text: str) -> str:
    """Preserve control semantics while removing stored user input from markup."""
    if "<" not in text:
        return text

    def input_tag(match: re.Match[str]) -> str:
        tag = match.group(0)
        attributes: list[tuple[str, str | None]] = []

        class Attributes(HTMLParser):
            def handle_starttag(self, name: str, attrs: list[tuple[str, str | None]]) -> None:
                attributes.extend(attrs)

        Attributes().feed(tag)
        control_type = next((value for name, value in attributes if name == "type"), "text")
        if str(control_type).lower() in {"submit", "button", "reset"}:
            return tag
        return re.sub(
            r"\bvalue\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)",
            'value="[redacted]"',
            tag,
            flags=re.I,
        )

    text = re.sub(r"""<input\b(?:[^'"<>]|"[^"]*"|'[^']*')*>""", input_tag, text, flags=re.I)
    return re.sub(
        r"(<textarea\b[^>]*>)[\s\S]*?(</textarea\s*>)", r"\1[redacted]\2", text, flags=re.I
    )


# These six fields are produced by Chromium PNG screenshot capture. Other
# base64-looking fields remain ordinary text and cross the full privacy boundary.
_RAW_CAPTURE_PNG_KEYS = frozenset(
    {
        "screenshot_crop_b64",
        "prior_screenshot_crop_b64",
        "focused_screenshot_b64",
        "unfocused_screenshot_b64",
        "focus_state_screenshot_b64",
        "unfocused_state_screenshot_b64",
    }
)


def _validated_capture_png(value: str) -> bool:
    """Recognize complete opaque PNG bytes, never arbitrary text in a capture key."""
    if not value.startswith("iVBORw0KGgo") or len(value) > 28_000_000:
        return False
    from PIL import Image

    try:
        raw = base64.b64decode(value, validate=True)
        if (
            not raw.startswith(b"\x89PNG\r\n\x1a\n")
            or base64.b64encode(raw).decode("ascii") != value
        ):
            return False
        offset, has_data, complete = 8, False, False
        while offset + 12 <= len(raw):
            size = int.from_bytes(raw[offset : offset + 4], "big")
            end = offset + size + 12
            kind = raw[offset + 4 : offset + 8]
            if end > len(raw) or binascii.crc32(raw[offset + 4 : end - 4]) != int.from_bytes(
                raw[end - 4 : end], "big"
            ):
                return False
            if offset == 8 and (kind != b"IHDR" or size != 13):
                return False
            if kind == b"IDAT":
                has_data = True
            if kind == b"IEND":
                complete = size == 0 and end == len(raw) and has_data
                break
            offset = end
        if not complete:
            return False
        with Image.open(io.BytesIO(raw)) as image:
            if image.format != "PNG" or image.width * image.height > 40_000_000:
                return False
            image.load()
    except (ValueError, binascii.Error, OSError, SyntaxError, Image.DecompressionBombError):
        return False
    return True


def public_report_data(value: Any, *, key: str = "") -> Any:
    """Apply the established public-report boundary with trusted catalogue fields."""
    return _public_data(
        value, key=key, trust_catalogue=True, sanitize_html=False,
        memo=_ReportTraversalMemo(), png_memo=_CapturePngMemo(), checked_names=set(),
    )


def public_check_data(
    value: Any, *, key: str = "",
    text_transform: Callable[[str, str], str] | None = None,
) -> Any:
    """Redact untrusted structured check data, preserving validated PNG evidence."""
    return _public_data(
        value, key=key, trust_catalogue=False, sanitize_html=True, text_transform=text_transform,
        checked_names=set(),
    )


def _public_data(
    value: Any, *, key: str = "", trust_catalogue: bool, sanitize_html: bool,
    text_transform: Callable[[str, str], str] | None = None,
    memo: _ReportTraversalMemo | None = None,
    png_memo: _CapturePngMemo | None = None,
    checked_names: set[str] | None = None,
) -> Any:
    """Redact secrets and local paths after evidence files have been embedded.

    Internal database evidence is retained unchanged. Only exported copies cross
    this boundary; report regeneration still has the original evidence available.
    """
    if trust_catalogue and key in _STATIC_CATALOGUE_KEYS:
        if memo is not None:
            memo.note_unchanged(value)
        return value
    if _SECRET.search(key):
        return "[redacted]"
    if key in {"findings_appendix_path", "url_inventory_path"} and isinstance(value, str):
        return Path(value).name
    if key in _PRIVATE_PATH_KEYS:
        result = "[local path omitted]" if value else value
        if memo is not None:
            memo.note_unchanged(result)
        return result
    if memo is not None and type(value) not in (
        dict, list, tuple, str, int, float, bool, type(None)
    ):
        # Dynamic custom mappings/iterables and unknown leaves retain their
        # original traversal/ownership behavior, including inside a parent.
        memo.mark_unsafe()
    if key == "config_json" and isinstance(value, str):
        try:
            config = json.loads(value)
        except (ValueError, TypeError):
            return "{}"
        if not isinstance(config, dict):
            return "{}"
        return json.dumps(
            _public_data(
                {k: v for k, v in config.items() if k in _PUBLIC_CONFIG},
                trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
                text_transform=text_transform, memo=memo, png_memo=png_memo,
                checked_names=checked_names,
            )
        )
    context = (key, trust_catalogue, sanitize_html)
    cache_container = memo is not None and type(value) in (dict, list, tuple)
    if cache_container:
        cached = memo.get(value, context)
        if cached is not _MEMO_MISS:
            return cached
    generation = memo.unsafe_generation if memo is not None else None
    if isinstance(value, Mapping):
        result = _public_mapping(
            value, key=key, trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
            text_transform=text_transform, memo=memo, png_memo=png_memo,
            checked_names=checked_names,
        )
        if cache_container and memo.unsafe_generation == generation:
            memo.put(value, result, context)
        return result
    if isinstance(value, (list, tuple)):
        result = [_public_data(
            item, key=key if key in _URL_KEYS else "",
            trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
            text_transform=text_transform, memo=memo, png_memo=png_memo,
            checked_names=checked_names,
        ) for item in value]
        if cache_container and memo.unsafe_generation == generation:
            memo.put(value, result, context)
        return result
    if isinstance(value, str):
        if value.startswith("data:image/"):
            return value
        # Schema secret/private-path gates above always take precedence. PNG
        # binary is opaque evidence, like the already supported data-image URI;
        # text redaction would corrupt its pixels and repeatedly scan large blobs.
        if key in _RAW_CAPTURE_PNG_KEYS:
            valid_png = (
                png_memo.valid(value) if png_memo is not None
                else _validated_capture_png(value)
            )
            if valid_png:
                return value
        if value.lstrip().startswith(("{", "[")):
            cache_json = memo is not None and type(value) is str
            if cache_json:
                cached = memo.get(value, context, json_text=True)
                if cached is not _MEMO_MISS:
                    return cached
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                pass
            else:
                # This freshly parsed tree has no shared report identity.
                # Retain only its immutable public JSON, not every parsed node.
                result = json.dumps(_public_data(
                    parsed, key=key, trust_catalogue=trust_catalogue, sanitize_html=sanitize_html,
                    text_transform=text_transform, png_memo=png_memo,
                    checked_names=checked_names,
                ))
                if cache_json:
                    memo.put(value, result, context, json_text=True)
                return result
        value = _USERINFO.sub(r"\1", value)
        value = _WINDOWS_PATH.sub("[local path omitted]", value)
        value = _UNC_PATH.sub("[local path omitted]", value)
        value = _POSIX_PATH.sub("[local path omitted]", value)
        value = _AUTH_HEADER.sub("[authorization redacted]", value)
        value = _redact_form_values(value)
        if sanitize_html and "<" in value:
            value = sanitize_html_snippet(value)
        if text_transform is not None:
            value = text_transform(value, key)
        return sanitize_url(value) if key in _URL_KEYS else sanitize_text(value)
    return value
