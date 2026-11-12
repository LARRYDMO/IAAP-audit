"""Capture the real project check pipeline and independent environment checks."""

import json
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

project = Path(__file__).resolve().parents[2]
destination = Path(__file__).resolve().parent
environment = os.environ.copy()
environment["PYTHONIOENCODING"] = "utf-8"
environment["PYTEST_ADDOPTS"] = f'--junitxml="{destination / "final-tests.xml"}"'
environment["PYTEST_ADDOPTS"] += " --durations=15"


def snapshot():
    paths = [project / "pyproject.toml", project / "requirements.txt"]
    for directory in ("src", "config", "scripts", "tool", "tests"):
        paths.extend(path for path in (project / directory).rglob("*")
                     if path.suffix in {".py", ".yaml", ".html", ".txt"}
                     and "__pycache__" not in path.parts
                     and not (directory == "tests" and path.suffix == ".html"))
    return {str(path.relative_to(project)): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(paths)}


before = snapshot()
checks = [
    ("final-pipeline", [sys.executable, "scripts/check_project.py"]),
    ("wcag-source-check", [sys.executable, "scripts/check_wcag_anchors.py"]),
    ("dependency-check", [str(Path.home() / ".local/bin/uv.exe"), "pip", "check", "--python", sys.executable]),
    ("compile-check", [sys.executable, "-m", "compileall", "-q", "src", "scripts", "tool"]),
    ("patch-check", ["git", "diff", "--check"]),
]
summary = []
for name, command in checks:
    started = time.perf_counter()
    with (destination / f"{name}.log").open("w", encoding="utf-8") as handle:
        result = subprocess.run(command, cwd=project, env=environment, stdout=handle,
                                stderr=subprocess.STDOUT, check=False)
    record = {"check": name, "command": command, "exit_code": result.returncode,
              "seconds": round(time.perf_counter() - started, 2)}
    summary.append(record)
    (destination / "final-summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(record), flush=True)
after = snapshot()
stable = before == after
(destination / "validated-source-snapshot.json").write_text(
    json.dumps({"source_unchanged": stable, "python": sys.version, "files": after}, indent=2),
    encoding="utf-8",
)
sys.exit(1 if not stable or any(item["exit_code"] for item in summary) else 0)
