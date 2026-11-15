"""Bounded real local transport/schema/persistent-cache test, not an accuracy test."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter

from a11y_audit.ai.call_wrapper import AICallWrapper, summarize_persisted_calls
from a11y_audit.config import AppConfig
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.provenance import engine_provenance
from a11y_audit.remediation.suggest import RemediationSuggestion


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    config = AppConfig(
        database_path=str(args.output / "smoke.db"),
        model=args.model,
        ai_max_inference_calls=1,
        ai_budget_seconds=100,
        ollama_timeout_seconds=45,
        ollama_cold_start_timeout_seconds=90,
        ai_max_output_tokens=400,
    )
    expected = {
        "root_cause": "Fixture context requires review",
        "recommended_change": "Review the fixture context",
        "before_code": "",
        "after_code": "",
        "implementation_instructions": "Inspect the recorded fixture context",
        "validation_criteria": ["Check the fixture context"],
    }
    records, error = [], None
    with init_db(config.database_path) as conn:
        scan = repo.create_scan(
            conn, ["https://fixture.test/"], config.model_dump(), str(args.output)
        )
        for phase in ("provider", "persistent_cache"):
            caller = AICallWrapper(config, conn=conn, scan_id=scan)
            started = perf_counter()
            try:
                result = caller.ask(
                    "Return the supplied synthetic fixture as structured output. "
                    "Do not invent browser observations or repairs.",
                    json.dumps(expected),
                    schema_cls=RemediationSuggestion,
                    prompt_version="engineering-transport-smoke-v1",
                    task_name="transport_smoke",
                )
                records.append(
                    {
                        "phase": phase,
                        "cached": result.cached,
                        "model": result.model,
                        "input_hash": result.input_hash,
                        "output": result.data.model_dump(),
                        "runtime_seconds": round(perf_counter() - started, 3),
                        "telemetry": caller.get_telemetry_summary(),
                    }
                )
            except Exception as exc:
                error = {"type": type(exc).__name__, "message": str(exc)}
                break
            finally:
                caller.persist_recorded_calls(conn, scan)
                caller.unload()
        telemetry = summarize_persisted_calls(conn, scan)
    passed = (
        error is None
        and len(records) == 2
        and records[0]["cached"] is False
        and records[1]["cached"] is True
        and records[0]["input_hash"] == records[1]["input_hash"]
        and telemetry["requests_sent_to_provider"] == 1
        and telemetry["cache_hits"] == 1
        and telemetry["failed_attempts"] == 0
    )
    payload = {
        "schema_version": 1,
        "passed": passed,
        "error": error,
        "purpose": __doc__,
        "engine_provenance": engine_provenance(),
        "records": records,
        "persisted_telemetry": telemetry,
    }
    (args.output / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps({"passed": passed, "error": error, "telemetry": telemetry}))
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
