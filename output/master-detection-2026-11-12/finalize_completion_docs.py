"""Finalize documentation only after the complete frozen-source validation passes."""
import json
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET

root=Path.cwd()
out=root/'output/master-detection-2026-11-12'
def read(name):
    return json.loads((out/name).read_text(encoding='utf-8-sig'))
receipt=read('completion-validation-exit.json')
assert receipt['exit_code']==0, 'Cannot publish passing acceptance before the full checker passes'
xml=ET.parse(out/'completion-validation-junit.xml').getroot()
suites=list(xml) if xml.tag=='testsuites' else [xml]
total=sum(int(s.get('tests',0)) for s in suites)
failed=sum(int(s.get('failures',0))+int(s.get('errors',0)) for s in suites)
skipped=sum(int(s.get('skipped',0)) for s in suites)
passed=total-failed-skipped
assert failed==0
duration=sum(float(s.get('time',0)) for s in suites)
metrics=read('completion-measurements.json')
ai=read('live-targeted-completion/results.json')
smoke=read('ollama-completion/results.json')
assert all(ai['assertions'].values()) and smoke['passed']
assert not metrics['source_mismatches']
assert ai['engine_provenance']['engine_fingerprint']==metrics['engine_provenance']['engine_fingerprint']
vision_path=out/'live-vision-completion/results.json'
if not vision_path.exists():
    vision_path=out/'live-vision-adjusted/results.json'
vision=json.loads(vision_path.read_text()) if vision_path.exists() else None
vision_status='PASS' if vision and vision.get('passed') else 'FAIL' if vision else 'NOT TESTED'

changed=subprocess.run(['git','diff','--name-only'],capture_output=True,text=True,check=True).stdout.splitlines()
added=subprocess.run(['git','ls-files','--others','--exclude-standard','src','tests','eval','docs'],capture_output=True,text=True,check=True).stdout.splitlines()
manifest={'modified':changed,'added':added,'unchanged_protected_data':metrics['protected_data']}
(out/'completion-changed-files.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')

path=root/'docs/DETECTION_ENGINEERING_2026-11-12.md'
text=path.read_text(encoding='utf-8')
text=text.replace("the older upgrade's working restrictions. This is a working evidence dossier;\nfinal validation results will be recorded after the complete pipeline finishes.",
    "the older upgrade's working restrictions. Core detection, lifecycle, export and\nAI-budget completion gates were tested on the frozen completion source. Optional\nintegrations and unavailable historical/production evidence have explicit statuses below.")
text=text.replace('Historical executions do not acquire invented successful stages, browser versions,',
    'Document metadata flags/counts retain boolean/numeric types instead of truthy\n'
    'strings. Unparsed content and tagging properties are null/unknown. Consumers\n'
    'must honor NOT_TESTED and typed flags rather than interpreting a string zero\n'
    'as true. Existing CSV consumers must tolerate the appended state columns.\n\n'
    'Historical executions do not acquire invented successful stages, browser versions,')
