"""Consolidate actual completion measurements without modifying source or historical data."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from PIL import Image, ImageDraw
from pypdf import PdfReader

root = Path.cwd()
base = root / 'output/master-detection-2026-11-12'
def read(name):
    return json.loads((base / name).read_text(encoding='utf-8-sig'))

direct_before=read('benchmark-before-release/results.json')
direct_after=read('benchmark-after-completion/results.json')
pipeline_before=read('pipeline-before-release/results.json')
pipeline_after=read('pipeline-after-completion/results.json')
comparisons={}
for name, first in [('completion-before-after-diff', 'pipeline-before-release'),
                    ('completion-self-diff', 'pipeline-after-completion')]:
    command=[str(root / '.venv/Scripts/a11y-audit.exe'), 'diff',
        str(base / first / 'report.json'), str(base / 'pipeline-after-completion/report.json'), '--json']
    result=subprocess.run(command,capture_output=True, text=True, encoding='utf-8',check=True)
    value=json.loads(result.stdout)
    (base / (name+'.json')).write_text(json.dumps(value,indent=2),encoding='utf-8')
    comparisons[name]={'comparison': value['comparison'], 'counts': value['counts'], 'command':command}

source=read('completion-source.json')
source_mismatches=[name for name,digest in source['files'].items()
    if not (root/name).is_file() or hashlib.sha256((root/name).read_bytes()).hexdigest()!=digest]
protected_expected={
    'data/a11y_audit.db':'2144a1e3d7c541beb83bf723552055aa681e0382e227f94010764c674580b701',
    'eval/golden_dataset.json':'6dd0f2ff5f0d0e5d714282659b853da073cb26ca07a3f2177c27646bd6803668',
    'eval/expected_findings.json':'081c24e5bbe49adc6773cb73ae700c4ba1d6f880109b9d8eea3e1c97231d9f8c',
    'eval/benchmark/expected_findings.json':'081c24e5bbe49adc6773cb73ae700c4ba1d6f880109b9d8eea3e1c97231d9f8c',
}
protected={name:{'sha256':hashlib.sha256((root/name).read_bytes()).hexdigest(),
    'matches_validation_reference':hashlib.sha256((root/name).read_bytes()).hexdigest()==digest}
    for name,digest in protected_expected.items()}
rendering=[]
for folder in ('pipeline-after-completion','live-targeted-completion'):
    qa=base/folder/'qa'
    pages=sorted(qa.glob('page-*.png'))
    expected=len(PdfReader(base/folder/'report.pdf').pages)
    if len(pages)!=expected:
        rendering.append({'folder':folder,'expected':expected,'rendered':len(pages),'complete':False})
        continue
    width,height=360,530
    sheet=Image.new('RGB',(width*4,height*((len(pages)+3)//4)), '#dddddd')
    draw=ImageDraw.Draw(sheet)
    for index,path in enumerate(pages):
        image=Image.open(path).convert('RGB')
        image.thumbnail((width-10,height-28))
        x,y=(index%4)*width,(index//4)*height
        draw.text((x+8,y+4),path.stem,fill='black')
        sheet.paste(image,(x+5,y+25))
    sheet.save(qa/'contact-sheet.png')
    rendering.append({'folder':folder,'expected':expected,'rendered':len(pages),'complete':True})
result={
    'recorded_at':datetime.now(timezone.utc).isoformat(),
    'engine_provenance':source['engine_provenance'],
    'source_files_checked':len(source['files']), 'source_mismatches':source_mismatches,
    'protected_data':protected,
    'direct':{
        'same_fixture_hash':direct_before['fixture_hash']==direct_after['fixture_hash'],
        'same_shared_config':direct_before['shared_configuration']==direct_after['shared_configuration'],
        'same_viewport':direct_before['viewport']==direct_after['viewport'],
        'same_browser':direct_before['metrics']['browser_version']==direct_after['metrics']['browser_version'],
        'before':{key:value for key,value in direct_before['metrics'].items() if key not in {'bounded_keyboard_detail','button_name_selectors'}},
        'after':{key:value for key,value in direct_after['metrics'].items() if key not in {'bounded_keyboard_detail','button_name_selectors'}},
        'assertions_before':[a['passed'] for a in direct_before['assertions'].values()],
        'assertions_after':[a['passed'] for a in direct_after['assertions'].values()],
    },
    'pipeline':{
        'same_fixture_hash':pipeline_before['fixture_hash']==pipeline_after['fixture_hash'],
        'same_shared_config':pipeline_before['shared_config']==pipeline_after['shared_config'],
        'same_input_url':pipeline_before['input_url']==pipeline_after['input_url'],
        'before':{key:pipeline_before[key] for key in ('runtime_seconds','pdf_pages','root_cause_count','occurrences','assertions')},
        'after':{key:pipeline_after[key] for key in ('runtime_seconds','pdf_pages','root_cause_count','occurrences','assertions','page_execution_summary','document_stage_counts','screenshot_summary','provider_calls')},
    },
    'comparisons':comparisons,'pdf_rendering':rendering,
    'accuracy_metrics':None,
    'ground_truth':'Engineering-authored expectations; independent human adjudication absent',
}
(base/'completion-measurements.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps({key:result[key] for key in ('source_files_checked','source_mismatches','protected_data','pdf_rendering')}))
assert not source_mismatches and all(p['matches_validation_reference'] for p in protected.values())


