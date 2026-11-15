"""Verify delivery receipts share the tested engine and preserve historical inputs."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from a11y_audit.provenance import engine_provenance

out = Path('output/preaudit-2026-11-15')
load = lambda name: json.loads((out / name).read_text(encoding='utf-8-sig'))
validation = load('validation-8-exit.json')
frozen = load('validation-8-source.json')
baseline = load('baseline-source.json')
current_engine = engine_provenance()
protected = {path: {'baseline': digest,
                    'final': hashlib.sha256(Path(path).read_bytes()).hexdigest()}
             for path, digest in baseline['protected'].items()}
for item in protected.values():
    item['unchanged'] = item['baseline'] == item['final']
changed = [path for path, digest in frozen['files'].items()
           if not Path(path).is_file() or hashlib.sha256(Path(path).read_bytes()).hexdigest() != digest]
live = load('live-checks-delivery-exit.json')
supplemental = load('supplemental-final.json')
underline = load('live-underline-verification.json')
engines = {
    'validation': validation['engine_provenance'],
    'current': current_engine,
    'supplemental': supplemental['engine_provenance'],
    'fixture_export': load('report-delivery-export-receipt.json')['generator_engine_provenance'],
    'live_underline': underline['engine_provenance'],
}
for item in live:
    engines[item['name']] = item['engine_provenance']
for folder in ('live-neo-final-delivery', 'live-ollama-cache-delivery',
               'live-ollama-pipeline-delivery', 'live-vision-delivery'):
    engines[folder] = load(folder + '/results.json')['engine_provenance']
qas = {folder: load(folder + '/receipt.json') for folder in (
    'qa-delivery', 'live-neo-final-delivery/qa', 'live-ollama-pipeline-delivery/qa')}
fixture_artifacts = load('report-delivery-export-receipt.json')['artifacts']
fixture_hashes_match = all(
    Path(item['path']).is_file()
    and hashlib.sha256(Path(item['path']).read_bytes()).hexdigest() == item['sha256']
    for item in fixture_artifacts.values())
assertions = {
    'complete_checker_passed': validation['exit_code'] == 0,
    'complete_test_identity_proof': validation['collection_proof_passed']
        and all(item['passed'] for item in validation['execution_identity_proofs']),
    'tested_source_unchanged': not changed and not validation['changed_source_files'],
    'all_engine_identities_match': all(engine == current_engine for engine in engines.values()),
    'historical_inputs_unchanged': all(item['unchanged'] for item in protected.values()),
    'all_live_check_commands_passed': len(live) == 4 and all(
        item['exit_code'] == 0 and item['production_source_unchanged'] for item in live),
    'all_supplemental_checks_passed': all(item['exit_code'] == 0 for item in supplemental['checks']),
    'all_pdf_visual_reviews_passed': all(
        item['visual_review'] == 'PASS' and item['reviewed_all_pages']
        and item['rendered_pages'] == item['pages']
        and item['engine_provenance'] == current_engine
        and hashlib.sha256(Path(item['pdf_path']).read_bytes()).hexdigest() == item['pdf_sha256']
        for item in qas.values()),
    'fixture_export_hashes_match': fixture_hashes_match,
    'live_underline_regression_verified': all(underline['assertions'].values()),
}
payload = dict(checked_at=datetime.now(timezone.utc).isoformat(), assertions=assertions,
               passed=all(assertions.values()), protected=protected,
               changed_source_files=changed, engine_provenance=current_engine,
               engine_receipt_sources=list(engines), pdf_reviews=qas)
(out / 'final-integrity.json').write_text(json.dumps(payload, indent=2), encoding='utf8')
print(json.dumps({'passed': payload['passed'], 'assertions': assertions}))
raise SystemExit(int(not payload['passed']))