start=text.index('Measured baseline:')
end=text.index('## Validation ledger and acceptance')
text=text[:start]+f'''The final controlled source fingerprint is
`{metrics['engine_provenance']['engine_fingerprint']}`.
`completion-source.json` freezes {metrics['source_files_checked']} files; `completion-measurements.json`
records zero subsequent source mismatches. Both fixtures have identical before/after
hashes, shared limits, URLs and viewport where applicable. Chromium is **158.0.8127.18**.
The engine/rule implementation is the intentional treatment. New AI bounds do not
introduce inference into these deterministic measurements.

| Controlled observation | Archived source | Delivery source |
|---|---:|---:|
| Unnamed-button observations persisted | 20 / 27 | 27 / 27 |
| Measured numbered contrast targets persisted | 0 / 2 | 2 / 2, grouped as one root cause |
| 305-control bounded keyboard result | PASS | NEEDS_REVIEW |
| Newsletter ARIA name incorrectly reported missing | No | No |
| Unnamed neighbour / missing image alt detected | Yes / Yes | Yes / Yes |
| Explicit empty-alt control incorrectly failed | No | No |
| Detection assertions | 5 / 9 | 9 / 9 |
| Direct fixture runtime, one run | 16.0305 s | {metrics['direct']['after']['runtime_seconds']} s |
| Complete pipeline assertions | 8 / 11 | 11 / 11 |
| Complete pipeline runtime, one run | 39.264 s | {metrics['pipeline']['after']['runtime_seconds']} s |
| Root causes / occurrences in complete pipeline | 1 / 1 | 1 / 1 |
| PDF pages | 12 | 10 |

These are engineering regression expectations, not independently adjudicated ground
truth. Precision, recall, false-positive and false-negative rates are **not calculable**
from this evidence. Runtime samples are not a statistical performance comparison;
extra capture/provenance accounting has a cost. PDF length fell because incorrect
journey membership duplicated a finding; the finding remains in the appendix.
The initial harness incorrectly required two contrast root causes instead of two
affected target occurrences. The corrected oracle preserves both occurrences and
permits valid grouping; all earlier measurements remain available.

Delivery pipeline: **8 candidates = 3 inspected + 3 skipped + 1 discovery failure +
1 redirect**. Three page records loaded and completed the configured pipeline;
zero page-audit failures is separate from the one failed discovery URL. All three
pages are outside the fixture's keyword journeys and remain visible. Two documents
were discovered: one fetch failed, one downloaded but failed parsing; **zero documents
successfully parsed or audited**. Screenshot accounting: **218 records = 24 attempted
and captured + 194 explicitly not attempted**, zero failed attempts in this fixture.
Capture-failure behavior is covered separately by regressions. Provider requests: **0**.

Final real Qwen full-engine run (`live-targeted-completion/results.json`): **1 request,
1 successful response, 0 retries/errors**, {ai['telemetry']['token_usage']['prompt_eval_count']} prompt / {ai['telemetry']['token_usage']['eval_count']} output tokens,
**{ai['telemetry']['summed_latency_seconds']:.3f} s** measured provider latency, **{ai['runtime_seconds']:.3f} s** fixture runtime. The detected
link failure remains FAIL / OPEN, the single advisory is PENDING_REVIEW, and there
are zero human decisions. All seven integration assertions and all four exports pass.
The earlier HTTP 400 and its failed attempt remain in `live-targeted-verified/`;
it is DET-28's reproduction, not a successful inference.

Separate final persistent-cache smoke (`ollama-completion/results.json`): **1 request,
1 success, then 1 cache hit through a new wrapper**, no additional request,
{smoke['persisted_telemetry']['token_usage']['prompt_eval_count']} prompt / {smoke['persisted_telemetry']['token_usage']['eval_count']} output tokens and **{smoke['persisted_telemetry']['summed_latency_seconds']:.3f} s** measured provider latency.
It validates transport/schema/cache, not production eligibility or advice accuracy.

The initial live Gemma vision fixture reached its custom 90-second cold-start limit:
one sent timeout, one retry blocked by the one-request budget, review-required fallback.
This is retained in `live-vision-finalized/results.json`; it proves bounded failure
handling and does not prove visual advice correctness. The default configured
`qwen2.5vl:7b` tag is absent locally; no model was downloaded. Installed capability
responses are in `runtime-model-capabilities.json`. Visual routing is regression-tested.

''' + (f"An adjusted live vision fixture also passed: `{vision_path.relative_to(root).as_posix()}`.\n"
    f"It sent one `gemma4:e2b-it-qat` request with one schema-valid response, zero\n"
    f"errors/retries, {vision['telemetry']['token_usage']['prompt_eval_count']} prompt / {vision['telemetry']['token_usage']['eval_count']} output tokens, **{vision['telemetry']['summed_latency_seconds']:.3f} s** provider latency\n"
    f"and **{vision['runtime_seconds']:.3f} s** fixture runtime. No classification accuracy is inferred.\n"
    "It uses a smaller synthetic crop, the default 1500-token ceiling and a longer\n"
    "cold-start timeout. The intermediate 450-token trial returned no valid schema\n"
    "and is retained separately. Its separate\n"
    "telemetry is not merged with the timed-out run or the Qwen runs.\n\n" if vision and vision.get('passed') else
    "Successful live visual inference remains unverified; hosted visual adequacy\nassessment is unsupported and returns review-required rather than a guessed verdict.\n\n")+text[end:]
