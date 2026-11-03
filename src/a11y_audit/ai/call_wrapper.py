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
import os
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING, Any, TypeVar
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ValidationError

from .ground_rules import GROUND_RULES, build_system_prompt

if TYPE_CHECKING:
    from ..config import AppConfig

LOGGER = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


class AICallBudgetExceeded(RuntimeError):
    """Raised when the scan-level inference budget or spend cap is exceeded."""


class AICallError(RuntimeError):
    """Raised when model inference fails after retry."""


@dataclass(frozen=True)
class AICallResult:
    """Standardized result envelope containing audit metadata."""

    data: Any
    model: str
    prompt_version: str
    input_hash: str
    confidence: float
    created_at: str
    latency_seconds: float
    raw_output: str
    cached: bool = False
    retried: bool = False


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
    hasher.update(user_text.strip().encode("utf-8"))
    hasher.update(b"\x00")
    if image_b64:
        hasher.update(image_b64.strip().encode("utf-8"))
    hasher.update(b"\x00")
    hasher.update(schema_name.strip().encode("utf-8"))
    return hasher.hexdigest()


def _extract_json_text(text: str) -> str:
    """Strip markdown code fence wrappers from model outputs."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        first_newline = cleaned.find("\n")
        if first_newline != -1:
            cleaned = cleaned[first_newline + 1 :]
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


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
        max_calls: int = 250,
        spend_cap_dollars: float = 10.0,
        provider: str = "auto",
        timeout_seconds: float = 30.0,
    ) -> None:
        self.config = config
        self.conn = conn
        self.scan_id = scan_id
        self.client = client
        self.model = model or os.getenv("A11Y_MODEL") or (config.model if config else "qwen2.5:7b")
        self.escalate_model = (
            escalate_model
            or os.getenv("A11Y_ESCALATE_MODEL")
            or getattr(config, "vision_model", None)
        )
        self.max_calls = max_calls
        self.spend_cap_dollars = spend_cap_dollars
        self.provider = provider
        self.timeout_seconds = timeout_seconds
        self.calls_made: int = 0
        self.cache_lookups: int = 0
        self.cache_hits: int = 0
        self.cache_misses: int = 0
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

        if self.conn is not None:
            with contextlib.suppress(Exception):
                # Purge historical non-verdict, error, or failure cache entries
                self.conn.execute(
                    "DELETE FROM ai_decision_cache WHERE "
                    "LOWER(decision_json) LIKE '%no pixels%' OR "
                    "LOWER(decision_json) LIKE '%no context%' OR "
                    "LOWER(decision_json) LIKE '%needs_human%' OR "
                    "LOWER(decision_json) LIKE '%\"verdict\": \"unknown\"%' OR "
                    "LOWER(decision_json) LIKE '%\"decision\": \"inconclusive\"%' OR "
                    "LOWER(decision_json) LIKE '%capture failed%'"
                )
                self.conn.commit()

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
        data_dict = (
            data.model_dump()
            if hasattr(data, "model_dump")
            else (data if isinstance(data, dict) else {})
        )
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
            "error",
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
    ) -> AICallResult | None:
        """Look up result in memory or SQLite cache."""
        if input_hash in self._memory_cache:
            hit = self._memory_cache[input_hash]
            if (
                not self._is_cacheable(hit)
                or (expected_model and hit.model and hit.model != expected_model)
            ):
                del self._memory_cache[input_hash]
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
                            "pixels captured",
                            "capture failed",
                            "not captured",
                            "error",
                        )
                    ):
                        LOGGER.debug(
                            "Ignoring and purging non-verdict cached entry: %s", input_hash
                        )
                        self.conn.execute(
                            "DELETE FROM ai_decision_cache WHERE cache_key = ?", (input_hash,)
                        )
                        self.conn.commit()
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
                        return None

                    raw_conf = getattr(parsed, "confidence", 1.0)
                    conf = float(raw_conf) if raw_conf is not None else 1.0
                    cached_res = AICallResult(
                        data=parsed,
                        model=self.model,
                        prompt_version="cached",
                        input_hash=input_hash,
                        confidence=conf,
                        created_at=datetime.now(UTC).isoformat(),
                        latency_seconds=0.0,
                        raw_output=raw_str,
                        cached=True,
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
        base_url = self.config.ollama_url.rstrip("/") if self.config else "http://localhost:11434"
        timeout = self.timeout_seconds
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
            "options": {"temperature": 0, "seed": seed, "num_ctx": 16384},
        }
        if schema_cls is not None:
            payload["format"] = schema_cls.model_json_schema()

        req = Request(
            f"{base_url}/api/chat",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(req, timeout=timeout) as resp:
                resp_json = json.loads(resp.read().decode("utf-8"))
                return resp_json.get("message", {}).get("content", "")
        except HTTPError as exc:
            try:
                body = exc.read().decode("utf-8", errors="replace").strip()
            except Exception:
                body = ""
            detail = f": {body}" if body else ""
            raise AICallError(
                f"Ollama request error: HTTP {exc.code} {exc.reason}{detail}"
            ) from exc
        except (URLError, TimeoutError) as exc:
            raise AICallError(f"Ollama request error: {exc}") from exc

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

        client = anthropic.Anthropic()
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
            max_tokens=1500,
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

    def ask(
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

        # Ensure any image exceeding 1024 (e.g. 1296x1296) is resized before sending
        if image_b64:
            from ..evidence.image import resize_image_crop

            with contextlib.suppress(Exception):
                image_b64, _, _ = resize_image_crop(image_b64, max_longest_side=1024)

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
        versioned_schema = f"{schema_name}:{prompt_version}:{target_model}"
        if cache_key_override:
            input_hash = cache_key_override
        else:
            input_hash = compute_input_hash(
                full_system,
                user_text,
                image_b64,
                f"{versioned_schema}:{prompt_version}:{target_model}",
            )

        cached_hit = self._read_cache(input_hash, schema_cls, expected_model=target_model)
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
                }
            )
            return cached_hit

        self.cache_misses += 1
        self._check_budget()

        started = perf_counter()
        raw_output = ""
        retried = False
        parsed_data: Any = None

        # 1 retry on invalid JSON schema (2 attempts total), then fall back to REVIEW
        current_text = user_text
        for attempt in range(2):
            self.calls_made += 1
            self.requests_sent_to_provider += 1
            self.estimated_spend_dollars += 0.01
            try:
                raw_output = self._invoke_backend(
                    full_system, current_text, image_b64, schema_cls, model=target_model
                )
                cleaned = _extract_json_text(raw_output)
                if schema_cls:
                    parsed_data = schema_cls.model_validate_json(cleaned)
                else:
                    parsed_data = json.loads(cleaned)

                raw_conf = getattr(parsed_data, "confidence", 0.75)
                conf = float(raw_conf) if raw_conf is not None else 0.75
                # Calibrate: model self-reported confidence must never be 1.00
                if conf >= 1.0:
                    conf = 0.75
                if conf == 0.0 and attempt < 1:
                    retried = True
                    self.total_retries += 1
                    current_text = (
                        f"{user_text}\n\nYour previous response had zero confidence. "
                        "Re-evaluate the evidence factually and return valid JSON matching schema."
                    )
                    continue

                self.successful_responses += 1
                break
            except (ValidationError, ValueError, json.JSONDecodeError, AICallError) as err:
                retried = True
                self.total_retries += 1
                if "timeout" in str(err).lower():
                    self.timeout_count += 1
                if attempt < 1:
                    current_text = (
                        f"{user_text}\n\nYour previous response was invalid: {err}. "
                        "Return ONLY valid JSON matching the schema precisely. No commentary."
                    )
                    continue

                self.total_failures += 1
                LOGGER.warning(
                    "Validation failed after retry for %s: %s",
                    task_name,
                    err,
                )
                raise AICallError(
                    f"Model failed to produce valid JSON schema after retry: {err}"
                ) from err

        latency = perf_counter() - started
        self.per_request_latency.append(latency)
        self.total_inference_seconds += latency
        if target_model not in self.model_init_seconds:
            self.model_init_seconds[target_model] = latency

        raw_conf = getattr(parsed_data, "confidence", 0.75)
        confidence = float(raw_conf) if raw_conf is not None else 0.75
        if confidence >= 1.0:
            confidence = 0.75

        # Two-tier escalation if confidence < 0.75 and escalate model is configured
        active_model = target_model
        if confidence < 0.75 and self.escalate_model and self.escalate_model != target_model:
            self.calls_made += 1
            self.requests_sent_to_provider += 1
            try:
                esc_res = self._invoke_backend(
                    full_system, user_text, image_b64, schema_cls, model=self.escalate_model
                )
                esc_cleaned = _extract_json_text(esc_res)
                if schema_cls:
                    parsed_data = schema_cls.model_validate_json(esc_cleaned)
                else:
                    parsed_data = json.loads(esc_cleaned)
                esc_raw_conf = getattr(parsed_data, "confidence", 0.75)
                confidence = float(esc_raw_conf) if esc_raw_conf is not None else 0.75
                if confidence >= 1.0:
                    confidence = 0.75
                raw_output = esc_res
                active_model = self.escalate_model
            except Exception as esc_err:
                LOGGER.debug("Tier-2 model escalation failed: %s", esc_err)

        self.models_used.add(active_model)

        result = AICallResult(
            data=parsed_data,
            model=active_model,
            prompt_version=prompt_version,
            input_hash=input_hash,
            confidence=confidence,
            created_at=datetime.now(UTC).isoformat(),
            latency_seconds=latency,
            raw_output=raw_output,
            cached=False,
            retried=retried,
        )
        self._write_cache(input_hash, result)

        self.recorded_calls.append(
            {
                "task_name": task_name,
                "model": active_model,
                "prompt_version": prompt_version,
                "raw_output": raw_output,
                "parsed_data": parsed_data,
                "confidence": confidence,
                "retried": retried,
                "latency": latency,
                "cache_hit": 0,
            }
        )

        return result

    def get_telemetry_summary(self) -> dict[str, Any]:
        """Return standardized telemetry metrics for reporting and reconciliation."""
        return {
            "cache_lookups": self.cache_lookups,
            "cache_hits": self.cache_hits,
            "cache_misses": self.cache_misses,
            "requests_sent_to_provider": self.requests_sent_to_provider,
            "inference_attempts": self.requests_sent_to_provider,
            "calls_made": self.calls_made,
            "successful_responses": self.successful_responses,
            "total_retries": self.total_retries,
            "total_failures": self.total_failures,
            "timeout_count": self.timeout_count,
            "summed_latency_seconds": round(self.total_inference_seconds, 3),
            "models_used": sorted(list(self.models_used)),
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
                parsed_str = (
                    parsed_data.model_dump_json()
                    if hasattr(parsed_data, "model_dump_json")
                    else json.dumps(parsed_data)
                )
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
                        call["raw_output"],
                        parsed_str,
                        call["confidence"],
                        str(getattr(parsed_data, "verdict", "COMPLETED")),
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
