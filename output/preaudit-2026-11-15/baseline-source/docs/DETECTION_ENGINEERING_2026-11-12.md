# Detection and evidence engineering — 2026-11-12

This work follows `iaap_audit_master_engineering_prompt (1).md`. It supersedes
the older upgrade's working restrictions. Core detection, lifecycle, export and
AI-budget completion gates were tested on the frozen completion source. Optional
integrations and unavailable historical/production evidence have explicit statuses below.

Reliability defects were reproduced in the actual implementation, including lost
confirmed detections, unsupported source-verification claims, overwritten evidence,
and incorrect coverage accounting. Synthetic regression results establish specific
behaviour; they do not establish production precision, recall, or legal conformance.

## Baseline and available evidence

Before production edits, the complete suite passed: **877 passed, 8 skipped**,
zero failures, pytest time **640.25 seconds**, command wall time **646.239 seconds**.
Repository Ruff passed. The baseline revision and 223 implementation/config/test
hashes were saved, and the exact files were archived for a controlled comparison.

Evidence is in [`output/master-detection-2026-11-12`](../output/master-detection-2026-11-12/):
`baseline-source.json`, `baseline-source-tree/`, `baseline-exit.json`,
`baseline-junit.xml`, `baseline-pytest.log`, and `reconnaissance-register.json`.
`reproduction-before.json` and `additional-reproduction-before.json` record
browser/database reproductions before corrections. Subsequent reproduction logs
record defects exposed during the implementation and validation loop.

Scans **294 and 296 are unavailable** in the supplied default database (IDs 1–4)
and available report inventory. The ten available old PDFs identify isolated Scan 1.
Their reported production counts cannot be independently verified or compared.
No historical database, existing report, benchmark label, golden expectation,
or human-review flag is intentionally rewritten by this work.

## Architecture and boundaries

```mermaid
flowchart TD
  CLI[CLI / local UI] --> CFG[Validated configuration and domain authorization]
  CFG --> CRAWL[Safe discovery / URL ledger / template sampling]
  CRAWL --> NAV[Isolated Chromium navigation / final URL validation]
  NAV --> EXEC[Page execution record]
  EXEC --> AXE[Pinned axe and custom deterministic checks]
  AXE --> DOC[Document retrieval / parsing / supported checks]
  DOC --> EV[DOM, accessibility tree, screenshot attempts and hashes]
  EV --> OCC[Persisted findings and exact occurrences]
  OCC --> AI[Optional bounded, targeted AI advisories]
  OCC --> LIFE[Independent finding / remediation / verification lifecycle]
  AI --> REVIEW[Generated / pending / explicit review / invalidation]
  LIFE --> MODEL[Shared normalized report context]
  REVIEW --> MODEL
  MODEL --> EXPORT[HTML / PDF / JSON / CSV]
```

Deterministic checks remain authoritative. AI advisories cannot resolve a finding.
Remediation templates propose changes; isolated snapshots can preview them. This
tool has no target website source repository to patch. It does not deploy fixes.
An explicit implementation reference plus positive, fresh, unique target evidence
is required for canonical verification, including every grouped occurrence.
A live target rescan does not establish a repository revision or deployment identity;
those fields remain unknown unless independently supplied. Preview metadata is
separate from rescan observations and canonical lifecycle states.

AI call paths inspected: scan keyboard interpretation, contextual triage, image
purpose, recommendation generation, manual-review drafting, decorative review,
legacy analyzers, direct Ollama decision/suggestion APIs, cache, retries, escalation,
and optional hosted transport. The direct Ollama APIs now share the bounded wrapper.

## Root causes and corrections