start=text.index('| Criterion | Current status |')
end=text.index('## Limitations and follow-up evidence')
rows=[
('Architecture and baseline documented','PASS','Baseline XML/logs, 223 archived hashes, reconnaissance register'),
('Newsletter and accessible-name regressions','PASS','test_accessible_name_regressions.py; 9/9 direct fixture'),
('Unique/missing/duplicate/unstable selector identity','PASS','test_master_identity.py; lifecycle and preview tests'),
('Image/focus evidence and actual keyboard actions','PASS','Image/focus browser suites; 305-control trace, NEEDS_REVIEW'),
('Failed inspections never imply PASS','PASS','test_master_scan_pipeline.py; extended inspection reproductions'),
('Discovery/attempt/full/partial/failure scope accounting','PASS','11/11 pipeline assertions; page/title/CSS scope tests'),
('Failed or unparsed documents are NOT_TESTED','PASS','PDF tests; three DET-29 flag/content regressions; final PDF page 6'),
('Deterministic mode sends zero provider requests','PASS','Provider traps in pipeline benchmark and test_master_scan_pipeline.py'),
('Targeted AI gating, schema, budgets and routing','PASS','AI regression suites; final full-engine Qwen response; timeout fallback'),
('Persistent cache and telemetry reconcile','PASS','ollama-completion/results.json; cache/context/budget tests'),
('AI advice separated from findings and explicit reviews','PASS','test_advisory_cli.py; test_master_scan_pipeline.py; PENDING_REVIEW / OPEN exports'),
('Preview / live rescan / source / deployment distinctions','PASS','Lifecycle and grouped original-target regressions; no source revision invented'),
('Screenshot attempts, identity and artifact integrity','PASS','Capture/navigation/epoch/hash tests; 218 reconciled pipeline records'),
('HTML / JSON / PDF / CSV state consistency','PASS','Full export isolation regression; 18 final PDF pages rendered and reviewed'),
('Comparisons identify missing/different/unknown coverage','PASS','CLI old/new UNKNOWN; identical report COMPARABLE; zero inferred fixes'),
('Controlled before/after benchmark','PASS','Identical fixture hashes/shared inputs, 9/9 and 11/11 current checks'),
('All required local regression/integration/static checks','PASS',f'{passed} passed, {skipped} skipped, zero failures; Ruff, compile, dependencies, W3C anchors'),
('Final diff and protected artifacts reviewed','PASS','completion-changed-files.json; frozen-source/protected hashes; archive integrity'),
('Documentation and configuration reflect the implementation','PASS','Current README/guide/handoff, schema contract, exact tested runbook below'),
('All identified high-priority reproducible defects','PASS','DET-01 through DET-31, focused reproductions and complete suite'),
('Live installed vision inference',vision_status,'Adjusted fixture results if present; initial bounded timeout retained'),
('Default qwen2.5vl:7b tag availability','BLOCKED','Not installed locally; explicit installed Gemma configuration passed without downloading models'),
('Hosted-provider end-to-end execution','NOT TESTED','No hosted credentials used; explicit local-only validation'),
('Remote CI','NOT TESTED','No .github workflow in this checkout; local complete checker used'),
('Production 294/296 counts, journeys and cache root causes','BLOCKED','Original DB, JSON/HTML/PDF, config/scope and model receipts unavailable'),
('Production precision/recall and false-positive/negative rates','BLOCKED','Independent adjudicated paired ground truth unavailable'),
('Actual external source/deployment repair','BLOCKED','No client source/deployment supplied; proposals/previews cannot establish implementation'),
('Exhaustive WCAG / all interaction states / complete AccName implementation','NOT TESTED','Automated supported subsets only; report capability matrix and limitations'),
]
table='| Criterion | Status | Evidence / boundary |\n|---|---|---|\n'+'\n'.join('| '+' | '.join(row)+' |' for row in rows)+'\n\n'
history=f'''Complete completion check: **{passed} passed, {skipped} skipped, 0 failed**, {total} collected,
pytest/JUnit duration **{duration:.3f} s**, checker wall time **{receipt['seconds']:.3f} s**.
Evidence: `completion-validation.log`, `completion-validation-junit.xml`,
`completion-validation-exit.json`. No source/test/config edits followed the freeze.

The first complete implementation candidate had 916 passes, 18 failures and 8 skips.
Those failures exposed obsolete proof fixtures, unscoped review expectations, invalid
PNG fixtures, unbounded MagicMock configuration and old cache/selector semantics.
Fixtures now supply actual unique live-target proof, valid image bytes and typed
configuration. Assertions retain original target identity, canonical FAIL/OPEN state
and new evidence boundaries. No golden expected findings were changed. Later complete
candidates were deliberately interrupted after new reproduced defects; their nonzero
receipts remain retained and are not called passing runs. The completed accepted
candidate had **962 passed, 2 failed, 8 skipped in 1650.80 s**: both input-packet
failures were genuine capture-guard regressions. Isolated reproduction proved that
Playwright's default caret suppression added an empty inline style attribute.
Packet captures now preserve caret state. All 53 affected name/capture/identity/
artifact tests pass, including a positive input crop and rejection of a real label
mutation. The completion run uses fail-fast; a passing run still executes every
collected test. Failure lines are monitored directly rather than only progress tails.

Eight skips require missing historical Scan 7/53/84/278, optional Neo reference, or
the old default report artifact. Fresh isolated PDFs and all report formats were
tested independently; missing historical inputs were not manufactured. Exact skip
reasons are retained in the completion JUnit XML. LF/CRLF notices are Git working-tree
normalization warnings; `git diff --check` passes. Editable installation's metadata
and hardlink-copy notices did not prevent compatible installation.

Skeptical review covered original-target identity, grouped occurrences, unchanged
human decisions, artifact mutation, same-URL reloads, delayed requests, CSS journey
classification, model routing and false PDF booleans. All 10 deterministic and 8 AI
report pages were rendered and visually inspected; key pages were also inspected at
full size. This is presentation QA, not human adjudication of accessibility findings.

Two harness/setup failures were corrected without calling them product successes:
the first live fixture supplied an unsupported `scope_profile` keyword before the
engine ran, and direct invocation of the PDF renderer hit Windows execution policy.
The fixture now uses the real API signature; the read-only renderer ran with a
process-local execution-policy override and all expected PNG pages were counted.
No persistent Windows policy was changed. Initial command output alone was not
completion as proof that pages rendered.

'''
text=text[:start]+table+history+text[end:]
text+='''
## Changed files and tested runbook

The exact modified/added file inventory is `completion-changed-files.json`, and the
tested implementation/config/test hashes are `completion-source.json`. Main changes
are mapped in the defect table. New modules provide advisory review, page execution,
capture accounting, implementation provenance, and their CLI integration. New
regression files cover detection retention, artifact integrity, target identity,
render classification, AI evidence, complete pipeline and advisory review. Added
evaluation runners cover archived/current detection, complete pipeline and local cache.

These commands were exercised from `G:\\Larry\\IAAP-audit`:

```powershell
uv pip install --python .venv/Scripts/python.exe -e '.[dev]'
.venv\\Scripts\\python.exe scripts/check_project.py
.venv\\Scripts\\python.exe -m compileall -q src scripts eval
uv pip check --python .venv/Scripts/python.exe
.venv\\Scripts\\python.exe scripts/check_wcag_anchors.py
git diff --check
```

The complete checker was run with `PYTEST_ADDOPTS` supplying verbose names,
durations, a dedicated JUnit path and a dedicated basetemp; the exact environment
and command are in `completion-validation-exit.json`. It runs Ruff and all tests.
Supplemental command outputs are in `completion-supplemental-validation.json`.

Controlled deterministic scan, HTML/JSON/PDF/CSV generation, and before/after runs:

```powershell
.venv\\Scripts\\python.exe eval/run_detection_benchmark.py --source-root output/master-detection-2026-11-12/baseline-source-tree/src --phase baseline --output output/master-detection-2026-11-12/benchmark-before-release
.venv\\Scripts\\python.exe eval/run_detection_benchmark.py --phase current --output output/master-detection-2026-11-12/benchmark-after-completion
.venv\\Scripts\\python.exe eval/run_pipeline_benchmark.py --source-root output/master-detection-2026-11-12/baseline-source-tree/src --phase baseline --output output/master-detection-2026-11-12/pipeline-before-release
.venv\\Scripts\\python.exe eval/run_pipeline_benchmark.py --phase current --output output/master-detection-2026-11-12/pipeline-after-completion
```

Each fixture refuses an existing destination. Choose a fresh output directory for
a new run; the paths above identify the retained tested runs. Loopback authorization
is confined to the test harness, without changes to production authorization policy.

Real targeted AI browser-to-report fixture and separate local cache smoke:

```powershell
.venv\\Scripts\\python.exe output/master-detection-2026-11-12/run_live_targeted_completion.py
.venv\\Scripts\\python.exe output/master-detection-2026-11-12/run_live_vision_completion.py
.venv\\Scripts\\python.exe eval/run_ollama_smoke.py --model qwen2.5:7b --output output/master-detection-2026-11-12/ollama-completion
```

The targeted fixture's output directory is explicit in its script and also refuses
overwrite. It tests one real semantic finding with a one-request budget; it does
not edit a client website. Run-specific issue/fix inventories are under `raw/logs/`.
The fixture model is an installed text model; visual routing uses an explicitly
configured image-capable model and does not download missing tags.

Actual comparison CLI commands:

```powershell
.venv\\Scripts\\a11y-audit.exe diff output/master-detection-2026-11-12/pipeline-before-release/report.json output/master-detection-2026-11-12/pipeline-after-completion/report.json --json
.venv\\Scripts\\a11y-audit.exe diff output/master-detection-2026-11-12/pipeline-after-completion/report.json output/master-detection-2026-11-12/pipeline-after-completion/report.json --json
```

The first is UNKNOWN because original engine/identity/execution metadata is absent;
its unmatched records do not prove either improvement or regression. The self-check
is COMPARABLE with one persistent occurrence and zero fixes; it demonstrates metadata
and identity stability for that report. Neither CLI result is an accuracy estimate.

Prioritized remaining work: obtain original 294/296 artifacts and exact configuration;
independently adjudicate a frozen representative dataset; then validate source and
deployment references for actual implemented repairs. Additional browser states,
nested contexts, unsupported document formats and hosted provider integrations need
their own explicit evidence before broader capability claims.
'''
path.write_text(text,encoding='utf-8')

