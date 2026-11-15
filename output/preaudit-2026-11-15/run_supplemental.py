"""Retain compilation, dependency, W3C metadata and whitespace check receipts."""
import json
import subprocess
import sys
from pathlib import Path
from time import perf_counter
from a11y_audit.provenance import engine_provenance

commands = [
    [sys.executable, '-m', 'compileall', '-q', 'src', 'scripts', 'eval'],
    ['uv', 'pip', 'check', '--python', '.venv/Scripts/python.exe'],
    [sys.executable, 'scripts/check_wcag_anchors.py'],
    ['git', 'diff', '--check'],
]
receipts = []
for command in commands:
    clock = perf_counter()
    result = subprocess.run(command, capture_output=True, text=True)
    receipts.append(dict(command=command, exit_code=result.returncode,
                         seconds=round(perf_counter()-clock, 3),
                         stdout=result.stdout, stderr=result.stderr))
payload = dict(engine_provenance=engine_provenance(), checks=receipts)
Path('output/preaudit-2026-11-15/supplemental-final.json').write_text(
    json.dumps(payload, indent=2), encoding='utf8')
print(json.dumps([{'command': r['command'], 'exit_code': r['exit_code']} for r in receipts]))
raise SystemExit(int(any(r['exit_code'] for r in receipts)))
