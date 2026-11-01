"""Small, schema-constrained HTTP client for a local Ollama server."""

import json
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..config import AppConfig
from .schemas import AIDecision


class OllamaError(RuntimeError):
    """Raised when Ollama cannot return a usable response."""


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

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        """POST JSON to Ollama and decode its JSON response."""
        request = Request(
            f"{self.config.ollama_url.rstrip('/')}{endpoint}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.config.ollama_timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise OllamaError(f"Ollama request failed: {exc}") from exc

    def unload(self, model: str | None = None) -> None:
        """Unload a model from Ollama memory using ``keep_alive=0``."""
        target = model or self._active_model
        if target:
            self._post(
                "/api/chat",
                {"model": target, "messages": [], "keep_alive": 0},
            )
            if target == self._active_model:
                self._active_model = None

    def _activate(self, model: str) -> None:
        """Unload the previous model before switching models."""
        if self._active_model and self._active_model != model:
            self.unload()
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
                response = self._post("/api/chat", payload)
            except OllamaError as exc:
                last_error = exc
                if attempt == 0:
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