headline=f'Delivery validation: **{passed} passed, {skipped} optional-artifact skips, zero failures**. '
headline+='Controlled fixtures retain 27/27 unnamed-button targets and both contrast targets; '
headline+='9/9 detection and 11/11 pipeline checks pass. Live local Qwen and persistent cache checks pass. '
headline+='See the dossier for blocked production accuracy/historical comparisons and remaining limits.\n'
readme=root/'README.md'
r=readme.read_text(encoding='utf-8')
r=r.replace('Verified 2026-11-12: **877 tests passed, 8 optional-artifact tests skipped**;',
    'Earlier accuracy-upgrade validation (historical snapshot, 2026-11-12): **877 tests passed, 8 optional-artifact tests skipped**;')
anchor='acceptance evidence. Validation statements for the earlier upgrade below are dated history.\n'
r=r.replace(anchor,anchor+'\n'+headline)
readme.write_text(r,encoding='utf-8')
handoff=root/'PROJECT_HANDOFF.md'
h=handoff.read_text(encoding='utf-8')
anchor='assessments below describe the earlier source snapshot.\n'
h=h.replace(anchor,anchor+'\n'+headline)
handoff.write_text(h,encoding='utf-8')
guide=root/'PROJECT_GUIDE.md'
g=guide.read_text(encoding='utf-8')
g+='\nCurrent detection validation: '+headline
guide.write_text(g,encoding='utf-8')
issue=root/'ISSUE_FIX_LOG.md'
i=issue.read_text(encoding='utf-8')
anchor='## Accuracy upgrade'
index=i.index(anchor)
i=i[:index]+headline+'\nFinal exact commands, test counts, source receipts, benchmark limitations and all\nacceptance states are in the detection dossier. No historical DB or golden dataset\nwas changed; final hashes match their recorded validation references.\n\n'+i[index:]
issue.write_text(i,encoding='utf-8')
print(json.dumps({'tests':total,'passed':passed,'skipped':skipped,'failures':failed,'pytest_seconds':duration,'checker_seconds':receipt['seconds'],'vision_status':vision_status}))