| ID | Root cause and correction | Main files | Regression evidence |
|---|---|---|---|
| DET-01 | Review cap also truncated confirmed axe nodes. Persist every FAIL node; limit only incomplete review detail. | `checks/axe_runner.py` | 27 buttons at caps 0, 2, 20; initial failing suite |
| DET-02 | Punctuation, numbering and card classes triggered blanket exemptions. Remove those suppression paths from ingestion, semantic checks and triage. | `_common.py`, `semantic.py`, `quality_gate.py`, `triage.py` | Numbered contrast and styled-card browser cases |
| DET-03 | Fresh aggregate/wrong/ambiguous/preview PASS could verify a source change. Require exact selector, one measured match, supported live context and all affected occurrences. | `decision/lifecycle.py` | Invalid proof, group omission/FAIL/preview and valid unique target tests |
| DET-04 | Local numeric IDs and disappearance implied a fix. Compare structured occurrence identities and provenance; retain `removed_unverified` and ambiguous records. | `report/diff.py` | Omitted page, reused IDs, severity change, duplicate observations |
| DET-05 | Reaching the 300-Tab limit could report all controls reachable. Retain the action trace and report incomplete traversal as review. | `checks/keyboard.py` | Actual Chromium traversal with 305 controls |
| DET-06 | Pending/failed page records counted as inspected; no durable completeness record. Record navigation, required/completed/failed stages and full/partial/failed/unknown coverage separately. | `crawler/execution.py`, `scan.py`, `pageset.py`, report | Page-set and execution-summary regressions |
| DET-07 | AI likely-false-positive advice automatically changed the canonical state. Persist an advisory with review state; retain deterministic FAIL and OPEN. | `scan.py`, `ai/advisories.py`, report | Browser-to-HTML/PDF/JSON/CSV advisory-isolation test |
| DET-08 | Every failure was sent for model remediation. Deterministic templates handle settled failures; only explicit semantic ambiguity qualifies for optional advice. Preserve the original selector. | `remediation/suggest.py`, `scan.py` | Missing-name advice makes zero model calls |
| DET-09 | Valid advice containing “Error” was discarded; cache context was incomplete. Version keys with schema, prompts, rules, provider, model, evidence and settings. Record actual requests, invalidations, latency and available token counts. | `ai/call_wrapper.py`, `ollama_client.py` | Persistent-cache, seed/context and real Ollama smoke |
| DET-10 | Capture exceptions and skips were not accounted for; repeated calls overwrote target artifacts. Use unique target/attempt paths, hashes and durable failure/skip records. | `evidence/capture.py`, `packet.py`, `screenshot_ledger.py` | Overwrite reproduction; hidden, obstructed, ambiguous and valid crop tests |
| DET-11 | Resume reused checkpoints across configuration/implementation changes. Bind checkpoints to exact inputs, implementation, rule data, output and installed browser binary; refuse mixed partial executions. | `provenance.py`, `scan.py` | Resume-shape integration tests and compatibility checks |
| DET-12 | Invalid limits/timeouts/confidence could reach runtime. Validate bounds and finite values at configuration construction. | `config.py`, `config/default.yaml` | Parameterized invalid-bound tests |
| DET-13 | Nested axe frame/shadow paths were flattened to top-document CSS. Preserve the full path and qualify capture, preview and verification as unsupported. | axe, capture, packet, templates, lifecycle | Nested-target regressions |
| DET-14 | Discovery clicked broad navigation/keyword buttons and could extract from a changed page. Restrict exploration to controlled disclosures and block non-read requests/main-frame navigation during exploration. | `crawler/discovery.py` | Dangerous keyword action plus valid disclosure fixture |
| DET-15 | Browser exceptions became empty “no concerns” PASS results. Orientation, meaningful sequence and sensory checks now retain inspection errors as review; orchestrator records failed stages as NOT_TESTED. | `checks/extended.py`, `scan.py` | Three failed-inspection reproductions |
| DET-16 | Automatic prior-scan observations used only the representative page. Evaluate every occurrence; no passing observation for omitted, failed or preview-only siblings. | `decision/verification.py` | Group recheck reproduction and regressions |
| DET-17 | Legacy analyzers could use another page's evidence, stale caches, and bypass scan budgets. Bind evidence to page and content, fix candidate applicability, and share bounded transport. | `ai/analyzers.py`, `ollama_client.py` | Foreign-evidence, cache and zero-budget reproductions |
| DET-18 | Contrast rationale invented hardcoded colours/ratio; merging preferred a rule name without its observation. Use recorded values or explicit missing evidence, and preserve the authoritative observation packet. | `severity_rubric.py`, `fingerprint.py`, report | Rationale and merge reproductions; gold-link invariant |
| DET-19 | Global historical reviews inflated scan acceptance totals. New review events belong to a finding and its evidence; unscoped legacy reviews are retained without attributing them to a new scan. | `ai/advisories.py`, `advisory_cli.py`, report | Unrelated-review reproduction and advisory-review isolation |
| DET-20 | Document bytes implied successful parsing and checks. Require explicit stage proof; preserve unknown historical execution and failed retrieval/parse as untested. | `checks/pdf_checker.py`, report | Legacy bytes reproduction; failed fetch/parse tests |
| DET-21 | CSV omitted stable rule and canonical state dimensions. Append those fields while keeping existing columns and formula protections. | `report/builder.py` | Full export isolation test |
| DET-22 | Reports embedded replaced or invalid screenshot bytes, bound advice ignored external file changes, and capture success could refer to a different document. Verify actual image bytes/digests on export, invalidate changed evidence bindings, persist the accepted document before checks and reject captures after navigation. Preserve valid solid-colour target crops. | `report/builder.py`, `ai/advisories.py`, capture/packet/keyboard ledger, `scan.py` | Four initial integrity failures, navigation reproduction, invalid-inline/solid-crop reproductions; `test_master_artifact_integrity.py` |
| DET-23 | A detached clone lost rendered text; low-density readable pages became BLANK/PARTIAL, and inspection exceptions invented a monochrome blank viewport. Read live rendered text, retain short readable pages, record real DOM/pixel inspection availability and qualify inspection failures as PARTIAL. | `crawler/render_quality.py` | Real pipeline pilot plus three initial failures in `test_master_render_quality.py` |
| DET-24 | Uniqueness alone accepted positional selectors, same-URL document replacement and a different node replacing a capture target. Block positional/index selectors from automatic source verification; bind captures to the accepted document epoch and the actual browser target object, with before/after target markup checks for packets. | `decision/lifecycle.py`, `scan.py`, screenshot ledger, capture and packet | Four initial failures in `test_master_identity.py`; same-URL reload reproduction |
| DET-25 | CSS attribute selectors became regex character classes, inventing journey membership and repeated business scope. Match literal CSS fragments with identifier boundaries; inherit actual page/occurrence journey classification and keep execution summaries aligned with the final mapping. Unmatched findings remain visible in the appendix. | `scope.py`, `crawler/execution.py` | Rendered pipeline evidence, six CSS cases and page-title/repeated-execution regression in `test_journey_scope.py` |
| DET-26 | The legacy evaluation harness hardcoded a GPU and 24 GB RAM rather than measuring them. Record actual platform/processor/GPU when available and explicit unmeasured memory. | `eval/run_eval.py` | Initial failing hardware-metadata test; seven evaluation tests pass |
| DET-27 | The discovery request guard ended when `click()` returned, allowing a disclosure's delayed POST to escape. Keep the read-action guard until the discovery page closes. | `crawler/discovery.py` | Local-server delayed-POST reproduction and discovery integration suite |
| DET-28 | Generic text triage attached a screenshot to a text-only model, causing a real Ollama HTTP 400; existing-alt visual fallback also selected the text model. Keep nonvisual payloads text-only, and route supported local visual adequacy assessment to the configured vision model. Purpose alone does not establish inadequate alt text. | `ai/triage.py` | Three failing routing cases, 68 passing affected tests, real corrected text-model end-to-end fixture |
| DET-29 | PDF report normalization stringified SQLite zero flags, making them truthy; failed/unparsed documents could also inherit an image-only badge. Preserve numeric flag types, retain missing content classification as unknown, and prioritize NOT_TESTED presentation. | `report/builder.py`, report template | Rendered PDF discovery, two failed content regressions and corrected false-flag reproduction; `test_master_evidence_ai.py` |
| DET-30 | After separating text and vision payloads, the advisory validator still accepted a screenshot citation from a text model that received no pixels. Restrict allowed references to fields actually sent; version the triage task as v4. Valid DOM-based confirmations remain supported. | `ai/triage.py` | `withheld-pixels-reproduction.log`: valid DOM case passes, unsupported pixel citation fails; affected AI regression suites |
| DET-31 | Strict capture continuity rejected inputs because Playwright's default caret suppression left an empty inline style attribute. Preserve caret state during packet capture so screenshots do not create that mutation. Keep actual node and label mutation rejection strict. | `evidence/packet.py` | Two existing name-packet failures; `caret-mutation-reproduction.json` proves the default mutation and its absence with `caret=initial`; input-positive and real-label-change regressions |

