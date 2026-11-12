"""Fresh audit of the same ten measured URLs after live evidence corrections."""

import json
import hashlib
import shutil
import sqlite3
import urllib.request
from pathlib import Path

import yaml

from a11y_audit.config import load_config
from a11y_audit.db.models import init_db
from a11y_audit.safety import load_authorized_domains
from a11y_audit.scan import run_scan

project = Path(__file__).resolve().parents[2]
evidence = Path(__file__).resolve().parent
previous = evidence / "live-neo-verified"
destination = evidence / "live-neo-release"
destination.mkdir(exist_ok=True)
if (destination / "audit.db").exists():
    raise RuntimeError("Refusing to overwrite a prior final live database")
source = sqlite3.connect((previous / "audit.db").as_uri() + "?mode=ro", uri=True)
urls = [row[0] for row in source.execute("SELECT url FROM pages WHERE status='completed' ORDER BY url")]
if len(urls) != 10 or len(set(urls)) != 10:
    raise RuntimeError("The measured ten-page scope is unavailable")
cached = []  # Final verification starts with an empty decision cache.
source.close()
target = init_db(destination / "audit.db")
target.executemany(
    "INSERT INTO ai_decision_cache(cache_key,rule_id,decision_json,model_name,created_at) "
    "VALUES(?,?,?,?,?)", cached,
)
target.commit()
target.close()
shutil.copytree(project / "config", destination / "config", dirs_exist_ok=True)
config = load_config(project / "config/default.yaml")
with urllib.request.urlopen(config.ollama_url + "/api/tags", timeout=10) as response:
    installed = {item["name"] for item in json.load(response).get("models", [])}
if not {"qwen2.5:7b", "gemma4:e2b-it-qat"} <= installed:
    raise RuntimeError("The selected local test models are unavailable")
config.database_path = str(destination / "audit.db")
config.output_dir = str(destination)
config.ai_analysis_enabled = True
config.model = "qwen2.5:7b"
config.vision_model = "gemma4:e2b-it-qat"
config.max_pages_per_site = 10
config.max_pages_per_cluster = 10
config.max_depth = 0
config.max_concurrent_pages = 2
config.total_budget_seconds = 900
config.ai_budget_seconds = 90
config.ai_max_inference_calls = 20
config.page_delay_seconds = 1
config.evaluation_mode = False
(destination / "config/default.yaml").write_text(yaml.safe_dump(config.model_dump()), encoding="utf-8")
manifest = {
    "targets": urls, "scope": "Same ten URLs actually inspected by the first Nov11 run; no added crawl depth",
    "purpose": "Final frozen-source validation including safe opaque link identity, cross-page scope and per-card crop disclosures",
    "test_text_model": config.model, "test_vision_model": config.vision_model,
    "ai_budget_seconds": config.ai_budget_seconds, "max_inference_calls": config.ai_max_inference_calls,
    "seeded_cache_entries": len(cached),
    "cache_scope": "Empty decision cache; no checks, findings, evidence or previous decisions copied",
    "comparison_limit": "Different AI budget and cache state; no paired speed/precision claim against either prior run or Scan294",
    "source_snapshot": {str(path.relative_to(project)): hashlib.sha256(path.read_bytes()).hexdigest()
                        for path in sorted(path for path in (project / "src").rglob("*") if path.suffix in {".py", ".html"})},
}
manifest_path = destination / "run_manifest.json"
manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
try:
    result = run_scan(urls, config,
                      authorized=load_authorized_domains(project / "config/authorized_domains.txt"),
                      output_dir=destination, report_path=destination / "report.pdf", mode="full",
                      progress=lambda message: print(message, flush=True))
except Exception as error:
    manifest.update(outcome="FAILED", error_type=type(error).__name__)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    raise
source_after = {str(path.relative_to(project)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in sorted(path for path in (project / "src").rglob("*") if path.suffix in {".py", ".html"})}
manifest.update(outcome="COMPLETED", scan_id=result.scan_id, timings=result.timings,
                source_unchanged=source_after == manifest["source_snapshot"])
manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps({"outcome": "COMPLETED", "scan_id": result.scan_id}), flush=True)
if not manifest["source_unchanged"]:
    raise SystemExit("Source changed during the live run")

