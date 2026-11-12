"""Bounded authorized Neo Group scan with an isolated database and installed Ollama models."""

import json
import shutil
import sys
import urllib.request
from pathlib import Path

import yaml

from a11y_audit.config import load_config
from a11y_audit.safety import load_authorized_domains
from a11y_audit.scan import run_scan

project = Path(__file__).resolve().parents[2]
destination = Path(__file__).resolve().parent / "live-neo-ai"
destination.mkdir(parents=True, exist_ok=True)
if (destination / "audit.db").exists():
    raise RuntimeError("Refusing to overwrite an earlier live validation database")
shutil.copytree(project / "config", destination / "config", dirs_exist_ok=True)
config = load_config(project / "config/default.yaml")
with urllib.request.urlopen(config.ollama_url + "/api/tags", timeout=10) as response:
    installed = json.load(response)
models = {item["name"] for item in installed.get("models", [])}
if "qwen2.5:7b" not in models or "gemma4:e2b-it-qat" not in models:
    raise RuntimeError("The explicitly selected installed test models are unavailable")
config.database_path = str(destination / "audit.db")
config.output_dir = str(destination)
config.ai_analysis_enabled = True
config.model = "qwen2.5:7b"
config.vision_model = "gemma4:e2b-it-qat"
config.max_pages_per_site = 10
config.max_pages_per_cluster = 10
config.max_depth = 2
config.max_concurrent_pages = 2
config.total_budget_seconds = 900
config.ai_budget_seconds = 240
config.ai_max_inference_calls = 40
config.page_delay_seconds = 1
config.evaluation_mode = False
(destination / "config/default.yaml").write_text(yaml.safe_dump(config.model_dump()), encoding="utf-8")
manifest = {"target": "https://www.neo.group/", "scope": "New bounded 10-page discovery; Scan294 URL list unavailable",
            "configured_default_vision_available": "qwen2.5vl:7b" in models,
            "test_text_model": config.model, "test_vision_model": config.vision_model,
            "max_inference_calls": config.ai_max_inference_calls,
            "ai_budget_seconds": config.ai_budget_seconds}
(destination / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
try:
    result = run_scan([manifest["target"]], config,
                      authorized=load_authorized_domains(project / "config/authorized_domains.txt"),
                      output_dir=destination, report_path=destination / "report.pdf",
                      mode="full", progress=lambda message: print(message, flush=True))
except Exception as error:
    manifest["outcome"] = "FAILED"
    manifest["error_type"] = type(error).__name__
    (destination / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    raise
manifest.update(outcome="COMPLETED", scan_id=result.scan_id, timings=result.timings)
(destination / "run_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps({"scan_id": result.scan_id, "outcome": "COMPLETED"}), flush=True)
sys.exit(0)