The work also corrected a keyword collision introduced in the new profiling wrapper:
passing a PDF operation's `timings` argument collided with the wrapper's argument.
Focused integration output exposed it; the wrapper parameter is now distinct.
This is recorded as a validation correction, not a pre-existing baseline defect.

Validation exposed an additional fixture mistake: a new PDF regression initially
had thirteen SQL placeholders for twelve columns. That setup failure is retained
in `document-flags-reproduction.log`; the corrected fixture then reproduced the
actual truthiness defect in `document-flags-corrected-reproduction.log` before
the type-preserving correction. Neither setup failure is counted as detection evidence.

## Report and migration contract

Canonical JSON is **report schema 3**. Added fields include page execution and
completeness, screenshot attempt accounting, AI advisory states/history, implementation
provenance, and page/rule execution metadata for comparisons. Jira CSV appends
`rule_id`, `finding_status`, `remediation_status`, `verification_status`, and
`triage_verdict`. HTML/PDF render the same normalized context used by JSON/CSV.

Comparison JSON is **schema 2**, counts occurrences, and separates new, persistent,
changed, unobserved/unverified and uncertain identities. Missing provenance or
coverage is UNKNOWN; material differences prevent a comparable-run claim.
`fixed` remains empty: disappearance alone is never source-verification evidence.
Use canonical lifecycle history for independently proved remediation.

