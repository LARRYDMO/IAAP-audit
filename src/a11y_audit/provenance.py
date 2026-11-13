"""Local implementation fingerprints for reproducibility and safe resumption."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
from functools import lru_cache
from pathlib import Path
from typing import Any


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def engine_provenance() -> dict[str, Any]:
    """Fingerprint actual implementation files; never infer historical versions."""
    source = Path(__file__).parent
    files = sorted([*source.rglob("*.py"), *source.rglob("*.html"), *source.rglob("*.js")])
    hashes = {
        str(path.relative_to(source)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in files
    }
    configuration_files = source.parent.parent / "config"
    rule_data = {
        str(path.relative_to(configuration_files)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in configuration_files.glob("*.yaml")
    }
    browser_installation = None
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            executable = Path(playwright.chromium.executable_path)
        stat = executable.stat()
        browser_installation = _browser_binary_hash(str(executable), stat.st_mtime_ns, stat.st_size)
    except Exception:
        # Optional identity cannot be established inside an existing Playwright
        # loop or without an installation. Refuse checkpoint reuse in that case.
        pass
    return {
        "identity_version": 1,
        "engine_fingerprint": _hash(hashes),
        "rule_fingerprint": _hash(
            [rule_data, {k: v for k, v in hashes.items() if k.startswith("checks")}]
        ),
        "browser_installation_fingerprint": browser_installation,
        "playwright_version": importlib.metadata.version("playwright"),
        "browser_fingerprint": None,
    }


@lru_cache(maxsize=4)
def _browser_binary_hash(path: str, modified: int, size: int) -> str:
    """Fingerprint the actual installed executable before reusing checkpoints."""
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def resume_identity(urls: list[str], configuration: dict[str, Any], output_dir: str | Path) -> str:
    """Bind unfinished work to exact inputs, policy, implementation and destination."""
    config = {k: v for k, v in configuration.items() if k != "resume_identity"}
    return _hash(
        {"urls": urls, "configuration": config, "output_directory": str(Path(output_dir).resolve())}
    )


def compatible_resume(previous: Any, current_identity: str) -> bool:
    """Legacy or mismatching configurations cannot silently reuse old results."""
    try:
        value = json.loads(previous) if isinstance(previous, str) else previous
    except (TypeError, ValueError):
        return False
    return (
        isinstance(value, dict)
        and value.get("resume_identity") == current_identity
        and bool(value.get("engine_provenance", {}).get("browser_installation_fingerprint"))
    )


def browser_provenance(version: str, viewport: dict[str, int] | None, user_agent: str) -> str:
    """Hash observed browser settings without publishing local executable paths."""
    return _hash({"version": version, "viewport": viewport, "user_agent": user_agent})
