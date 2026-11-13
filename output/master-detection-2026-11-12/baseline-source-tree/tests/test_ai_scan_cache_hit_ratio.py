"""Test running an AI scan twice and asserting cache hit ratio > 80% on the second run."""

from __future__ import annotations

import http.server
import json
import threading
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from a11y_audit import safety
from a11y_audit.ai.call_wrapper import AICallWrapper
from a11y_audit.ai.ollama_client import OllamaClient
from a11y_audit.config import load_config
from a11y_audit.remediation.suggest import RemediationSuggestion
from a11y_audit.scan import run_scan

FIXTURES_DIR = (Path(__file__).parent / "fixtures").resolve()


class FixtureHttpHandler(http.server.SimpleHTTPRequestHandler):
    """Serve static fixture files from tests/fixtures/."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=str(FIXTURES_DIR), **kwargs)

    def log_message(self, format: str, *args: Any) -> None:
        """Suppress noisy HTTP server logs."""


@pytest.fixture()
def fixture_server():
    """Start a thread-backed HTTP server serving tests/fixtures/."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FixtureHttpHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


def test_ai_scan_twice_cache_hit_ratio_greater_than_80(
    fixture_server: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run an AI-enabled scan twice against the same database.

    Assert cache hit ratio > 80% on run 2.
    """
    monkeypatch.setattr(
        safety,
        "resolve_and_check_host",
        lambda hostname: hostname in {"127.0.0.1", "localhost"},
    )
    db_path = tmp_path / "shared_ai_scan.db"
    out_dir1 = tmp_path / "scan1_out"
    out_dir2 = tmp_path / "scan2_out"

    cfg = load_config()
    cfg.database_path = str(db_path)
    cfg.ai_analysis_enabled = True
    cfg.page_delay_seconds = 0.0
    cfg.max_pages_per_site = 2

    target_url = f"http://127.0.0.1:{fixture_server}/ai_cache_fixture.html"
    authorized = {"127.0.0.1", "localhost"}

    def mock_invoke_backend(
        self,
        system_prompt,
        user_prompt,
        image_b64=None,
        schema_cls=None,
        model=None,
        **kwargs,
    ):
        if schema_cls and getattr(schema_cls, "__name__", "") == "ImageAnalysisVerdict":
            return json.dumps(
                {
                    "verdict": "informative",
                    "confidence": 0.92,
                    "suggested_alt": "Company emblem",
                    "reason": "Graphic conveys corporate identity.",
                    "uses_visible_evidence": True,
                }
            )
        if schema_cls is RemediationSuggestion:
            return mock_suggest(self, system_prompt, user_prompt).model_dump_json()
        # Default triage verdict
        return json.dumps(
            {
                "verdict": "confirmed",
                "confidence": 0.95,
                "reason": "Clear accessibility barrier confirmed by contextual inspection.",
                "missing_evidence": None,
                "suggested_severity": "medium",
            }
        )

    def mock_suggest(self, system_prompt: str, user_prompt: str) -> RemediationSuggestion:
        return RemediationSuggestion(
            root_cause="Element missing accessible label.",
            recommended_change="Add descriptive label or text.",
            before_code="<button></button>",
            after_code="<button>Submit</button>",
            implementation_instructions="Update markup.",
            validation_criteria=["Verify accessible name."],
        )

    # RUN 1: AI scan populates SQLite ai_cache table
    with (
        patch.object(AICallWrapper, "_invoke_backend", mock_invoke_backend),
        patch.object(AICallWrapper, "_prepare_attempt", lambda self, model: self._check_budget()),
        patch.object(OllamaClient, "unload"),
    ):
        result1 = run_scan(
            urls=[target_url],
            config=cfg,
            authorized=authorized,
            output_dir=out_dir1,
            no_ai=False,
            clean=False,
        )

    assert result1 is not None
    assert result1.ai_stats is not None
    # Run 1 should have made AI calls that were stored in cache
    assert result1.ai_stats.cache_misses > 0 or result1.ai_stats.llm_calls > 0

    # RUN 2: Re-run scan on same URL using the SAME database
    with (
        patch.object(AICallWrapper, "_invoke_backend", mock_invoke_backend),
        patch.object(AICallWrapper, "_prepare_attempt", lambda self, model: self._check_budget()),
        patch.object(OllamaClient, "unload"),
    ):
        result2 = run_scan(
            urls=[target_url],
            config=cfg,
            authorized=authorized,
            output_dir=out_dir2,
            no_ai=False,
            clean=False,
        )

    assert result2 is not None
    assert result2.ai_stats is not None

    stats2 = result2.ai_stats
    # Assert cache hit ratio on run 2 exceeds 80% (target > 80%)
    assert stats2.cache_hit_ratio > 0.80, (
        f"Expected cache hit ratio > 0.80 on run 2, got {stats2.cache_hit_ratio:.2f} "
        f"({stats2.cache_hits} hits / {stats2.cache_lookups} lookups)"
    )
    assert stats2.cache_hits > 0
    assert stats2.calls_made == 0
