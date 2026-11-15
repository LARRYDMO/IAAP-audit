"""Canonical semantic evidence for cross-scan AI reuse, without artifact bookkeeping."""

import json
import re
from typing import Any

_TRANSIENT_KEYS = frozenset({
    "scan_id", "finding_id", "public_id", "occurrence_id", "evidence_id", "evidence_ids",
    "evidence_ref", "evidence_refs", "created_at", "captured_at", "updated_at", "timestamp",
    "document_epoch", "attempt_id", "capture_path", "screenshot_path", "crop_path",
    "output_path", "artifact_path", "nodeKey", "backendNodeId",
    "elapsed_seconds", "latency_seconds", "duration_seconds",
})


def canonical_evidence(value: Any, _parent: str = "") -> Any:
    """Retain actual text, pixels, computed facts and URLs; remove run-local identifiers."""
    if isinstance(value, dict):
        return {key: canonical_evidence(item, key) for key, item in sorted(value.items())
                if key not in _TRANSIENT_KEYS and not (
                    key == "path" and _parent in {
                        "screenshot_capture", "capture", "attempts", "artifacts", "image_capture",
                    })}
    if isinstance(value, list):
        return [canonical_evidence(item, _parent) for item in value]
    if isinstance(value, str):
        value = re.sub(r"\s+data-a11y-[\w-]+=(?:\"[^\"]*\"|'[^']*')", "", value)
        value = re.sub(r"\[data-a11y-[\w-]+=(?:\"[^\"]*\"|'[^']*')\]", "", value)
        return value.strip()
    return value


def canonical_prompt(text: str) -> str:
    """Normalize JSON evidence embedded in a prompt without rewriting ordinary prose.

    The original prompt is still sent to the provider. Only the cache identity drops
    explicitly enumerated run metadata, never actual image bytes or semantic facts.
    """
    decoder = json.JSONDecoder()
    chunks: list[str] = []
    cursor = 0
    start = 0
    while cursor < len(text):
        if text[cursor] not in "[{":
            cursor += 1
            continue
        try:
            value, consumed = decoder.raw_decode(text[cursor:])
        except ValueError:
            cursor += 1
            continue
        chunks.append(text[start:cursor])
        chunks.append(json.dumps(canonical_evidence(value), sort_keys=True,
                                 separators=(",", ":"), ensure_ascii=False))
        cursor += consumed
        start = cursor
    chunks.append(text[start:])
    return str(canonical_evidence("".join(chunks)))
