"""Refresh exports after the isolated late report-summary correction; do not rescan."""

import json
import shutil
import sqlite3
from pathlib import Path
from time import perf_counter

from a11y_audit.report.builder import build_report

folder = Path(__file__).resolve().parent / "live-neo-ai"
archive = folder / "initial-export-before-summary-fix"
if archive.exists():
    raise RuntimeError("Previous report-refresh evidence already exists; refusing overwrite")
archive.mkdir()
for path in folder.iterdir():
    if path.is_file() and (path.name.startswith("report.") or path.name == "jira_export.csv"):
        shutil.copy2(path, archive / path.name)
previous = json.loads((folder / "report.json").read_text(encoding="utf-8"))
timings = json.loads((folder / "performance_profile.json").read_text(encoding="utf-8"))
timings["total_seconds"] = previous["scan_metrics"]["runtime_seconds"]
connection = sqlite3.connect(folder / "audit.db")
connection.row_factory = sqlite3.Row
connection.execute("PRAGMA foreign_keys=ON")
started = perf_counter()
try:
    build_report(connection, previous["scan"]["id"], folder / "report.pdf", timings=timings)
finally:
    connection.close()
elapsed = perf_counter() - started
manifest_path = folder / "run_manifest.json"
manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
manifest["report_refresh"] = {
    "reason": "Late canonical AI-disposition summary correction; audit evidence unchanged",
    "seconds": round(elapsed, 3),
    "scope": "Export-only rerender; separately timed, no new website/Ollama requests",
    "original_exports": archive.name,
}
manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
print(json.dumps(manifest["report_refresh"], indent=2))
