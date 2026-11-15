"""Retain commands, timestamps and exit codes for independent live acceptance checks."""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from a11y_audit.provenance import engine_provenance

out = Path('output/preaudit-2026-11-15')
tag = '-' + sys.argv[1] if len(sys.argv) > 1 else ''
initial_provenance = engine_provenance()
commands = [
    ('neo-final', ['output/preaudit-2026-11-15/run_live_neo.py', str(out / ('live-neo-final' + tag))]),
    ('ollama-cache-final', ['eval/run_ollama_smoke.py', '--model', 'qwen2.5:7b', '--output', str(out / ('live-ollama-cache' + tag))]),
    ('ollama-pipeline-final', ['output/preaudit-2026-11-15/run_live_ollama_pipeline.py', str(out / ('live-ollama-pipeline' + tag))]),
    ('vision-final', ['output/preaudit-2026-11-15/run_live_vision.py', str(out / ('live-vision' + tag))]),
]
receipts = []
env = os.environ.copy()
env['PYTHONUNBUFFERED'] = '1'
for name, arguments in commands:
    command = [sys.executable, *arguments]
    start = perf_counter()
    started = datetime.now(timezone.utc).isoformat()
    with (out / (name + tag + '.log')).open('w', encoding='utf8') as log:
        result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
    receipt = dict(name=name, command=command, started_at=started,
                   finished_at=datetime.now(timezone.utc).isoformat(),
                   seconds=round(perf_counter()-start, 3), exit_code=result.returncode,
                   engine_provenance=engine_provenance(),
                   production_source_unchanged=engine_provenance() == initial_provenance)
    receipts.append(receipt)
    (out / ('live-checks' + tag + '-exit.json')).write_text(json.dumps(receipts, indent=2), encoding='utf8')
    print(json.dumps(receipt), flush=True)
raise SystemExit(int(any(item['exit_code'] or not item['production_source_unchanged'] for item in receipts)))
