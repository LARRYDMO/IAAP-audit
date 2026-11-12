"""Actual deterministic homepage run against the complete final source snapshot."""

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

import yaml

from a11y_audit.config import load_config
from a11y_audit.safety import load_authorized_domains
from a11y_audit.scan import run_scan

project = Path(__file__).resolve().parents[2]
folder = Path(__file__).resolve().parent / "release-deterministic"
folder.mkdir(exist_ok=True)
if (folder / "audit.db").exists():
    raise RuntimeError("Refusing to overwrite existing smoke evidence")
shutil.copytree(project / "config", folder / "config", dirs_exist_ok=True)
config = load_config(project / "config/default.yaml")
config.database_path = str(folder / "audit.db")
config.output_dir = str(folder)
config.ai_analysis_enabled = False
config.max_pages_per_site = 1
config.max_pages_per_cluster = 1
config.max_depth = 0
config.max_concurrent_pages = 1
config.total_budget_seconds = 300
config.evaluation_mode = False
(folder / "config/default.yaml").write_text(yaml.safe_dump(config.model_dump()), encoding="utf-8")


def snapshot():
    return {str(path.relative_to(project)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(path for path in (project / "src").rglob("*") if path.suffix in {".py", ".html"})}


before = snapshot()
manifest = {
    "target": "https://www.neo.group/", "mode": "deterministic, AI disabled",
    "purpose": "Final-source end-to-end proof after safe opaque link identity and report scope/crop disclosure corrections",
    "comparison_limit": "One page; cannot compare runtime or accuracy with ten-page scans",
}
manifest_path = folder / "run_manifest.json"
manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
result = run_scan(
    [manifest["target"]], config,
    authorized=load_authorized_domains(project / "config/authorized_domains.txt"),
    output_dir=folder, report_path=folder / "report.pdf", mode="deterministic", no_ai=True,
    progress=lambda message: print(message, flush=True),
)
report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
connection = sqlite3.connect((folder / "audit.db").as_uri() + "?mode=ro", uri=True)
checks = {
    "completed": report["scan"]["status"] == "completed",
    "one_inspected_page": report["crawl_ledger"]["inspected"] == 1,
    "criteria_reconcile": sum(report["outcome_counts"].values()) == 55,
    "images_reconcile": sum(report["image_pixel_summary"]["status_counts"].values())
                        == report["image_pixel_summary"]["total"],
    "no_ai_requests": connection.execute("SELECT COUNT(*) FROM ai_runs").fetchone()[0] == 0,
    "exports_exist": all((folder / filename).is_file() for filename in (
        "report.pdf", "report.html", "report.json", "jira_export.csv", "performance_profile.json")),
    "source_unchanged": before == snapshot(),
}
connection.close()
manifest.update(outcome="COMPLETED", scan_id=result.scan_id, timings=result.timings,
                checks=checks, source_snapshot=before)
manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps({"checks": checks, "outcomes": report["outcome_counts"]}, indent=2), flush=True)
raise SystemExit(0 if all(checks.values()) else 1)

