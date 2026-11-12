"""One public-data boundary shared by HTML, PDF and JSON exports."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from ..url_utils import sanitize_text, sanitize_url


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
}
_PUBLIC_CONFIG = {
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
}
_WINDOWS_PATH = re.compile(r"(?<![\w/])[A-Za-z]:[\\/][^\s\"'<>]*")
_UNC_PATH = re.compile(r"\\\\[^\\\s]+\\[^\s\"'<>]*")
_POSIX_PATH = re.compile(
    r"(?<![:/\w])/(?:home|Users|tmp|var|mnt|workspace|private|root)/[^\s\"'<>]*"
)
_AUTH_HEADER = re.compile(r"\b(?:Authorization:\s*)?(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.I)


def _redact_form_values(text: str) -> str:
    """Preserve control semantics while removing stored user input from markup."""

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


def public_report_data(value: Any, *, key: str = "") -> Any:
    """Redact secrets and local paths after evidence files have been embedded.

    Internal database evidence is retained unchanged. Only exported copies cross
    this boundary; report regeneration still has the original evidence available.
    """
    if _SECRET.search(key):
        return "[redacted]"
    if key in {"findings_appendix_path", "url_inventory_path"} and isinstance(value, str):
        return Path(value).name
    if key in _PRIVATE_PATH_KEYS:
        return "[local path omitted]" if value else value
    if key == "config_json" and isinstance(value, str):
        try:
            config = json.loads(value)
        except (ValueError, TypeError):
            return "{}"
        if not isinstance(config, dict):
            return "{}"
        return json.dumps(
            public_report_data({k: v for k, v in config.items() if k in _PUBLIC_CONFIG})
        )
    if isinstance(value, Mapping):
        return {str(k): public_report_data(v, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [public_report_data(item, key=key if key in _URL_KEYS else "") for item in value]
    if isinstance(value, str):
        if value.startswith("data:image/"):
            return value
        if value.lstrip().startswith(("{", "[")):
            try:
                parsed = json.loads(value)
            except (TypeError, ValueError):
                pass
            else:
                return json.dumps(public_report_data(parsed, key=key))
        value = _USERINFO.sub(r"\1", value)
        value = _WINDOWS_PATH.sub("[local path omitted]", value)
        value = _UNC_PATH.sub("[local path omitted]", value)
        value = _POSIX_PATH.sub("[local path omitted]", value)
        value = _AUTH_HEADER.sub("[authorization redacted]", value)
        value = _redact_form_values(value)
        return sanitize_url(value) if key in _URL_KEYS else sanitize_text(value)
    return value