Document metadata flags/counts retain boolean/numeric types instead of truthy
strings. Unparsed content and tagging properties are null/unknown. Consumers
must honor NOT_TESTED and typed flags rather than interpreting a string zero
as true. Existing CSV consumers must tolerate the appended state columns.

Historical executions do not acquire invented successful stages, browser versions,
capture attempts or reviewer decisions. Existing records remain available.
Unscoped legacy human decisions need explicit rebinding to current finding/evidence
before they can be attributed to a new scan. Accepting advice never resolves a FAIL.

`FULL` means the configured automated page pipeline completed. It does not mean
every WCAG criterion, state, interaction, iframe, shadow tree or document was tested.
`axe-only` pages remain PARTIAL. Discovery failures/redirects/duplicates are separate
from audit-stage failures. With `--scope-only`, journey-matched pages receive deep
checks and other accepted pages receive axe-only; they are retained in the ledger.
Screenshots and content-image inventory use different denominators. Retries are
individual capture attempts. Solid-colour target pixels are valid when the target
is uniquely resolved and qualified; image entropy alone cannot establish absence.
Stored capture success describes the original attempt. Export-time integrity is
separate: changed bytes produce a mismatch note, invalid images are withheld, and
legacy images without a digest retain UNKNOWN integrity. Advisory evidence binding
also includes the current file digest or explicit unavailability. A changed binding
expires the advice without rewriting its original review history.

## Controlled measurements

`eval/run_detection_benchmark.py` uses isolated SQLite and routed fixture HTML,
identical URLs/viewport and the same installed Chromium. The before run imports
the archived source path explicitly. It records fixture/source hashes and paths.
It never changes existing golden datasets or claims independent human adjudication.

The final controlled source fingerprint is
`a7d671763dabf5ce2486e26dfc100c3b087ca56a919bc79632f5528ba70523aa`.
`completion-source.json` freezes 252 files; `completion-measurements.json`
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
| Direct fixture runtime, one run | 16.0305 s | 17.7324 s |
| Complete pipeline assertions | 8 / 11 | 11 / 11 |
| Complete pipeline runtime, one run | 39.264 s | 33.99 s |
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
1 successful response, 0 retries/errors**, 879 prompt / 210 output tokens,
**47.879 s** measured provider latency, **76.073 s** fixture runtime. The detected
link failure remains FAIL / OPEN, the single advisory is PENDING_REVIEW, and there
are zero human decisions. All seven integration assertions and all four exports pass.
The earlier HTTP 400 and its failed attempt remain in `live-targeted-verified/`;
it is DET-28's reproduction, not a successful inference.

Separate final persistent-cache smoke (`ollama-completion/results.json`): **1 request,
1 success, then 1 cache hit through a new wrapper**, no additional request,
162 prompt / 65 output tokens and **25.343 s** measured provider latency.
It validates transport/schema/cache, not production eligibility or advice accuracy.

The initial live Gemma vision fixture reached its custom 90-second cold-start limit:
one sent timeout, one retry blocked by the one-request budget, review-required fallback.
This is retained in `live-vision-finalized/results.json`; it proves bounded failure
handling and does not prove visual advice correctness. The default configured
`qwen2.5vl:7b` tag is absent locally; no model was downloaded. Installed capability
responses are in `runtime-model-capabilities.json`. Visual routing is regression-tested.

An adjusted live vision fixture also passed: `output/master-detection-2026-11-12/live-vision-completion/results.json`.
It sent one `gemma4:e2b-it-qat` request with one schema-valid response, zero
errors/retries, 511 prompt / 637 output tokens, **26.893 s** provider latency
and **34.078 s** fixture runtime. No classification accuracy is inferred.
It uses a smaller synthetic crop, the default 1500-token ceiling and a longer
cold-start timeout. The intermediate 450-token trial returned no valid schema
and is retained separately. Its separate
telemetry is not merged with the timed-out run or the Qwen runs.

