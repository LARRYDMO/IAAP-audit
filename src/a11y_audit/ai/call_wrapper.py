"""Schema-validated, cached, and budget-capped LLM call wrapper for a11y auditing.

Conforms to ground rules, supports local Ollama and Anthropic SDK, enforces
schema validation with a single retry, deduplicates via input_hash caching,
and protects resources with spend / inference caps.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING, Any, TypeVar

from pydantic import BaseModel, ValidationError

from .cache_context import canonical_prompt
from .ground_rules import GROUND_RULES, build_system_prompt
from .ollama_client import OllamaClient, OllamaError, OllamaModelUnavailable

if TYPE_CHECKING:
    from ..config import AppConfig

LOGGER = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class AICallBudgetExceeded(RuntimeError):
    """Raised when the scan-level inference budget or spend cap is exceeded."""


class AICallError(RuntimeError):
    """Raised when model inference fails after retry."""


def ai_phase_budget(
    config: Any,
    deterministic_elapsed: float,
    inspected_pages: int = 0,
) -> float | None:
    """Bound optional inference by inspected pages (max(60s, 8s*pages)) and config cap."""
    fraction = getattr(config, "ai_wall_budget_fraction", None)
    relative = max(0.0, deterministic_elapsed) * fraction if fraction is not None else None
    floor = max(60.0, 8.0 * inspected_pages) if inspected_pages > 0 else 0.0
    if relative is not None and floor > 0.0:
        relative = max(relative, floor)
    limits = [
        value
        for value in (getattr(config, "ai_budget_seconds", None), relative)
        if value is not None
    ]
    return min(limits) if limits else None


@dataclass(frozen=True)
class AICallResult:
    """Standardized result envelope containing audit metadata."""

    data: Any
    model: str
    prompt_version: str
    input_hash: str
    confidence: float | None
    created_at: str
    latency_seconds: float
    raw_output: str
    cached: bool = False
    retried: bool = False
    model_reported_confidence: float | None = None


def compute_input_hash(
    system: str,
    user_text: str,
    image_b64: str | None = None,
    schema_name: str = "",
) -> str:
    """Generate a deterministic SHA-256 hash for prompt input caching."""
    hasher = hashlib.sha256()
    hasher.update(system.strip().encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(canonical_prompt(user_text).encode("utf-8"))
    hasher.update(b"\x00")
    if image_b64:
        hasher.update(image_b64.strip().encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(schema_name.strip().encode("utf-8"))
    return hasher.hexdigest()


def _extract_json_text(text: str) -> str:
    """Strip <think> blocks and markdown code fence wrappers from model outputs."""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.IGNORECASE | re.DOTALL).strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        if first_newline != -1:
            cleaned = cleaned[first_newline + 1 :]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


def _confidence_values(data: Any) -> tuple[float | None, float | None]:
    """Keep the reported score without inventing a usable score for missing/1 sentinels."""
    raw = data.get("confidence") if isinstance(data, dict) else getattr(data, "confidence", None)
    if raw is None:
        return None, None
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Model confidence must be a finite value between zero and one") from exc
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("Model confidence must be a finite value between zero and one")
    return (value if value < 1 else None), value


def summarize_persisted_calls(conn: sqlite3.Connection, scan_id: int) -> dict[str, Any]:
    """Reconcile actual inference attempts separately from cache/preflight records."""
    summary: dict[str, Any] = {
        "cache_lookups": 0, "cache_hits": 0, "cache_misses": 0,
        "requests_sent_to_provider": 0, "successful_responses": 0,
        "failed_attempts": 0, "blocked_without_request": 0, "total_retries": 0,
        "timeout_count": 0, "summed_latency_seconds": 0.0, 'cache_invalidations': 0,
        'token_usage': {'prompt_eval_count': 0, 'eval_count': 0, 'requests_with_usage': 0},
        'models_sent_to_provider': set(),
        'blocked_reason_distribution': {},
    }
    for row in conn.execute(
        "SELECT parsed_decision, final_state, cache_hit, retried, latency_seconds, model_name "
        "FROM ai_runs WHERE scan_id = ?", (scan_id,)
    ):
        try:
            parsed = json.loads(row[0] or "{}")
        except (TypeError, ValueError):
            parsed = {}
        parsed = parsed if isinstance(parsed, dict) else {}
        audit = parsed.get("_audit", {})
        audit = audit if isinstance(audit, dict) else {}
        usage = audit.get('token_usage')
        if isinstance(usage, dict) and audit.get('request_sent') and not row[2]:
            summary['token_usage']['requests_with_usage'] += 1
            for key in ('prompt_eval_count', 'eval_count'):
                if type(usage.get(key)) is int:
                    summary['token_usage'][key] += usage[key]
        summary['cache_invalidations'] += int(audit.get('cache_invalidations') or 0)
        cached = bool(row[2])
        errored = row[1] in {"ERROR", "AI_ERROR"}
        sent = bool(audit.get("request_sent", parsed.get("request_sent", not cached)))
        retry = bool(row[3]) and sent
        summary["cache_lookups"] += int(audit.get('cache_lookup', cached or not row[3]))
        summary["cache_hits"] += int(cached)
        summary["requests_sent_to_provider"] += int(sent and not cached)
        summary["successful_responses"] += int(sent and not cached and not errored)
        summary["failed_attempts"] += int(sent and errored)
        summary["blocked_without_request"] += int(not sent and not cached)
        if not sent and not cached and audit.get('block_reason'):
            reason = str(audit['block_reason'])
            summary['blocked_reason_distribution'][reason] = (
                summary['blocked_reason_distribution'].get(reason, 0) + 1
            )
        summary["total_retries"] += int(retry)
        summary["timeout_count"] += int(bool(parsed.get("timed_out")))
        if sent and not cached:
            summary["summed_latency_seconds"] += float(row[4] or 0.0)
            if row[5]:
                summary['models_sent_to_provider'].add(row[5])
    summary["cache_misses"] = summary["cache_lookups"] - summary["cache_hits"]
    summary["inference_attempts"] = summary["requests_sent_to_provider"]
    if not summary['token_usage']['requests_with_usage']:
        summary['token_usage'] = None
    summary['models_sent_to_provider'] = sorted(summary['models_sent_to_provider'])
    return summary


class AICallWrapper:
    """Production call wrapper with budget control, caching, and fallback handling."""

    def __init__(
        self,
        config: AppConfig | None = None,
        conn: sqlite3.Connection | None = None,
        *,
        scan_id: int | None = None,
        client: Any = None,
        model: str | None = None,
        escalate_model: str | None = None,
        max_calls: int | None = None,
        spend_cap_dollars: float = 10.0,
        provider: str = "auto",
        timeout_seconds: float = 30.0,
        deadline: float | None = None,
    ) -> None:
        self.config = config
        rule_files = sorted((Path(__file__).parent.parent / 'checks').glob('*'))
        self.rule_fingerprint = hashlib.sha256(b''.join(
            p.read_bytes() for p in rule_files if p.suffix in {'.py', '.js'})).hexdigest()
        self.conn = conn
        self.scan_id = scan_id
        self.client = client
        self.model = model or os.getenv("A11Y_MODEL") or (config.model if config else "qwen2.5:7b")
        self.escalate_model = (
            escalate_model
            or os.getenv("A11Y_ESCALATE_MODEL")
            or getattr(config, "ai_escalation_model", None)
        )
        self.max_calls = max_calls if max_calls is not None else getattr(
            config, "ai_max_inference_calls", 250
        )
        self.spend_cap_dollars = spend_cap_dollars
        self.provider = provider
        self.timeout_seconds = timeout_seconds
        ai_budget = getattr(config, "ai_budget_seconds", None)
        self.deadline = min(
            [value for value in (deadline, perf_counter() + ai_budget if ai_budget else None)
             if value is not None], default=None
        )
        self._attempt_timeout_seconds = timeout_seconds
        self._lock = threading.RLock()
        self._transport = client if isinstance(client, OllamaClient) else None
        self.suggestion_calls = 0
        self.suggestion_elapsed_seconds = 0.0
        self.counts_recommendation_attempts = True
        self.grouped_reuse_count = 0
        self.calls_made: int = 0
        self.cache_lookups: int = 0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
        self.cache_invalidations: int = 0
        self.requests_sent_to_provider: int = 0
        self.successful_responses: int = 0
        self.total_prompts: int = 0
        self.total_failures: int = 0
        self.total_retries: int = 0
        self.timeout_count: int = 0
        self.total_inference_seconds: float = 0.0
        self.model_init_seconds: dict[str, float] = {}
        self.per_request_latency: list[float] = []
        self.models_used: set[str] = set()
        self.estimated_spend_dollars: float = 0.0
        self._memory_cache: dict[str, AICallResult] = {}
        self._persisted_call_indices: set[int] = set()
        self._custom_caller: Any = None
        self.recorded_calls: list[dict[str, Any]] = []
        self.blocked_reason_distribution: dict[str, int] = {}

    def rule_enabled(self, rule: str) -> bool:
        """Only explicitly enabled contextual rules may use inference in a scan."""
        return self.config is None or rule in self.config.ai_enabled_rules

    def record_block(self, reason: str, *, task_name: str = "preflight") -> None:
        """Record a skipped AI operation without inventing a provider request/cache lookup."""
        self.blocked_reason_distribution[reason] = (
            self.blocked_reason_distribution.get(reason, 0) + 1
        )
        self.recorded_calls.append({
            "task_name": task_name, "model": self.model, "prompt_version": "preflight-v1",
            "raw_output": "", "parsed_data": {"block_reason": reason},
            "confidence": None, "retried": False, "latency": 0.0, "cache_hit": 0,
            "final_state": "BLOCKED", "request_sent": False, "cache_lookup": False,
            "block_reason": reason,
        })

    @property
    def call_count(self) -> int:
        """Alias for calls_made."""
        return self.calls_made

    @call_count.setter
    def call_count(self, value: int) -> None:
        self.calls_made = value

    @property
    def cache_hit_ratio(self) -> float:
        """Ratio of cache hits to total lookups (0.0 to 1.0)."""
        total = max(self.cache_lookups, self.cache_hits + self.cache_misses)
        return round(self.cache_hits / total, 4) if total > 0 else 0.0

    @property
    def stats(self) -> Any:
        """Expose client stats if available, or call wrapper stats."""
        if hasattr(self.client, "stats") and self.client.stats is not None:
            return self.client.stats
        from .analyzers import AnalysisStats

        return AnalysisStats(
            llm_calls=self.calls_made,
            cache_hits=self.cache_hits,
            cache_misses=self.cache_misses,
            cache_hit_ratio=self.cache_hit_ratio,
            calls_made=self.calls_made,
            cache_lookups=self.cache_lookups,
            elapsed_seconds=self.total_inference_seconds,
            ai_elapsed_seconds=self.total_inference_seconds,
            retry_count=self.total_retries,
        )

    def set_custom_caller(self, caller: Any) -> None:
        """Inject a mock or custom inference callable for testing."""
        self._custom_caller = caller

    def _check_budget(self) -> None:
        """Ensure current execution has not exceeded safety caps."""
        if self.calls_made >= self.max_calls:
            raise AICallBudgetExceeded(
                f"Scan inference budget exceeded ({self.calls_made}/{self.max_calls} calls)."
            )
        if self.deadline is not None and perf_counter() >= self.deadline:
            raise AICallBudgetExceeded("Scan AI deadline exceeded.")
        if self.estimated_spend_dollars >= self.spend_cap_dollars:
            raise AICallBudgetExceeded(
                f"Scan spend cap exceeded (${self.estimated_spend_dollars:.2f}/"
                f"${self.spend_cap_dollars:.2f})."
            )

    @staticmethod
    def is_valid_schema_verdict(data: Any) -> bool:
        """Check if parsed model data represents a successful, schema-valid definitive verdict."""
        if data is None:
            return False
        from ..remediation.suggest import RemediationSuggestion

        if isinstance(data, RemediationSuggestion):
            return True
        data_dict = (
            data.model_dump()
            if hasattr(data, "model_dump")
            else (data if isinstance(data, dict) else {})
        )
        if data_dict.get("manual_review_required") or data_dict.get("confidence") == 0:
            return False
        verdict = str(
            data_dict.get("verdict")
            or data_dict.get("classification")
            or data_dict.get("decision")
            or data_dict.get("result")
            or ""
        ).strip().lower()
        if not verdict or verdict in {
            "error",
            "failed",
            "inconclusive",
            "needs_human",
            "unknown",
            "none",
            "not_applicable",
            "insufficient_evidence",
            "needs_manual_review",
        }:
            return False
        reason = str(data_dict.get("reason") or "").lower()
        banned_phrases = (
            "no pixels",
            "no context",
            "surrounding context",
            "capture failed",
            "not captured",
            "unavailable",
            "invalid json",
            "fallback",
        )
        return not any(bp in reason for bp in banned_phrases)

    def _is_cacheable(self, result: AICallResult) -> bool:
        """Return True if result is eligible for caching (successful, schema-valid, no errors)."""
        if not result or not result.data:
            return False
        raw = (result.raw_output or "").lower()
        if any(bp in raw for bp in ("no pixels", "no context", "capture failed")):
            return False
        return self.is_valid_schema_verdict(result.data)

    def _read_cache(
        self,
        input_hash: str,
        schema_cls: type[T] | None,
        expected_model: str | None = None,
        expected_prompt_version: str = "cached",
    ) -> AICallResult | None:
        """Look up result in memory or SQLite cache."""
        if input_hash in self._memory_cache:
            hit = self._memory_cache[input_hash]
            if (
                not self._is_cacheable(hit)
                or (expected_model and hit.model and hit.model != expected_model)
            ):
                del self._memory_cache[input_hash]
                self.cache_invalidations += 1
            else:
                if not hit.cached:
                    hit = AICallResult(
                        data=hit.data,
                        model=hit.model,
                        prompt_version=hit.prompt_version,
                        input_hash=hit.input_hash,
                        confidence=hit.confidence,
                        created_at=hit.created_at,
                        latency_seconds=hit.latency_seconds,
                        raw_output=hit.raw_output,
                        cached=True,
                        retried=hit.retried,
                        model_reported_confidence=hit.model_reported_confidence,
                    )
                    self._memory_cache[input_hash] = hit
                return hit

        if self.conn is not None:
            try:
                row = self.conn.execute(
                    "SELECT decision_json, model_name FROM ai_decision_cache WHERE cache_key = ?",
                    (input_hash,),
                ).fetchone()
                if row:
                    stored_model = row["model_name"] if hasattr(row, "keys") else row[1]
                    if stored_model and expected_model and stored_model != expected_model:
                        return None
                    raw_str = row[0]
                    raw_lower = raw_str.lower()
                    if any(
                        bp in raw_lower
                        for bp in (
                            "no pixels",
                            "no context",
                            "capture failed",
                            "not captured",
                        )
                    ):
                        LOGGER.debug(
                            "Ignoring and purging non-verdict cached entry: %s", input_hash
                        )
                        self.conn.execute(
                            "DELETE FROM ai_decision_cache WHERE cache_key = ?", (input_hash,)
                        )
                        self.conn.commit()
                        self.cache_invalidations += 1
                        return None

                    if schema_cls:
                        parsed = schema_cls.model_validate_json(raw_str)
                    else:
                        parsed = json.loads(raw_str)

                    if not self.is_valid_schema_verdict(parsed):
                        LOGGER.debug("Ignoring non-verdict cache entry: %s", input_hash)
                        self.conn.execute(
                            "DELETE FROM ai_decision_cache WHERE cache_key = ?", (input_hash,)
                        )
                        self.conn.commit()
                        self.cache_invalidations += 1
                        return None

                    conf, reported_conf = _confidence_values(parsed)
                    cached_res = AICallResult(
                        data=parsed,
                        model=stored_model or expected_model or self.model,
                        prompt_version=expected_prompt_version,
                        input_hash=input_hash,
                        confidence=conf,
                        created_at=datetime.now(UTC).isoformat(),
                        latency_seconds=0.0,
                        raw_output=raw_str,
                        cached=True,
                        model_reported_confidence=reported_conf,
                    )
                    self._memory_cache[input_hash] = cached_res
                    return cached_res
            except Exception as exc:
                LOGGER.debug("Cache lookup failed: %s", exc)
        return None

    def _write_cache(self, input_hash: str, result: AICallResult) -> None:
        """Store result in memory and SQLite cache only if successful and schema-valid."""
        if not self._is_cacheable(result):
            LOGGER.debug("Skipping cache write for non-verdict/failure result: %s", input_hash)
            return

        self._memory_cache[input_hash] = result
        if self.conn is not None:
            try:
                data_json = (
                    result.data.model_dump_json()
                    if hasattr(result.data, "model_dump_json")
                    else json.dumps(result.data)
                )
                self.conn.execute(
                    "INSERT OR REPLACE INTO ai_decision_cache "
                    "(cache_key, rule_id, decision_json, model_name) VALUES (?, ?, ?, ?)",
                    (input_hash, "call_wrapper", data_json, result.model),
                )
                self.conn.commit()
            except Exception as exc:
                LOGGER.debug("Failed saving to ai_decision_cache: %s", exc)

    def _call_ollama(
        self,
        system: str,
        user_text: str,
        image_b64: str | None,
        schema_cls: type[T] | None,
        model: str | None = None,
    ) -> str:
        """Call local Ollama server over HTTP with schema guidance."""
        seed = self.config.ollama_seed if self.config else 42

        user_content: dict[str, Any] = {"role": "user", "content": user_text}
        if image_b64:
            clean_b64 = re.sub(r"^data:image/[^;]+;base64,", "", image_b64.strip())
            user_content["images"] = [clean_b64]

        payload: dict[str, Any] = {
            "model": model or self.model,
            "messages": [
                {"role": "system", "content": system},
                user_content,
            ],
            "stream": False,
            "keep_alive": "10m",
            "options": {"temperature": 0, "seed": seed, "num_ctx": 4096,
                        "num_predict": getattr(self.config, 'ai_max_output_tokens', 1024)},
        }
        if schema_cls is not None:
            payload["format"] = schema_cls.model_json_schema()

        try:
            return self._local_transport().request_content(
                payload, timeout=self._attempt_timeout_seconds
            )
        except OllamaModelUnavailable:
            raise
        except OllamaError as exc:
            raise AICallError(f"Ollama request error: {exc}") from exc

    def _local_transport(self) -> OllamaClient:
        if self._transport is None:
            from ..config import AppConfig

            self._transport = OllamaClient(self.config or AppConfig())
        return self._transport

    def _prepare_attempt(self, model: str) -> None:
        """Apply budgets before every attempt, including retries and model switches."""
        self._check_budget()
        timeout = self.timeout_seconds
        if self._custom_caller is None and not (
            self.provider == "anthropic"
            or (self.provider == "auto" and os.getenv("ANTHROPIC_API_KEY")
                and "claude" in model.lower())
        ):
            transport = self._local_transport()
            if model not in transport._loaded_models:
                timeout = getattr(
                    self.config, "ollama_cold_start_timeout_seconds", self.timeout_seconds
                )
            remaining = self.deadline - perf_counter() if self.deadline else timeout
            transport.prepare_model(model, timeout=max(0.001, min(timeout, remaining)))
        self._check_budget()
        if self.deadline is not None:
            timeout = min(timeout, self.deadline - perf_counter())
        self._attempt_timeout_seconds = max(0.001, timeout)

    def unload(self) -> None:
        """Release the one local model used by this audit."""
        if self._transport is not None:
            self._transport.unload(timeout=self.timeout_seconds)

    def suggest(self, system_prompt: str, user_prompt: str) -> Any:
        """Recommendations use the same attempts, deadline, and telemetry as triage."""
        from ..remediation.suggest import RemediationSuggestion

        self.suggestion_calls += 1
        started = perf_counter()
        try:
            return self.ask(
                system_prompt, user_prompt, schema_cls=RemediationSuggestion,
                prompt_version="remediation-v2", task_name="recommendation",
            ).data
        except (AICallError, AICallBudgetExceeded, OllamaError):
            return None
        finally:
            self.suggestion_elapsed_seconds += perf_counter() - started

    def _call_anthropic(
        self,
        system: str,
        user_text: str,
        image_b64: str | None,
        schema_hint: str = "",
        model: str | None = None,
    ) -> str:
        """Call Anthropic SDK if installed and API key is present."""
        try:
            import anthropic  # type: ignore[import-untyped]
        except ImportError as exc:
            raise AICallError("Anthropic SDK is not installed.") from exc

        client = anthropic.Anthropic(timeout=self._attempt_timeout_seconds, max_retries=0)
        content: list[dict[str, Any]] = []
        if image_b64:
            clean_b64 = re.sub(r"^data:image/[^;]+;base64,", "", image_b64.strip())
            content.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": clean_b64},
                }
            )
        if schema_hint:
            full_text = f"{user_text}\n\nReturn ONLY JSON matching schema: {schema_hint}"
        else:
            full_text = f"{user_text}\n\nReturn ONLY JSON."
        content.append({"type": "text", "text": full_text})

        resp = client.messages.create(
            model=model or self.model,
            max_tokens=getattr(self.config, 'ai_max_output_tokens', 1500),
            system=system,
            messages=[{"role": "user", "content": content}],
        )
        return resp.content[0].text

    def _invoke_backend(
        self,
        system: str,
        user_text: str,
        image_b64: str | None,
        schema_cls: type[T] | None,
        model: str | None = None,
    ) -> str:
        """Route to custom mock, Anthropic SDK, or local Ollama."""
        if self._custom_caller is not None:
            return self._custom_caller(system, user_text, image_b64, schema_cls)

        has_key = bool(os.getenv("ANTHROPIC_API_KEY"))
        target_model = model or self.model
        use_anthropic = self.provider == "anthropic" or (
            self.provider == "auto" and has_key and "claude" in target_model.lower()
        )
        if use_anthropic:
            hint = schema_cls.__name__ if schema_cls else ""
            return self._call_anthropic(
                system, user_text, image_b64, schema_hint=hint, model=target_model
            )

        return self._call_ollama(system, user_text, image_b64, schema_cls, model=target_model)

    def ask(self, system: str, user_text: str, **kwargs: Any) -> AICallResult:
        """Serialize scan inference so local models never overlap in memory."""
        with self._lock:
            return self._ask_unlocked(system, user_text, **kwargs)

    def _ask_unlocked(
        self,
        system: str,
        user_text: str,
        *,
        image_b64: str | None = None,
        schema_cls: type[T] | None = None,
        prompt_version: str = "v1",
        task_name: str = "ai_task",
        model_override: str | None = None,
        cache_key_override: str | None = None,
    ) -> AICallResult:
        """Send prompt to model with mandatory ground rules, schema validation, and retry."""
        self.total_prompts += 1
        full_system = build_system_prompt(system if system != GROUND_RULES else None)
        schema_name = schema_cls.__name__ if schema_cls else "raw_json"
        original_image_hash = hashlib.sha256(image_b64.encode()).hexdigest() if image_b64 else None

        # Ensure any image exceeding 1024 (e.g. 1296x1296) is resized before sending
        if image_b64:
            from ..evidence.image import resize_image_crop

            with contextlib.suppress(Exception):
                image_b64, _, _ = resize_image_crop(image_b64, max_longest_side=768)

        target_model = model_override
        if not target_model and image_b64:
            if getattr(self.config, "use_hosted_vision", False) and getattr(
                self.config, "hosted_vision_model", None
            ):
                target_model = self.config.hosted_vision_model
            elif getattr(self.config, "vision_model", None):
                target_model = self.config.vision_model
        if not target_model:
            target_model = self.model

        self.cache_lookups += 1
        schema_context = {
            'cache_version': 3, 'schema_name': schema_name,
            'schema': schema_cls.model_json_schema() if schema_cls else None,
            'prompt_version': prompt_version, 'model': target_model,
            'seed': getattr(self.config, 'ollama_seed', 42),
            'confidence_threshold': getattr(self.config, 'confidence_threshold', 0.85),
            'max_output_tokens': getattr(self.config, 'ai_max_output_tokens', 1500),
            'provider': self.provider,
            'policy_version': 4,
            'rule_fingerprint': self.rule_fingerprint,
            'original_image_hash': original_image_hash,
            'resolved_provider': ('anthropic' if self.provider == 'anthropic' or (
                self.provider == 'auto' and os.getenv('ANTHROPIC_API_KEY')
                and 'claude' in target_model.lower()) else 'ollama'),
            'configuration': ({
                k: getattr(self.config, k, None)
                for k in (
                    'model', 'vision_model', 'use_hosted_vision', 'hosted_vision_model',
                    'ollama_seed', 'confidence_threshold', 'ai_enabled_rules',
                    'ai_max_output_tokens', 'ai_escalation_model',
                )
            } if self.config else {}),
        }
        versioned_schema = json.dumps(schema_context, sort_keys=True, separators=(',', ':'))
        if cache_key_override:
            input_hash = compute_input_hash(
                full_system, json.dumps([cache_key_override, canonical_prompt(user_text)]),
                image_b64,
                versioned_schema
            )
        else:
            input_hash = compute_input_hash(
                full_system,
                user_text,
                image_b64,
                versioned_schema,
            )

        invalidations_before = self.cache_invalidations
        cached_hit = self._read_cache(input_hash, schema_cls, expected_model=target_model,
                                      expected_prompt_version=prompt_version)
        lookup_invalidations = self.cache_invalidations - invalidations_before
        if cached_hit:
            self.cache_hits += 1
            self.models_used.add(cached_hit.model)
            self.recorded_calls.append(
                {
                    "task_name": task_name,
                    "model": cached_hit.model,
                    "prompt_version": cached_hit.prompt_version,
                    "raw_output": cached_hit.raw_output,
                    "parsed_data": cached_hit.data,
                    "confidence": cached_hit.confidence,
                    "retried": False,
                    "latency": 0.0,
                    "cache_hit": 1,
                    'cache_invalidations': lookup_invalidations,
                }
            )
            return cached_hit

        self.cache_misses += 1
        started = perf_counter()
        raw_output = ""
        retried = False
        parsed_data: Any = None
        latency = 0.0
        active_model = target_model
        current_text = user_text
        for attempt in range(2):
            attempt_started = perf_counter()
            request_sent = False
            error: Exception | None = None
            attempt_confidence: float | None = None
            reported_confidence: float | None = None
            raw_output = ""
            parsed_data = None
            if self._transport is not None:
                self._transport.last_usage = None
            try:
                if len(full_system) + len(current_text) > getattr(
                    self.config, 'ai_max_input_characters', 32000
                ):
                    raise AICallBudgetExceeded('Bounded AI input character limit exceeded')
                self._prepare_attempt(target_model)
                if attempt:
                    self.total_retries += 1
                    retried = True
                self.calls_made += 1
                self.requests_sent_to_provider += 1
                self.estimated_spend_dollars += 0.01
                request_sent = True
                self.models_used.add(target_model)
                raw_output = self._invoke_backend(
                    full_system, current_text, image_b64, schema_cls, model=target_model
                )
                cleaned = _extract_json_text(raw_output)
                if schema_cls:
                    parsed_data = schema_cls.model_validate_json(cleaned)
                else:
                    parsed_data = json.loads(cleaned)

                attempt_confidence, reported_confidence = _confidence_values(parsed_data)

                self.successful_responses += 1
                break
            except (
                ValidationError, ValueError, AICallError, OllamaError, AICallBudgetExceeded,
                TimeoutError,
            ) as err:
                error = err
                cause: BaseException | None = err
                timed_out = False
                while cause is not None:
                    timed_out = timed_out or isinstance(cause, TimeoutError) or any(
                        marker in str(cause).lower() for marker in ("timeout", "timed out")
                    )
                    cause = cause.__cause__
                if timed_out:
                    self.timeout_count += 1
                if not request_sent:
                    reason = (
                        "wall_time_budget" if "deadline" in str(err).lower() else
                        "inference_budget" if "inference budget" in str(err).lower() else
                        "input_size" if "input character" in str(err).lower() else
                        "spend_budget" if "spend cap" in str(err).lower() else
                        "provider_preflight"
                    )
                    self.blocked_reason_distribution[reason] = (
                        self.blocked_reason_distribution.get(reason, 0) + 1
                    )
                if attempt < 1 and request_sent and not isinstance(
                    err, (OllamaModelUnavailable, AICallBudgetExceeded)
                ):
                    current_text = (
                        f"{user_text}\n\nYour previous response was invalid. "
                        "Return ONLY valid JSON matching the schema precisely. No commentary."
                    )
                    continue
                self.total_failures += 1
                raw_preview = (raw_output or "")[:500].replace("\n", "\\n")
                if raw_preview:
                    LOGGER.warning(
                        "AI task %s failed (%s): raw_output[:500]=%r",
                        task_name,
                        type(err).__name__,
                        raw_preview,
                    )
                else:
                    LOGGER.warning("AI task %s failed: %s", task_name, type(err).__name__)
                if isinstance(err, AICallBudgetExceeded):
                    raise
                raise AICallError(
                    f"Model failed to produce valid JSON schema: {type(err).__name__}"
                ) from err
            finally:
                attempt_latency = perf_counter() - attempt_started
                latency += attempt_latency
                if request_sent:
                    self.total_inference_seconds += attempt_latency
                    self.per_request_latency.append(attempt_latency)
                    self.model_init_seconds.setdefault(target_model, attempt_latency)
                self.recorded_calls.append({
                    "task_name": task_name, "model": target_model,
                    "prompt_version": prompt_version,
                    "raw_output": raw_output,
                    "parsed_data": parsed_data if not error else {
                        "error_type": type(error).__name__, "request_sent": request_sent,
                        "timed_out": timed_out,
                    },
                    "confidence": attempt_confidence if not error else None,
                    "retried": attempt > 0, "latency": attempt_latency, "cache_hit": 0,
                    "final_state": "AI_ERROR" if error else "COMPLETED",
                    "request_sent": request_sent,
                    "cache_lookup": attempt == 0,
                    "block_reason": reason if error and not request_sent else None,
                    'token_usage': (getattr(self._transport, 'last_usage', None)
                                    if request_sent else None),
                    'cache_invalidations': lookup_invalidations if attempt == 0 else 0,
                })

        confidence = attempt_confidence

        # Optional escalation shares the exact same deadline and attempt cap.
        if (confidence is not None and confidence < 0.75
                and self.escalate_model and self.escalate_model != target_model):
            try:
                escalated = self.ask(
                    system, user_text, image_b64=image_b64, schema_cls=schema_cls,
                    model_override=self.escalate_model,
                    prompt_version=prompt_version, task_name=f"{task_name}:escalation",
                )
                parsed_data, confidence = escalated.data, escalated.confidence
                reported_confidence = escalated.model_reported_confidence
                raw_output, active_model = escalated.raw_output, escalated.model
            except (AICallError, AICallBudgetExceeded):
                LOGGER.debug("Tier-2 model escalation unavailable; retaining first assessment")

        self.models_used.add(active_model)

        result = AICallResult(
            data=parsed_data,
            model=active_model,
            prompt_version=prompt_version,
            input_hash=input_hash,
            confidence=confidence,
            created_at=datetime.now(UTC).isoformat(),
            latency_seconds=perf_counter() - started,
            raw_output=raw_output,
            cached=False,
            retried=retried,
            model_reported_confidence=reported_confidence,
        )
        self._write_cache(input_hash, result)

        return result

    def get_telemetry_summary(self) -> dict[str, Any]:
        """Return standardized telemetry metrics for reporting and reconciliation."""
        return {
            "cache_lookups": self.cache_lookups,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "cache_invalidations": self.cache_invalidations,
            "requests_sent_to_provider": self.requests_sent_to_provider,
            "inference_attempts": self.requests_sent_to_provider,
            "calls_made": self.calls_made,
            "successful_responses": self.successful_responses,
            "total_retries": self.total_retries,
            "total_failures": self.total_failures,
            "timeout_count": self.timeout_count,
            "summed_latency_seconds": round(self.total_inference_seconds, 3),
            "models_used": sorted(list(self.models_used)),
            "grouped_reuse_count": self.grouped_reuse_count,
            "blocked_reason_distribution": dict(self.blocked_reason_distribution),
        }

    def persist_recorded_calls(
        self,
        conn: sqlite3.Connection,
        scan_id: int,
    ) -> int:
        """Persist recorded thread-safe inference executions into ai_runs table."""
        count = 0
        for idx, call in enumerate(self.recorded_calls):
            if idx in self._persisted_call_indices:
                continue
            try:
                parsed_data = call["parsed_data"]
                parsed_dict = (
                    parsed_data.model_dump()
                    if hasattr(parsed_data, "model_dump_json")
                    else dict(parsed_data or {})
                )
                parsed_dict["_audit"] = {
                    "request_sent": bool(call.get("request_sent", not call.get("cache_hit"))),
                    "model_reported_confidence": parsed_dict.get("confidence"),
                    'token_usage': call.get('token_usage'),
                    'cache_invalidations': call.get('cache_invalidations', 0),
                    'cache_lookup': call.get('cache_lookup', True),
                    'block_reason': call.get('block_reason'),
                }
                parsed_str = json.dumps(parsed_dict)
                conn.execute(
                    """
                    INSERT INTO ai_runs (
                        scan_id, analyzer, rule_id, model_name, prompt_version,
                        raw_model_output, parsed_decision, confidence, final_state,
                        retried, cache_hit, latency_seconds
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        scan_id,
                        call["task_name"],
                        call["task_name"],
                        call["model"],
                        call["prompt_version"],
                        call["raw_output"]
                        if getattr(self.config, "evaluation_mode", False) else None,
                        parsed_str,
                        call["confidence"],
                        call.get("final_state") or str(
                            getattr(parsed_data, "verdict", "COMPLETED")
                        ),
                        1 if call["retried"] else 0,
                        1 if call.get("cache_hit") else 0,
                        call["latency"],
                    ),
                )
                self._persisted_call_indices.add(idx)
                count += 1
            except Exception as exc:
                LOGGER.debug("Failed saving ai_runs: %s", exc)
        conn.commit()
        return count

    def ask_batch(
        self,
        requests: list[dict[str, Any]],
        *,
        prompt_version: str = "v1",
    ) -> list[AICallResult]:
        """Process a sequence or batch of prompt requests sequentially."""
        results: list[AICallResult] = []
        for req in requests:
            res = self.ask(
                system=req.get("system", ""),
                user_text=req["user_text"],
                image_b64=req.get("image_b64"),
                schema_cls=req.get("schema_cls"),
                prompt_version=prompt_version,
                task_name=req.get("task_name", "batch_task"),
            )
            results.append(res)
        return results
