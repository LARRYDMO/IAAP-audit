"""Run serial live checks and artifact QA only after the complete checker passes."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone
from time import perf_counter
from pypdf import PdfReader

root=Path.cwd()
base=root/'output/master-detection-2026-11-12'
def read(name):
    return json.loads((base/name).read_text(encoding='utf-8-sig'))

assert read('completion-validation-exit.json')['exit_code']==0
frozen=read('completion-source.json')
assert all(hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
           for name,digest in frozen['files'].items())
commands=[
    ('live-targeted-completion',[sys.executable,str(base/'run_live_targeted_completion.py')]),
    ('ollama-completion',[sys.executable,'eval/run_ollama_smoke.py','--model','qwen2.5:7b',
        '--output',str(base/'ollama-completion')]),
    ('live-vision-completion',[sys.executable,str(base/'run_live_vision_completion.py')]),
]
receipts=[]
for name,command in commands:
    clock=perf_counter()
    start=datetime.now(timezone.utc).isoformat()
    with (base/(name+'.log')).open('w',encoding='utf-8') as log:
        result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT)
    receipts.append(dict(name=name,command=command,started_at_utc=start,
        seconds=round(perf_counter()-clock,3),exit_code=result.returncode))
    (base/'completion-live-check-exits.json').write_text(json.dumps(receipts,indent=2),encoding='utf-8')
    print(json.dumps(receipts[-1]),flush=True)
    if result.returncode:
        raise SystemExit(result.returncode)

renderer=root/'output/engineering-upgrade-2026-11-11/live-neo-release/qa/render_pdf_pages.ps1'
for folder in ('pipeline-after-completion','live-targeted-completion'):
    pdf=base/folder/'report.pdf'
    count=len(PdfReader(pdf).pages)
    command=['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-Command',
        f"& '{renderer}' -PdfPath '{pdf}' -OutputDirectory '{base/folder/'qa'}' -PageNumbers (1..{count}) -Width 1200"]
    result=subprocess.run(command,capture_output=True,text=True)
    (base/(folder+'-pdf-render.log')).write_text(result.stdout+result.stderr,encoding='utf-8')
    if result.returncode:
        raise SystemExit(result.returncode)
    assert len(list((base/folder/'qa').glob('page-*.png')))==count

result=subprocess.run([sys.executable,str(base/'summarize_completion.py')],check=False)
if result.returncode:
    raise SystemExit(result.returncode)

supplemental=[]
for command in ([sys.executable,'-m','compileall','-q','src','scripts','eval'],
                ['uv','pip','check','--python','.venv/Scripts/python.exe'],
                [sys.executable,'scripts/check_wcag_anchors.py'],
                ['git','diff','--check']):
    clock=perf_counter()
    result=subprocess.run(command,capture_output=True,text=True,encoding='utf-8',errors='replace')
    supplemental.append(dict(command=command,exit_code=result.returncode,
        seconds=round(perf_counter()-clock,3),stdout=result.stdout,stderr=result.stderr))
(base/'completion-supplemental-validation.json').write_text(json.dumps({
    'recorded_at':datetime.now(timezone.utc).isoformat(),'commands':supplemental},indent=2),encoding='utf-8')
assert all(row['exit_code']==0 for row in supplemental)
print('Postchecks passed. Contact sheets require final visual review before documentation finalization.',flush=True)