## Validation ledger and acceptance

All commands run from `G:\Larry\IAAP-audit` with `.venv\Scripts\python.exe`.
The local `scripts/check_project.py` runs repository Ruff and the full pytest suite.
There is no `.github` workflow directory in this checkout; no remote CI run is implied.

| Criterion | Status | Evidence / boundary |
|---|---|---|
| Architecture and baseline documented | PASS | Baseline XML/logs, 223 archived hashes, reconnaissance register |
| Newsletter and accessible-name regressions | PASS | test_accessible_name_regressions.py; 9/9 direct fixture |
| Unique/missing/duplicate/unstable selector identity | PASS | test_master_identity.py; lifecycle and preview tests |
| Image/focus evidence and actual keyboard actions | PASS | Image/focus browser suites; 305-control trace, NEEDS_REVIEW |
| Failed inspections never imply PASS | PASS | test_master_scan_pipeline.py; extended inspection reproductions |
| Discovery/attempt/full/partial/failure scope accounting | PASS | 11/11 pipeline assertions; page/title/CSS scope tests |
| Failed or unparsed documents are NOT_TESTED | PASS | PDF tests; three DET-29 flag/content regressions; final PDF page 6 |
| Deterministic mode sends zero provider requests | PASS | Provider traps in pipeline benchmark and test_master_scan_pipeline.py |
| Targeted AI gating, schema, budgets and routing | PASS | AI regression suites; final full-engine Qwen response; timeout fallback |
| Persistent cache and telemetry reconcile | PASS | ollama-completion/results.json; cache/context/budget tests |
| AI advice separated from findings and explicit reviews | PASS | test_advisory_cli.py; test_master_scan_pipeline.py; PENDING_REVIEW / OPEN exports |
| Preview / live rescan / source / deployment distinctions | PASS | Lifecycle and grouped original-target regressions; no source revision invented |
| Screenshot attempts, identity and artifact integrity | PASS | Capture/navigation/epoch/hash tests; 218 reconciled pipeline records |
| HTML / JSON / PDF / CSV state consistency | PASS | Full export isolation regression; 18 final PDF pages rendered and reviewed |
| Comparisons identify missing/different/unknown coverage | PASS | CLI old/new UNKNOWN; identical report COMPARABLE; zero inferred fixes |
| Controlled before/after benchmark | PASS | Identical fixture hashes/shared inputs, 9/9 and 11/11 current checks |
| All required local regression/integration/static checks | PASS | 966 passed, 8 skipped, zero failures; Ruff, compile, dependencies, W3C anchors |
| Final diff and protected artifacts reviewed | PASS | completion-changed-files.json; frozen-source/protected hashes; archive integrity |
| Documentation and configuration reflect the implementation | PASS | Current README/guide/handoff, schema contract, exact tested runbook below |
| All identified high-priority reproducible defects | PASS | DET-01 through DET-31, focused reproductions and complete suite |
| Live installed vision inference | PASS | Adjusted fixture results if present; initial bounded timeout retained |
| Default qwen2.5vl:7b tag availability | BLOCKED | Not installed locally; explicit installed Gemma configuration passed without downloading models |
| Hosted-provider end-to-end execution | NOT TESTED | No hosted credentials used; explicit local-only validation |
| Remote CI | NOT TESTED | No .github workflow in this checkout; local complete checker used |
| Production 294/296 counts, journeys and cache root causes | BLOCKED | Original DB, JSON/HTML/PDF, config/scope and model receipts unavailable |
| Production precision/recall and false-positive/negative rates | BLOCKED | Independent adjudicated paired ground truth unavailable |
| Actual external source/deployment repair | BLOCKED | No client source/deployment supplied; proposals/previews cannot establish implementation |
| Exhaustive WCAG / all interaction states / complete AccName implementation | NOT TESTED | Automated supported subsets only; report capability matrix and limitations |

Complete completion check: **966 passed, 8 skipped, 0 failed**, 974 collected,
pytest/JUnit duration **1841.211 s**, checker wall time **1843.080 s**.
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

## Limitations and follow-up evidence

