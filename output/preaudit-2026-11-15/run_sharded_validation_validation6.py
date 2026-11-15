"""Run every collected test in disjoint isolated module groups; retain proof of coverage."""
import hashlib
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from _pytest.junitxml import mangle_test_address

from a11y_audit.provenance import engine_provenance

root = Path.cwd()
out = Path('output/preaudit-2026-11-15')
option_directory = out.as_posix()
name = sys.argv[1] if len(sys.argv) > 1 else 'validation-6'
started = datetime.now(timezone.utc).isoformat()
clock = perf_counter()
runner_path = Path(__file__).resolve()
runner_hash = hashlib.sha256(runner_path.read_bytes()).hexdigest()


def snapshot():
    files = subprocess.check_output([
        'git', 'ls-files', '--cached', '--others', '--exclude-standard', '--',
        'src', 'tests', 'scripts', 'config', 'fixtures', 'eval', 'pyproject.toml',
    ], text=True).splitlines()
    return {path: hashlib.sha256((root / path).read_bytes()).hexdigest()
            for path in sorted(set(files)) if (root / path).is_file()}


records = snapshot()
provenance = engine_provenance()
(out / (name + '-source.json')).write_text(json.dumps({
    'created_at': started, 'files': records, 'engine_provenance': provenance,
}, indent=2), encoding='utf8')


def collect(label, modules=()):
    env = os.environ.copy()
    env.pop('PYTEST_ADDOPTS', None)
    command = [sys.executable, '-m', 'pytest', '--collect-only', '-q', '-o',
               f'cache_dir={out}/{name}-{label}-collection-cache', *modules]
    result = subprocess.run(command, capture_output=True, text=True, env=env)
    (out / (name + '-' + label + '-collection.log')).write_text(
        result.stdout + result.stderr, encoding='utf8')
    if result.returncode:
        raise RuntimeError(f'{label} collection failed: {result.returncode}')
    nodes = [line.strip() for line in result.stdout.splitlines()
             if line.startswith('tests/') and '::' in line]
    if not nodes:
        raise RuntimeError(f'{label} collected no test IDs')
    return nodes


full = collect('full')
module_counts = Counter(node.split('::', 1)[0] for node in full)
shared = {'tests/test_language_detection.py', 'tests/test_journey_scope.py',
          'tests/test_pdf_shrink.py', 'tests/test_remediation_acceptance.py'}
groups = [sorted(shared.intersection(module_counts)), [], [], []]
weights = [0.0, 0.0, 0.0, 0.0]
previous_durations = Counter()
module_for_address = {}
for node in full:
    parts = mangle_test_address(node)
    module_for_address[('.'.join(parts[:-1]), parts[-1])] = node.split('::', 1)[0]
previous_junit = sorted(out.glob('validation-5-shard-*-junit.xml'))
if len(previous_junit) == 4:
    for path in previous_junit:
        for case in ET.parse(path).getroot().iter('testcase'):
            module = module_for_address.get((case.attrib.get('classname'), case.attrib.get('name')))
            if module:
                previous_durations[module] += float(case.attrib.get('time', 0))
ranked = []
for module, count in module_counts.items():
    if module in shared:
        continue
    content = (root / module).read_text(encoding='utf8')
    scale = 15 if 'run_scan(' in content else 3 if (
        'playwright' in content or 'build_report(' in content) else .15
    ranked.append((max(.01, previous_durations[module]) if module in previous_durations
                   else count * scale, module))
for weight, module in sorted(ranked, reverse=True):
    index = min(range(1, 4), key=lambda item: weights[item])
    groups[index].append(module)
    weights[index] += weight
groups = [sorted(group) for group in groups]
selected = [collect(f'shard-{index}', modules) for index, modules in enumerate(groups)]
union = Counter(node for nodes in selected for node in nodes)
expected = Counter(full)
proof = {
    'full_collected': len(full), 'shard_collected': [len(nodes) for nodes in selected],
    'all_ids_unique': all(count == 1 for count in expected.values()),
    'module_groups': groups, 'node_ids': full,
    'missing': list((expected - union).elements()),
    'extra': list((union - expected).elements()),
    'duplicate_shard_ids': [node for node, count in union.items() if count != 1],
    'shared_resource_group_runs_alone': True,
    'parallel_groups': 3,
    'scheduling_weights': 'Measured validation-5 JUnit module durations, heuristic fallback',
    'estimated_parallel_group_seconds': weights[1:],
}
proof['passed'] = (not proof['missing'] and not proof['extra']
                   and not proof['duplicate_shard_ids'] and proof['all_ids_unique'])
