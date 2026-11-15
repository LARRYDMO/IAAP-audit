"""Publish validation counts only after all frozen-source delivery gates pass."""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

out = Path('output/preaudit-2026-11-15')
load = lambda name: json.loads((out / name).read_text(encoding='utf8'))
integrity = load('final-integrity.json')
assert integrity['passed'], 'Final receipt gates have not passed'
validation = load('validation-8-exit.json')
source = load('validation-8-source.json')
totals = validation['totals']
neo = load('live-neo-final-delivery/results.json')
cache = load('live-ollama-cache-delivery/results.json')
pipeline = load('live-ollama-pipeline-delivery/results.json')
vision = load('live-vision-delivery/results.json')
documents = [doc['raw_details']['summary'] for doc in neo['document_audits']]
live_downloads = sum(doc['fetch_status'] == 'COMPLETED' for doc in documents)
live_404 = sum('HTTP 404' in doc.get('error', '') for doc in documents)
assert len(documents) == 4 and live_downloads == 0 and live_404 == 4, 'Refresh live acceptance wording'
assert cache['passed'] and vision['passed'] and all(pipeline['assertions'].values())
skip_rows = []
for index in range(4):
    for case in ET.parse(out / f'validation-8-shard-{index}-junit.xml').getroot().iter('testcase'):
        skipped = case.find('skipped')
        if skipped is not None:
            reason = skipped.attrib.get('message') or (skipped.text or '').splitlines()[0]
            skip_rows.append(f"| `{case.attrib['classname']}.{case.attrib['name']}` | {reason.replace('|', '/')} |")
summary = f"**{totals['passed']} passed, {totals['skipped']} skipped, zero failures/errors**"
section = f'''## Final validation

Final acceptance: {summary}, across **{totals['tests']} collected/executed tests**.
All four invocations of `scripts/check_project.py` passed Ruff and pytest.
The shared-resource group ran alone, followed by three disjoint parallel module
groups with independent test artifacts, pytest caches, Ruff caches and JUnit files.
`validation-8-collection.json` proves exact complete-suite membership; the final
receipt compares every executed JUnit case identity with its collected identity.
There are no missing, extra or duplicated cases and no changed tested files.

The exact reproducible invocation was:

```powershell
.venv\\Scripts\\python.exe output/preaudit-2026-11-15/run_sharded_validation_final.py validation-8
```

The receipt records each checker command, its explicit module selection through
`PYTEST_ADDOPTS`, exit code, timestamps, duration, and source/runner hashes.
The frozen manifest contains {len(source['files'])} source/configuration/test/fixture
and evaluation files. Engine fingerprint:
`{validation['engine_provenance']['engine_fingerprint']}`.

| Gate | Result / receipt |
| --- | --- |
| Complete local checker | {summary}; `validation-8-exit.json` and four shard logs/JUnit files |
| Compilation, dependencies, W3C source metadata, whitespace | All exit 0; `supplemental-final.json` (28 compatible packages, all 55 A/AA criteria/anchors) |
| Qwen transport and persistent cache | One sent request, one successful response, one subsequent persistent-cache hit; `live-ollama-cache-delivery/results.json` |
| Browser to deterministic check to Qwen to all exports | All assertions passed, one provider request, original FAIL remains OPEN, zero invented human decisions; `live-ollama-pipeline-delivery/results.json` |
| Gemma vision | One actual successful structured response using `gemma4:e2b-it-qat`; `live-vision-delivery/results.json` |
| Live Neo regulatory-page pipeline | One inspected page completed; four documents recorded; all four export formats generated; `live-neo-final-delivery/results.json` |
| Original-source link distinction | Already-underlined email no longer fails; unadorned BSE link remains a failure; `live-underline-verification.json` |
| PDF visual verification | All pages rendered/reviewed for the frozen fixture, live Neo and live Qwen reports; individual QA receipts and `final-integrity.json` |
| Protected history/evaluation labels | All four baseline SHA-256 values unchanged; `final-integrity.json` |
| Final source identity | Every validation/live/export receipt uses the same engine and unchanged tested files; `final-integrity.json` |

The live Neo check is a **one-page regulatory-page audit**, not a complete Neo
website audit. Its discovery inventory contains skipped URLs separately from
inspected pages. The four published document links returned HTTP 404 at final
verification; download, parsing and accessibility-check status remain explicit.
The successful-live-download acceptance is externally BLOCKED. Controlled document
retrieval/parsing regressions passed; unavailable live documents are not counted
as successfully audited documents.

The following optional artifact-dependent tests were skipped. None is counted
as a pass or replaced with an invented scan:

| Test | Recorded skip reason |
| --- | --- |
''' + '\n'.join(skip_rows) + '''

Earlier attempts are retained as diagnostic history, not acceptance evidence:
`validation-1-interruption.json` records the stopped initial run;
`validation-2-exit.json` records 155 passes and one stale evidence-contract failure;
`validation-3-interruption.json` records 643 completed pass markers, eight known
failures and three skip markers before replacement after source changes;
`validation-4-interruption.json` records the Windows path-escaping error in the
new validation harness. A real temporary-file test proved the path correction
before validation-5. That full diagnostic executed all 1,101 tests and recorded
1,079 passes, fourteen failures and eight optional skips. Thirteen failures were
obsolete test fixtures/expectations; the unchanged secret-scanner test exposed a
real URL-dictionary-key redaction bug. The subsequent live PDF review also found
transient reproduction selectors and incorrect inferred footer context. These
production defects and the test contracts were corrected. Validation-6 was then
stopped when visual review of the original Neo source and evidence proved an
additional false positive: a link already underlined by its ancestor wrapper was
reported as relying on color alone. Its interruption receipt and original-browser
proof are retained. The detector correction and new distinguishing-versus-shared
decoration controls were completed before validation-7. Its live report review
then exposed malformed navigation prose and injected attributes in suggested
HTML. Validation-7 was stopped and preserved while those presentation defects
were corrected. All three final PDFs were visually reviewed before validation-8.
Corrected focused receipts and the complete final run retain
the original detection, evidence-integrity and expected-verdict boundaries.

Remote CI and hosted-model providers were not executed. The local checks above
are the acceptance evidence for this source snapshot. Real model tests establish
transport/schema/cache behavior, not production precision or recall.

'''
path = Path('docs/PREAUDIT_REMEDIATION_2026-11-15.md')
text = path.read_text(encoding='utf8')
assert '| ID | Implemented behavior / evidence boundary |' in text
text = text.replace('| ID | Implemented behavior / evidence boundary |',
                    '| ID | Acceptance state | Implemented behavior / evidence boundary |', 1)
