"""Record actual child exit status independently of PowerShell stderr handling."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

folder = Path(__file__).resolve().parent
script = (folder / sys.argv[1]).resolve()
if script.parent != folder or not script.is_file():
    raise SystemExit("Only evidence-directory scripts may be launched")
environment = os.environ.copy()
environment["PYTHONIOENCODING"] = "utf-8"
started = time.perf_counter()
with (folder / f"{script.stem}.log").open("w", encoding="utf-8") as handle:
    result = subprocess.run([sys.executable, str(script)], cwd=folder.parents[1], env=environment,
                            stdout=handle, stderr=subprocess.STDOUT, check=False)
summary = {"script": script.name, "exit_code": result.returncode,
           "seconds": round(time.perf_counter() - started, 2)}
(folder / f"{script.stem}.exit.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps(summary), flush=True)
raise SystemExit(result.returncode)
