"""Small, schema-constrained HTTP client for a local Ollama server."""

import json
import threading
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..config import AppConfig
from .schemas import AIDecision


class OllamaError(RuntimeError):
    """Raised when Ollama cannot return a usable response."""


class OllamaModelUnavailable(OllamaError):
    """The requested local model is absent; retrying cannot repair this."""


@dataclass(frozen=True)
class DecisionResponse:
    """Validated decision plus telemetry from one model request sequence."""

    decision: AIDecision
    original_decision: AIDecision
    model_name: str
    raw_output: str | None
    malformed: bool
    retried: bool
    latency_seconds: float


def _schema() -> dict[str, Any]:
    """Return the JSON schema sent to Ollama's structured-output option."""
    return AIDecision.model_json_schema()


@dataclass
class OllamaClient:
    """Client for sequential text/vision model inference."""

    config: AppConfig
    _active_model: str | None = None
    first_request_latency: dict[str, float] | None = None
    suggestion_calls: int = 0
    suggestion_elapsed_seconds: float = 0.0

    def __post_init__(self) -> None:
        """Initialize per-model first-request timing."""
        if self.first_request_latency is None:
            self.first_request_latency = {}
        self._installed_models: set[str] | None = None
        self._catalog_error: str | None = None
        self._unavailable_models: set[str] = set()
        self._loaded_models: set[str] = set()
        self._lock = threading.RLock()

    def ensure_model(self, model: str, *, timeout: float | None = None) -> None:
        """Check installed models once per client without downloading anything."""
        if model in self._unavailable_models:
            raise OllamaModelUnavailable(f"Configured Ollama model is unavailable: {model}")
        if not self.config.ai_model_preflight:
            return
        with self._lock:
            if self._catalog_error:
                raise OllamaError(self._catalog_error)
            if self._installed_models is None:
                request = Request(f"{self.config.ollama_url.rstrip('/')}/api/tags")
                try:
                    request_timeout = timeout or self.config.ollama_timeout_seconds
                    with urlopen(request, timeout=request_timeout) as r:
                        payload = json.loads(r.read().decode("utf-8"))
                    models = payload["models"]
                    if not isinstance(models, list):
                        raise ValueError("Invalid model catalog")
                    self._installed_models = {
                        str(item.get("name") or item.get("model"))
                        for item in models if isinstance(item, dict)
                    }
                except (HTTPError, URLError, TimeoutError, ValueError, KeyError) as exc:
                    self._catalog_error = "Ollama model preflight failed"
                    raise OllamaError(self._catalog_error) from exc
            names = {model, f"{model}:latest"} if ":" not in model else {model}
            if not names.intersection(self._installed_models):
                self._unavailable_models.add(model)
                raise OllamaModelUnavailable(f"Configured Ollama model is unavailable: {model}")

    def prepare_model(self, model: str, *, timeout: float | None = None) -> None:
        """Preflight and unload the previous model before starting another."""
        with self._lock:
            self.ensure_model(model, timeout=timeout)
            if self._active_model and self._active_model != model:
                self.unload(timeout=timeout)

    def request_content(self, payload: dict[str, Any], *, timeout: float) -> str:
        """Send one inference attempt; callers own retries and scan budgets."""
        with self._lock:
            model = str(payload["model"])
            self._active_model = model
            response = self._post("/api/chat", payload, timeout=timeout)
            self._loaded_models.add(model)
            content = response.get("message", {}).get("content")
            if not isinstance(content, str):
                raise OllamaError("Ollama response has no text content")
            return content

    def _post(
        self, endpoint: str, payload: dict[str, Any], *, timeout: float | None = None
    ) -> dict[str, Any]:
        """POST JSON to Ollama and decode its JSON response."""
        request = Request(
            f"{self.config.ollama_url.rstrip('/')}{endpoint}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            request_timeout = timeout or self.config.ollama_timeout_seconds
            with urlopen(request, timeout=request_timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if exc.code == 404 and payload.get("model"):
                self._unavailable_models.add(str(payload["model"]))
                raise OllamaModelUnavailable(
                    f"Configured Ollama model is unavailable: {payload['model']}"
                ) from exc
            raise OllamaError(f"Ollama HTTP request failed ({exc.code})") from exc
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise OllamaError(f"Ollama request failed: {exc}") from exc

    def unload(self, model: str | None = None, *, timeout: float | None = None) -> None:
        """Unload a model from Ollama memory using ``keep_alive=0``."""
        target = model or self._active_model
        if target:
            self._post(
                "/api/chat",
                {"model": target, "messages": [], "keep_alive": 0},
                timeout=timeout,
            )
            if target == self._active_model:
                self._active_model = None
            self._loaded_models.discard(target)

    def _activate(self, model: str) -> None:
        """Unload the previous model before switching models."""
        self.prepare_model(model)
        self._active_model = model

    def _request_decision(
        self,
        model: str,
        system_prompt: str,
        user_prompt: str,
    ) -> DecisionResponse:
        """Request and validate one decision, including one bounded retry."""
        started = perf_counter()
        self._activate(model)
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": _schema(),
            "stream": False,
            "keep_alive": "5m",
            "options": {"temperature": 0, "seed": self.config.ollama_seed},
        }
        last_error: Exception | None = None
        raw_output: str | None = None
        for attempt in range(2):
            try:
                response = self._post(
                    "/api/chat", payload,
                    timeout=(self.config.ollama_cold_start_timeout_seconds
                             if model not in self._loaded_models
                             else self.config.ollama_timeout_seconds),
                )
                self._loaded_models.add(model)
            except OllamaError as exc:
                last_error = exc
                if attempt == 0 and not isinstance(exc, OllamaModelUnavailable):
                    continue
                break
            content = response.get("message", {}).get("content", "")
            raw_output = content
            try:
                result = DecisionResponse(
                    decision=AIDecision.model_validate_json(content),
                    original_decision=AIDecision.model_validate_json(content),
                    model_name=model,
                    raw_output=content,
                    malformed=attempt > 0,
                    retried=attempt > 0,
                    latency_seconds=perf_counter() - started,
                )
                if model not in self.first_request_latency:
                    self.first_request_latency[model] = result.latency_seconds
                return result
            except (TypeError, ValueError) as exc:
                last_error = exc
                if attempt == 0:
                    payload["messages"].append(
                        {
                            "role": "user",
                            "content": (
                                "Your previous response was invalid. Return only valid JSON "
                                "matching the supplied schema."
                            ),
                        }
                    )
        result = DecisionResponse(
            decision=AIDecision(
                decision="INCONCLUSIVE",
                confidence=0.0,
                criterion="unknown",
                severity="INFO",
                reason=f"Model call failed or malformed output after retry: {last_error}",
                evidence_refs=[],
                evidence=[],
                remediation={"description": "Manual review required.", "code": None},
            ),
            original_decision=AIDecision(
                decision="INCONCLUSIVE",
                confidence=0.0,
                criterion="unknown",
                severity="INFO",
                reason=f"Malformed Ollama output after one retry: {last_error}",
                evidence_refs=[],
                evidence=[],
                remediation={"description": "Manual review required.", "code": None},
            ),
            model_name=model,
            raw_output=raw_output,
            malformed=True,
            retried=True,
            latency_seconds=perf_counter() - started,
        )
        if model not in self.first_request_latency:
            self.first_request_latency[model] = result.latency_seconds
        return result

    def decide_with_metadata(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        vision: bool = False,
    ) -> DecisionResponse:
        """Run a decision and return both the result and evaluation telemetry."""
        model = self.config.vision_model if vision else self.config.model
        if not model:
            raise OllamaError("No vision model is configured.")
        response = self._request_decision(model, system_prompt, user_prompt)
        thresholded = response.decision.with_confidence_threshold(self.config.confidence_threshold)
        return DecisionResponse(
            decision=thresholded,
            original_decision=response.original_decision,
            model_name=response.model_name,
            raw_output=response.raw_output,
            malformed=response.malformed,
            retried=response.retried,
            latency_seconds=response.latency_seconds,
        )

    def decide(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        vision: bool = False,
    ) -> AIDecision:
        """Run a text or vision decision and apply the configured confidence gate."""
        model = self.config.vision_model if vision else self.config.model
        if not model:
            raise OllamaError("No vision model is configured.")
        return self.decide_with_metadata(system_prompt, user_prompt, vision=vision).decision

    def suggest(self, system_prompt: str, user_prompt: str):
        """Request a schema-validated recommendation using the configured text model."""
        from ..remediation.suggest import RemediationSuggestion

        started = perf_counter()
        self.suggestion_calls += 1
        self._activate(self.config.model)
        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "format": RemediationSuggestion.model_json_schema(),
            "stream": False,
            "keep_alive": "5m",
            "options": {"temperature": 0, "seed": self.config.ollama_seed},
        }
        try:
            for attempt in range(2):
                response = self._post("/api/chat", payload)
                content = response.get("message", {}).get("content", "")
                try:
                    return RemediationSuggestion.model_validate_json(content)
                except (TypeError, ValueError):
                    if attempt == 0:
                        payload["messages"].append(
                            {
                                "role": "user",
                                "content": "Return only valid JSON matching the supplied schema.",
                            }
                        )
            return None
        finally:
            self.suggestion_elapsed_seconds += perf_counter() - started