text = text.replace('| --- | --- |\n| C01', '| --- | --- | --- |\n| C01', 1)
changed_ids = []
def accepted_row(match):
    identifier, behavior = match.group(1), match.group(2)
    changed_ids.append(identifier)
    state = 'FIXTURES PASS; LIVE BLOCKED' if identifier == 'C04' else 'PASS (supported contract)'
    return f'| {identifier} | {state} | {behavior}'
register_begin = text.index('| ID | Acceptance state |')
register_end = text.index('### Verification map', register_begin)
register = re.sub(r'^\| ([CRHSAW]\d{2}) \| (.*)$', accepted_row,
                  text[register_begin:register_end], flags=re.MULTILINE)
text = text[:register_begin] + register + text[register_end:]
assert len(changed_ids) == len(set(changed_ids)) == 39
begin = text.index('## Final validation\n')
end = text.index('## Limits\n', begin)
text = text[:begin] + section + text[end:]
text = text.replace('The final check receipts and remaining external blockers are recorded below when\nvalidation completes.',
                    'The final check receipts and remaining external blockers are recorded below.')
path.write_text(text, encoding='utf8')
statement = f'Current remediation validation (2026-11-15): {summary}. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.\n\n'
for file, anchor in (
    ('README.md', 'The detection investigation requested in'),
    ('PROJECT_GUIDE.md', 'Earlier detection/evidence changes'),
    ('PROJECT_HANDOFF.md', '## Detection engineering'),
):
    target = Path(file)
    content = target.read_text(encoding='utf8')
    assert anchor in content and 'Current remediation validation (2026-11-15):' not in content
    target.write_text(content.replace(anchor, statement + anchor, 1), encoding='utf8')
target = Path('ISSUE_FIX_LOG.md')
content = target.read_text(encoding='utf8')
anchor = 'This log records defects found while making the audit tool reliable'
content = content.replace(anchor, statement + anchor, 1)
target.write_text(content, encoding='utf8')
print(json.dumps({'updated_acceptance_ids': len(changed_ids), 'tests': totals,
                  'live_document_404': live_404, 'protected_inputs_unchanged': True}))
