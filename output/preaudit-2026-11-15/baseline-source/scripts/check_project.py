"""Run repository lint and all tests, returning failure if either check fails."""

import subprocess
import sys
from pathlib import Path


def main() -> int:
    """Check the current project with its active Python environment."""
    project = Path(__file__).resolve().parent.parent
    failed = False
    for command in (("ruff", "check", "."), ("pytest", "-q")):
        print(f"Running: {sys.executable} -m {' '.join(command)}", flush=True)
        completed = subprocess.run([sys.executable, "-m", *command], cwd=project, check=False)
        failed = failed or completed.returncode != 0
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
