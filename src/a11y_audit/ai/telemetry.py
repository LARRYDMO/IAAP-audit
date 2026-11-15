"""Structured AI preflight and actual failure outcomes for occurrence-level reporting."""

from typing import Any

from ..url_utils import sanitize_text


def blocked(caller: Any, reason: str, task: str) -> dict[str, Any]:
    """A preflight skip is never a generated advisory or a zero-confidence verdict."""
    if caller is not None and callable(getattr(caller, "record_block", None)):
        caller.record_block(reason, task_name=task)
    return {"ai_status": "BLOCKED", "ai_error": None}


def failure(caller: Any, error: Exception) -> dict[str, Any]:
    """Preserve actual timeout and request-sent facts instead of silently abstaining."""
    causes = []
    current: BaseException | None = error
    while current is not None:
        causes.append(current)
        current = current.__cause__
    timed_out = any(isinstance(item, TimeoutError) or any(
        marker in str(item).lower() for marker in ("timeout", "timed out")) for item in causes)
    calls = getattr(caller, "recorded_calls", [])
    last = calls[-1] if isinstance(calls, list) and calls else {}
    sent = bool(last.get("request_sent"))
    return {
        "ai_status": "ERROR" if sent else "BLOCKED",
        "ai_error": {"type": type(causes[-1]).__name__,
                     "reason": sanitize_text(str(causes[-1])),
                     "timed_out": timed_out, "request_sent": sent},
    }
