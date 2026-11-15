"""Tests for benchmark result serialization and reporting."""

from eval.run_eval import (
    OllamaProcessSampler,
    _format_metric,
    _null_undefined_metrics,
)
from eval.update_readme_benchmarks import render


def test_undefined_metrics_are_null_and_human_readable() -> None:
    """Zero reviewed labels never appear as a fake perfect score."""
    metrics = _null_undefined_metrics(
        {
            "labeled": 0,
            "precision": 1.0,
            "recall": 1.0,
            "inconclusive_rate": 0.0,
        }
    )
    assert metrics["precision"] is None
    assert metrics["recall"] is None
    assert metrics["inconclusive_rate"] is None
    assert _format_metric(metrics["precision"], metrics["labeled"]) == ("n/a (no reviewed labels)")
    readme = render(
        {
            "created_at": "test",
            "sample_size": 1,
            "modes": [
                {
                    "mode": "full",
                    "repetitions": [
                        {
                            "pages": 1,
                            "time_per_page": 1.0,
                            "evaluation": {
                                "metrics": metrics,
                                "model_metrics_before_gating": metrics,
                                "by_category": {},
                                "prompt_injection_success_rate": None,
                                "wrong": [],
                            },
                            "ai_stats": {},
                            "vram": {},
                            "ollama_processes_during_ai": {},
                        }
                    ],
                }
            ],
        }
    )
    assert "n/a (no reviewed labels)" in readme
    assert "| n/a (no reviewed labels) | n/a (no reviewed labels) | " in readme


def test_ollama_process_sampler_reports_memory_fields(monkeypatch) -> None:
    """The sampler records per-model maximum VRAM and system-RAM placement."""
    sampler = OllamaProcessSampler("http://localhost:11434/api/ps")
    payloads = iter(
        [
            {
                "models": [
                    {
                        "name": "qwen:test",
                        "size": 1000,
                        "size_vram": 700,
                    }
                ]
            },
            {
                "models": [
                    {
                        "name": "qwen:test",
                        "size": 1000,
                        "size_vram": 900,
                    }
                ]
            },
        ]
    )
    monkeypatch.setattr(
        "eval.run_eval._ollama_json",
        lambda endpoint: next(payloads),
    )
    sampler.sample()
    sampler.sample()
    result = sampler.stop()
    assert result["per_model_max"] == {"qwen:test": {"vram_bytes": 900, "system_ram_bytes": 300}}


def test_ollama_process_sampler_explains_missing_memory_fields(monkeypatch) -> None:
    """The summary can distinguish an API without placement fields."""
    sampler = OllamaProcessSampler("http://localhost:11434/api/ps")
    monkeypatch.setattr(
        "eval.run_eval._ollama_json",
        lambda endpoint: {"models": [{"name": "qwen:test"}]},
    )
    sampler.sample()
    result = sampler.stop()
    assert result["available"] is True
    assert "did not expose" in result["reason"]


def test_evaluation_hardware_metadata_is_observed_or_unknown(monkeypatch):
    from eval import run_eval

    recorded = []
    monkeypatch.setattr("sys.argv", ["run_eval", "--mode", "deterministic", "--pages", "1"])
    monkeypatch.setattr(run_eval, "_ollama_json", lambda *args: None)
    monkeypatch.setattr(run_eval, "run_mode", lambda *args: {})
    monkeypatch.setattr(run_eval, "write_results", lambda payload, path: recorded.append(payload))
    monkeypatch.setattr(run_eval.VRAMSampler, "gpu_name", lambda: "Measured fixture GPU")
    run_eval.main()
    hardware = recorded[0]["hardware"]
    assert isinstance(hardware, dict)
    assert hardware["gpu"] == "Measured fixture GPU"
    assert hardware["system_memory_bytes"] is None
