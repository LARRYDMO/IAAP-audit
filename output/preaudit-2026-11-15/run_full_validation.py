"""Freeze the tested source and retain an exact complete-checker receipt."""
import hashlib,json,os,subprocess,sys
from pathlib import Path
from datetime import datetime,timezone
from time import perf_counter
from a11y_audit.provenance import engine_provenance
root=Path.cwd(); out=root/'output/preaudit-2026-11-15'; name=sys.argv[1] if len(sys.argv)>1 else 'validation-4'
files=subprocess.check_output(['git','ls-files','--cached','--others','--exclude-standard','--','src','tests','scripts','config','fixtures','eval','pyproject.toml']).decode().splitlines()
records={name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in sorted(set(files)) if (root/name).is_file()}
frozen={'created_at':datetime.now(timezone.utc).isoformat(),'files':records,'engine_provenance':engine_provenance()}
(out/(name+'-source.json')).write_text(json.dumps(frozen,indent=2),encoding='utf8')
env=os.environ.copy();env['PYTHONUNBUFFERED']='1';env['PYTEST_ADDOPTS']='-vv --durations=25 --junitxml=output/preaudit-2026-11-15/'+name+'-junit.xml --basetemp=output/preaudit-2026-11-15/'+name+'-artifacts'
command=[sys.executable,'scripts/check_project.py'];started=datetime.now(timezone.utc).isoformat();clock=perf_counter()
print(json.dumps({'started':started,'source_files':len(records),'log':str(out/(name+'.log'))}),flush=True)
with (out/(name+'.log')).open('w',encoding='utf8') as log:
 result=subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,env=env)
changed=[name for name,digest in records.items() if not (root/name).is_file() or hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest]
receipt={'command':command,'started_at':started,'finished_at':datetime.now(timezone.utc).isoformat(),'seconds':round(perf_counter()-clock,3),'exit_code':result.returncode,'changed_source_files':changed}
(out/(name+'-exit.json')).write_text(json.dumps(receipt,indent=2),encoding='utf8')
print(json.dumps(receipt),flush=True)
raise SystemExit(result.returncode or bool(changed))