(out / (name + '-collection.json')).write_text(json.dumps(proof, indent=2), encoding='utf8')
if not proof['passed']:
    raise RuntimeError('Collected test groups do not exactly partition the complete suite')
print(json.dumps({'phase': 'collection', 'source_files': len(records),
                  'full_collected': len(full), 'shards': proof['shard_collected'],
                  'coverage_proof_passed': True}), flush=True)


def check_group(index):
    env = os.environ.copy()
    env['PYTHONUNBUFFERED'] = '1'
    env['RUFF_CACHE_DIR'] = str(out / (name + f'-shard-{index}-ruff-cache'))
    env['PYTEST_ADDOPTS'] = ' '.join([
        '-vv', '--durations=15',
        f'--junitxml={option_directory}/{name}-shard-{index}-junit.xml',
        f'--basetemp={option_directory}/{name}-shard-{index}-artifacts',
        '-o', f'cache_dir={option_directory}/{name}-shard-{index}-pytest-cache', *groups[index],
    ])
    command = [sys.executable, 'scripts/check_project.py']
    group_started = datetime.now(timezone.utc).isoformat()
    group_clock = perf_counter()
    with (out / (name + f'-shard-{index}.log')).open('w', encoding='utf8') as log:
        completed = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, env=env)
    receipt = {
        'shard': index, 'command': command, 'modules': groups[index],
        'PYTEST_ADDOPTS': env['PYTEST_ADDOPTS'], 'RUFF_CACHE_DIR': env['RUFF_CACHE_DIR'],
        'started_at': group_started, 'finished_at': datetime.now(timezone.utc).isoformat(),
        'seconds': round(perf_counter()-group_clock, 3), 'exit_code': completed.returncode,
    }
    print(json.dumps({key: value for key, value in receipt.items()
                      if key not in {'modules', 'PYTEST_ADDOPTS'}}), flush=True)
    return receipt


receipts = [check_group(0)]
with ThreadPoolExecutor(max_workers=3) as pool:
    receipts.extend(pool.map(check_group, range(1, 4)))
totals = Counter()
execution_proofs = []
for index in range(4):
    path = out / (name + f'-shard-{index}-junit.xml')
    if not path.is_file():
        totals['missing_junit'] += 1
        execution_proofs.append({'shard': index, 'passed': False, 'reason': 'Missing JUnit'})
        continue
    junit = ET.parse(path).getroot()
    actual_cases = Counter((case.attrib.get('classname'), case.attrib.get('name'))
                           for case in junit.iter('testcase'))
    expected_cases = Counter()
    for node in selected[index]:
        parts = mangle_test_address(node)
        expected_cases[('.'.join(parts[:-1]), parts[-1])] += 1
    missing_cases = list((expected_cases - actual_cases).elements())
    extra_cases = list((actual_cases - expected_cases).elements())
    execution_proofs.append({'shard': index, 'passed': actual_cases == expected_cases,
                             'expected': sum(expected_cases.values()),
                             'executed': sum(actual_cases.values()),
                             'missing': missing_cases, 'extra': extra_cases})
    suites = junit.iter('testsuite')
    for suite in suites:
        for key in ('tests', 'failures', 'errors', 'skipped'):
            totals[key] += int(suite.attrib.get(key, 0))
totals['passed'] = totals['tests'] - totals['failures'] - totals['errors'] - totals['skipped']
current = snapshot()
changed = [path for path in sorted(set(records) | set(current))
           if records.get(path) != current.get(path)]
final_engine_matches = engine_provenance() == provenance
runner_unchanged = hashlib.sha256(runner_path.read_bytes()).hexdigest() == runner_hash
passed = (all(receipt['exit_code'] == 0 for receipt in receipts)
          and not changed and not totals['missing_junit']
          and totals['tests'] == len(full) and not totals['failures'] and not totals['errors']
          and all(item['passed'] for item in execution_proofs)
          and final_engine_matches and runner_unchanged)
receipt = {
    'started_at': started, 'finished_at': datetime.now(timezone.utc).isoformat(),
    'seconds': round(perf_counter()-clock, 3), 'exit_code': int(not passed),
    'collection_proof_passed': proof['passed'], 'shards': receipts,
    'totals': dict(totals), 'changed_source_files': changed,
    'engine_provenance': provenance,
    'final_engine_matches': final_engine_matches,
    'runner_sha256': runner_hash, 'runner_unchanged': runner_unchanged,
    'execution_identity_proofs': execution_proofs,
}
(out / (name + '-exit.json')).write_text(json.dumps(receipt, indent=2), encoding='utf8')
print(json.dumps({key: value for key, value in receipt.items() if key != 'shards'}), flush=True)
raise SystemExit(int(not passed))