Accessible-name regression coverage uses axe/Chromium authority plus the documented
custom subset. It is not proof of a complete independent AccName implementation.
Nested frame/shadow remediation remains unsupported and explicit. Keyboard traversal
and focus pixels are bounded samples; dynamic/modal interaction completeness cannot
be inferred from a single initial state. PDF checks cover supported metadata,
structural flags, extraction and form properties; semantic alternatives, reading
order and assistive usability need additional evidence. Other office formats are
not silently assigned successful PDF coverage.

Capture guards detect navigation epochs and sampled target replacement/markup changes;
they do not freeze an entire dynamic page or prove every animation/ancestor paint state.
Positional and tool-generated index selectors cannot automatically verify source repair.
Even a stable unique ID cannot independently prove semantic continuity across different
deployments. Implementation references are recorded assertions, and unknown source
revisions/deployment identifiers stay unknown. No external source repository was supplied.

Highest-impact external follow-up: supply the actual Scan 294/296 database/JSON/
HTML/PDF exports and scope/configuration; adjudicate a fixed benchmark without
changing labels to match the tool; verify target source/deployment independently
when a client actually implements proposed changes. No production accuracy rate
or external website repair is claimed by these engineering tests.

## Changed files and tested runbook

The exact modified/added file inventory is `completion-changed-files.json`, and the
tested implementation/config/test hashes are `completion-source.json`. Main changes
are mapped in the defect table. New modules provide advisory review, page execution,
capture accounting, implementation provenance, and their CLI integration. New
regression files cover detection retention, artifact integrity, target identity,
render classification, AI evidence, complete pipeline and advisory review. Added
evaluation runners cover archived/current detection, complete pipeline and local cache.

These commands were exercised from `G:\Larry\IAAP-audit`:

```powershell
uv pip install --python .venv/Scripts/python.exe -e '.[dev]'
.venv\Scripts\python.exe scripts/check_project.py
.venv\Scripts\python.exe -m compileall -q src scripts eval
uv pip check --python .venv/Scripts/python.exe
.venv\Scripts\python.exe scripts/check_wcag_anchors.py
git diff --check
```

The complete checker was run with `PYTEST_ADDOPTS` supplying verbose names,
durations, a dedicated JUnit path and a dedicated basetemp; the exact environment
and command are in `completion-validation-exit.json`. It runs Ruff and all tests.
Supplemental command outputs are in `completion-supplemental-validation.json`.

Controlled deterministic scan, HTML/JSON/PDF/CSV generation, and before/after runs:

```powershell
.venv\Scripts\python.exe eval/run_detection_benchmark.py --source-root output/master-detection-2026-11-12/baseline-source-tree/src --phase baseline --output output/master-detection-2026-11-12/benchmark-before-release
.venv\Scripts\python.exe eval/run_detection_benchmark.py --phase current --output output/master-detection-2026-11-12/benchmark-after-completion
.venv\Scripts\python.exe eval/run_pipeline_benchmark.py --source-root output/master-detection-2026-11-12/baseline-source-tree/src --phase baseline --output output/master-detection-2026-11-12/pipeline-before-release
.venv\Scripts\python.exe eval/run_pipeline_benchmark.py --phase current --output output/master-detection-2026-11-12/pipeline-after-completion
```

Each fixture refuses an existing destination. Choose a fresh output directory for
a new run; the paths above identify the retained tested runs. Loopback authorization
is confined to the test harness, without changes to production authorization policy.

Real targeted AI browser-to-report fixture and separate local cache smoke:

```powershell
.venv\Scripts\python.exe output/master-detection-2026-11-12/run_live_targeted_completion.py
.venv\Scripts\python.exe output/master-detection-2026-11-12/run_live_vision_completion.py
.venv\Scripts\python.exe eval/run_ollama_smoke.py --model qwen2.5:7b --output output/master-detection-2026-11-12/ollama-completion
```

The targeted fixture's output directory is explicit in its script and also refuses
overwrite. It tests one real semantic finding with a one-request budget; it does
not edit a client website. Run-specific issue/fix inventories are under `raw/logs/`.
The fixture model is an installed text model; visual routing uses an explicitly
configured image-capable model and does not download missing tags.

Actual comparison CLI commands:

```powershell
.venv\Scripts\a11y-audit.exe diff output/master-detection-2026-11-12/pipeline-before-release/report.json output/master-detection-2026-11-12/pipeline-after-completion/report.json --json
.venv\Scripts\a11y-audit.exe diff output/master-detection-2026-11-12/pipeline-after-completion/report.json output/master-detection-2026-11-12/pipeline-after-completion/report.json --json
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
