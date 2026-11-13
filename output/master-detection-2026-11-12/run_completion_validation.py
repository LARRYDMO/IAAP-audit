"""Run final controlled benchmarks, freeze tested source, then the full checker."""
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from time import perf_counter

from a11y_audit.provenance import engine_provenance

root = Path.cwd()
out = root / "output/master-detection-2026-11-12"
commands = [
    ("benchmark-after-completion", [sys.executable, "eval/run_detection_benchmark.py", "--phase", "current", "--output", str(out / "benchmark-after-completion")]),
    ("pipeline-after-completion", [sys.executable, "eval/run_pipeline_benchmark.py", "--phase", "current", "--output", str(out / "pipeline-after-completion")]),
]
receipts = []
for name, command in commands:
    start = datetime.now(timezone.utc).isoformat()
    clock = perf_counter()
    with (out / f"{name}.log").open("w", encoding="utf-8") as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    receipts.append(dict(name=name, command=command, started_at_utc=start, seconds=round(perf_counter()-clock, 3), exit_code=result.returncode))
    (out / "completion-benchmark-exits.json").write_text(json.dumps(receipts, indent=2), encoding="utf-8")
    print(json.dumps(receipts[-1]), flush=True)
    if result.returncode:
        raise SystemExit(result.returncode)

files = {}
for folder in ("src", "tests", "scripts", "eval", "config"):
    for path in sorted((root / folder).rglob("*")):
        if path.is_file() and path.suffix in {".py", ".yaml", ".json", ".html", ".css", ".js", ".toml"} and "__pycache__" not in path.parts:
            files[path.relative_to(root).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
for name in ("pyproject.toml",):
    files[name] = hashlib.sha256((root / name).read_bytes()).hexdigest()
frozen = dict(captured_at=datetime.now(timezone.utc).isoformat(), engine_provenance=engine_provenance(), files=files)
pipeline = json.loads((out / "pipeline-after-completion/report.json").read_text(encoding="utf-8"))
assert pipeline["comparison_provenance"]["engine_fingerprint"] == frozen["engine_provenance"]["engine_fingerprint"]
(out / "completion-source.json").write_text(json.dumps(frozen, indent=2), encoding="utf-8")
env = os.environ.copy()
env["PYTEST_ADDOPTS"] = "-x -vv --durations=25 --junitxml=output/master-detection-2026-11-12/completion-validation-junit.xml --basetemp=output/master-detection-2026-11-12/completion-suite-artifacts"
command = [sys.executable, "scripts/check_project.py"]
start = datetime.now(timezone.utc).isoformat()
clock = perf_counter()
with (out / "completion-validation.log").open("w", encoding="utf-8") as log:
    result = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT)
receipt = dict(command=command, pytest_addopts=env["PYTEST_ADDOPTS"], started_at_utc=start, finished_at_utc=datetime.now(timezone.utc).isoformat(), seconds=round(perf_counter()-clock, 3), exit_code=result.returncode)
(out / "completion-validation-exit.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
print(json.dumps(receipt), flush=True)
raise SystemExit(result.returncode)



