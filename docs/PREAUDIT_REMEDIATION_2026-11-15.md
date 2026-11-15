# Pre-audit remediation - 2026-11-15

This investigation implements `PREAUDIT_TOOL_CHANGES.md`. Its acceptance cases are
engineering-authored regressions, not independently adjudicated production ground
truth. The earlier 966-pass delivery is historical evidence for a different source
snapshot; current validation receipts are under `output/preaudit-2026-11-15/`.

## Baseline and reproduced defects

The starting revision was `c0a1f55` (`Post Accuracy Fix, 2nd Agent`). Before edits,
274 tracked source/configuration/test/document files were copied and hashed in
`baseline-source/` and `baseline-source.json`. Existing deletions under historical
test outputs were left untouched. Historical database and evaluation-label hashes
were recorded; those files are outside this implementation's write targets.

The initial transport/execution reproductions failed all eight assertions:
execution summaries could count failed HTTP/page states as full coverage,
persistent shells lacked explicit readiness accounting, biography
templates depended on URL slugs, missing skeletons disappeared from sampling,
grievance content did not match its journey, and content hygiene missed the tested
dummy/XSS/metadata URLs. Independent media/form reproductions demonstrated that
an unrelated Pause button could hide an autoplay failure, nine h1 elements passed,
required selects had no 3.3.1 execution, missing form names used the wrong rule,
and an extra email in main generated a false Consistent Help review. Visual
regressions separately reproduced wrong-background, hidden-target, unsafe-selector
and blank-crop behavior. Original reproduction logs remain available.

## Acceptance register

The final check receipts and remaining external blockers are recorded below. A PASS here describes the supported automated behavior,
not exhaustive evaluation of the success criterion.

| ID | Acceptance state | Implemented behavior / evidence boundary |
| --- | --- | --- |
| C01 | PASS (supported contract) | Final HTTP status, redirect chain, rendered body/main lengths and readiness; FAILED/PARTIAL accounting; failed pages contribute no PASS results; primary-navigation failure is a SITE_DEFECT warning, outside WCAG counts. |
| C02 | PASS (supported contract) | Effective solid/image/gradient/unknown backgrounds, actual sampled pixel range, obstruction guards, same-target axe precedence; uncertain visual measurements cannot generate numeric CSS repairs. |
| C03 | PASS (supported contract) | Shared visual visibility predicate, hidden targets excluded; one contrast calculation for claim and recheck, with strict consistency guards. |
| C04 | FIXTURES PASS; LIVE BLOCKED | Explicit document host policy, exact failure URL/reason, per-hop safety, streamed browser-context retry, viewer classification and actual parsing/check stages. Live published documents currently return HTTP 404; see live acceptance below. |
| C05 | PASS (supported contract) | One media inventory feeds 1.2.1-1.2.5, 1.4.2 and 2.2.2; autoplay/loop and local controls checked; unknown audio remains unknown rather than being inferred from muted. |
| C06 | PASS (supported contract) | Live measured unique source selectors, conservative CSS eligibility and removal of injected attributes from displayed observed/suggested markup. Unmeasured legacy snippets get source guidance rather than a fabricated unique selector. |
| R01 | PASS (supported contract) | One full card per root cause, with journey references and tags. |
| R02 | PASS (supported contract) | Final rubric function drives priority, severity, rationale and summary counts. |
| R03 | PASS (supported contract) | Explicit stable root-cause and separate occurrence IDs; evidence stays attached to its occurrence. |
| R04 | PASS (supported contract) | Merged occurrence URLs drive scope counts and the navigation reproduction URL. Selector-as-navigation prose becomes same-observation page navigation plus measured target inspection or evidence guidance. Reference URLs in instructions remain intact. |
| R05 | PASS (supported contract) | Innermost independent text targets avoid parent/child visual duplicates without erasing separate observations. |
| R06 | PASS (supported contract) | Same-target compatible fixes merge presentation cards while preserving source rules, SCs, evidence and lifecycle states. |
| R07 | PASS (supported contract) | Shared outcome precedence, pages checked versus flagged, accurate review labels and register reconciliation; failed pages excluded. |
| R08 | PASS (supported contract) | Canonical report metrics and arithmetic/one-card integrity assertions for exports. Screenshots and image-pixel inventories have separate denominators. |
| R09 | PASS (supported contract) | Presentation lint, bounded numeric formatting, explicit source guidance and reduced repeated preview disclaimers. Legitimate code literals remain evidence. |
| R10 | PASS (supported contract) | Baseline register status is separate from automated retest observations; same-page/SC reconciliation never invents a retest. |
| R11 | PASS (supported contract) | Content/document/mail signals and their matching reasons persist, including template-skipped pages; incomplete page/document coverage is a coverage gap. |
| R12 | PASS (supported contract) | Review queue groups by SC and rule, with maximum risk and page/occurrence breakdown. |
| H01 | PASS (supported contract) | Repeated help components compared for presence/order; extra main-content email is not a repeated-help defect. |
| H02 | PASS (supported contract) | Heading, noninteractive ARIA, likely-list, duplicate link-purpose, widget relationship and carousel checks. |
| H03 | PASS (supported contract) | Offline isolated form validation, blocked submissions/navigation/network, explicit native-bubble review and observed error relationships. |
| H04 | PASS (supported contract) | Separate missing-name, instructions and multiple-label rules restricted to form/ARIA controls. |
| H05 | PASS (supported contract) | Per-occurrence model verdicts and group distributions/sample sizes; one sample's rationale is not copied to siblings. |
| H06 | PASS (supported contract) | Scroll/hover retry and explicitly labelled ancestor context for small/empty interactive crops; exact-target identity remains guarded. |
| H07 | PASS (supported contract) | Tag/class structural simhash and landmark-order clustering, representative sampling, actual observed/sampled counts and retained skipped-page scope signals. |
| H08 | PASS (supported contract) | Tool-side content hygiene warnings and SUSPECTED_TEST_CONTENT flags; findings retained by default, optional count view excludes flagged items. |
| H09 | PASS (supported contract) | Forms, native inputs, ARIA/custom controls and open shadow roots inventoried separately, including distinct shadow-root accessible names. |
| S01 | PASS (supported contract) | In-scope/appendix totals and actual journey page denominators. |
| S02 | PASS (supported contract) | Actionable open failures/review tasks and failed/partial pages lead the executive metrics. |
| S03 | PASS (supported contract) | Per-page state, axe/heuristic/review and journey summary. |
| S04 | PASS (supported contract) | Critical-flow factors derive from actual HIGH/CRITICAL journey matches. |
| A01 | PASS (supported contract) | Semantic cache identity retains actual context/model/prompt/rules/pixels while excluding transient scan/index/path metadata. |
| A02 | PASS (supported contract) | Per-rule AI opt-in, elapsed-time fraction budget, absolute cap and explicit blocked-reason accounting; absent pixels do not become model verdicts. |
| A03 | PASS (supported contract) | Advisory, fix suggestion and false-positive triage counts have distinct definitions. |
| A04 | PASS (supported contract) | Actual model/preflight/budget errors remain explicit per occurrence/finding. |
| W01 | PASS (supported contract) | Automated pre-audit disclaimer distinguishes WCAG conformance from IAAP professional qualifications. |
| W02 | PASS (supported contract) | Audit outcomes normalize to PASS, FAIL, NEEDS_REVIEW, NOT_APPLICABLE and NOT_TESTED. Lifecycle OPEN and execution FAILED remain separate dimensions. |
| W03 | PASS (supported contract) | Consistent screen_reader, low_vision, motor, cognitive, deaf_hoh and vestibular audience taxonomy. |
| W04 | PASS (supported contract) | One legal boundary paragraph and concise preview-only disclosure. |

### Verification map

These regression modules run through the project's existing lint/pytest checker.
The final collection and executed-case identity receipts establish that the grouped
run includes the complete suite without omitted or duplicated tests.

| Acceptance IDs | Primary regression evidence |
| --- | --- |
| C01, R11, H07, H08 | `tests/test_preaudit_transport_execution.py`; scope/journey, CLI and resume regressions |
| C02, C03, C06, R05, H06 | `tests/test_preaudit_visual_correctness.py`; contextual contrast, target selectors, image identity and capture integrity regressions |
| C04 | `tests/test_preaudit_documents.py`; controlled retrieval/parsing checks; separate live Neo document results |
| C05, H01-H04, H09 | `tests/test_preaudit_media_forms.py`; shared media inventory, isolated form validation and shadow-root control tests |
| R01-R04, R06-R12, H05, S01-S04, W01-W04 | `tests/test_preaudit_reporting_integrity.py`; report invariants, rubric, occurrence, coverage, privacy and export regressions |
| A01-A04, H05 | `tests/test_preaudit_ai.py`; AI runtime/cache/evidence regressions; separate real Ollama checks |
| Controlled fixture outputs | `tests/test_preaudit_fixture_contract.py` compares actual checks with `fixtures/expected_findings.json` and verifies fixture hashes |

The A01 regression creates two persisted scan records containing twenty distinct
evidence contexts. The second scan gets 20/20 cache hits through a controlled
provider, even with its inference budget exhausted. The real Ollama smoke test
separately proves one provider request followed by one persistent-cache hit. These
are transport/cache contracts, not twenty real-model website audits or accuracy rates.

Two legacy fixture severity expectations have an explicit test-only migration:
the noncritical carousel button changes HIGH to MEDIUM, and the noncritical
contrast case changes MEDIUM to LOW. Historical JSON remains intact. Detection
rule, criterion and outcome comparisons remain exact, as do all other severities.
The fake-AI evaluation now selects synthetic replies from unique stable evidence
instead of transient finding IDs, with its original verdict labels and agreement
threshold unchanged.

## Data and execution contracts

Page execution now records `http_status`, `redirect_chain`, `body_length`,
`main_text_length`, `page_state`, `state_reason`, initial title/main length and
whether the settled shell changed. `body_length` is rendered text characters;
the controlled HTTP error fixture separately uses an exactly 33-byte response.
The configurable `minimum_rendered_text_characters` defaults to 200. A legitimately
short page therefore remains PARTIAL until its bounded automated coverage is
interpreted; the tool must not call it a complete site evaluation.

Known failed HTTP targets discovered before page sampling get their own page
execution records. They are not silently dropped, audited for accessibility or
included in PASS denominators. A SITE_DEFECT is a tool warning, not a fabricated
success criterion.

Document download, parsing and supported accessibility checks are separate stages.
`allowed_document_hosts` accepts exact names and explicit `*.` subdomain patterns.
The seed's authorized www/apex variants are allowed, but every redirect hop still
passes address safety. Unknown intermediate hosts, private/loopback/link-local
addresses and metadata targets do not become trusted merely because a later host
would be allowed. Browser retry streams with byte/time caps and refuses opaque
redirects instead of following them without validation. DNS validation and the
subsequent connection remain separate; this is not a hostile-target network sandbox.

Visual fix generation requires actual same-target visibility and measured unique
selectors. Numeric contrast fixes additionally require SOLID background and nine
clear hit-test points. Image/gradient/translucent/obstructed cases remain review
items. Custom contextual contrast adds NEEDS_REVIEW observations; actual same-target
axe verdicts remain authoritative. The solid-background FAIL fixture runs actual
axe, rather than asking the custom rule to declare a failure. Pixel ranges use an
approximate glyph mask from one rendered frame and
cannot establish a WCAG verdict for moving/complex imagery. Browser previews
never establish source implementation or resolution.

Contrast-measurement screenshots now enter the same capture ledger under the
distinct `contrast_measurement` purpose, including inline PNG bytes/hashes and
truthful failed attempts. They do not disappear from screenshot totals or become
content-image inventory records. Same-target axe matching resolves all candidate
and axe selectors in one strict DOM identity batch; the fifty-target diagnostic
fell from 1,276 browser evaluations to two while retaining the same verdicts.
This is an instrumented regression, not a general website performance estimate.

The final live visual review also reproduced an existing inline-link false positive:
the original Neo email link was underlined by its `<u>` ancestor, while the detector
inspected only the link and descendants. Effective link-only ancestor underlines
now count as non-color distinction. Shared paragraph/inline prose, transparent or
zero-thickness decorations and atomic layout boundaries remain negative controls;
partial descendant cues remain NEEDS_REVIEW. The exact original source sentence
and original pre-preview screenshot are retained in
`ancestor-underline-readonly-proof/`; all 62 focused regressions passed.

Structural clustering uses a 64-bit simhash with at most nine differing bits
(at least 85.9% similarity) and equal landmark order. Missing/failed structural
observations stay separate. Cluster membership does not claim that unsampled
pages received their own automated pipeline. Discovery retains bounded main
content signals for their journey membership and document inspection still runs
for template-skipped pages.

The regression oracle `fixtures/expected_findings.json` freezes selected rule-family
outcomes and fixture hashes. Pytest, and therefore `scripts/check_project.py`,
compares production check outputs to that oracle. Existing independent evaluation
files were not rewritten to match this implementation.

## Live document acceptance

On 2026-11-15, `https://www.neo.group/nwp_regulatory_notice` linked to:

- `https://neowealthpartners.com/Investor_Charter.pdf`
- `https://neowealthpartners.com/Investor_Complaints_Reports.pdf`
- `https://neowealthpartners.com/Escalation_Matrix.pdf`
- `https://neowealthpartners.com/Investment_Advisor_Disclaimer.pdf`

All four direct requests returned HTTP 404. Browser-context retries also failed.
The initial transport receipt is `output/preaudit-2026-11-15/live-documents/results.json`;
the final integrated scan receipt is
`output/preaudit-2026-11-15/live-neo-final-delivery/results.json`.
This establishes the current external blocker; it does not establish what the
host returned during Scan #297. At least one successful live download is therefore
BLOCKED by the published targets, while controlled same-host/CDN retrieval,
browser-cookie-context retry and tag/language/bookmark checks pass. No replacement
URL was invented and no remote website was modified.

Use `config/neo_preaudit.yaml` for this site's explicit document-host permissions.
It configures the locally installed Qwen text and Gemma vision tags, with AI still
disabled unless requested. No models were downloaded or substituted silently.

## Final validation

Final acceptance: **1116 passed, 8 skipped, zero failures/errors**, across **1124 collected/executed tests**.
All four invocations of `scripts/check_project.py` passed Ruff and pytest.
The shared-resource group ran alone, followed by three disjoint parallel module
groups with independent test artifacts, pytest caches, Ruff caches and JUnit files.
`validation-8-collection.json` proves exact complete-suite membership; the final
receipt compares every executed JUnit case identity with its collected identity.
There are no missing, extra or duplicated cases and no changed tested files.

The exact reproducible invocation was:

```powershell
.venv\Scripts\python.exe output/preaudit-2026-11-15/run_sharded_validation_final.py validation-8
```

The receipt records each checker command, its explicit module selection through
`PYTEST_ADDOPTS`, exit code, timestamps, duration, and source/runner hashes.
The frozen manifest contains 302 source/configuration/test/fixture
and evaluation files. Engine fingerprint:
`e2515058cef63d5be4494ecf55e26d1e6ca3bbca815f19499e79139ebc4f1086`.

| Gate | Result / receipt |
| --- | --- |
| Complete local checker | **1116 passed, 8 skipped, zero failures/errors**; `validation-8-exit.json` and four shard logs/JUnit files |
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
| `tests.test_journey_scope.test_arvesta_scan_acceptance` | Scan 278 not found in data/a11y_audit.db |
| `tests.test_pdf_shrink.test_scan_53_pdf_has_fewer_than_150_pages` | Scan 53 not found in data/a11y_audit.db |
| `tests.test_remediation_acceptance.test_regression_scan7_canonical_metrics_and_report_reconciliation` | Optional historical Scan #7 is absent from data/a11y_audit.db |
| `tests.test_reference_audit.test_load_reference_audit_neo_group` | Optional Neo Group reference register is unavailable: no matching data/reference_audit_*.json artifact |
| `tests.test_reference_audit.test_reference_audit_rendered_in_html` | Optional Neo Group reference register is unavailable: no matching data/reference_audit_*.json artifact |
| `tests.test_rule_remediation_templates.test_playwright_validation_of_the_six_scan84_fixes` | Scan 84 HTML page not found |
| `tests.test_universal_quality_gate.test_generated_pdf_report_contains_zero_placeholders` | Fresh scan PDF report not generated yet |
| `tests.test_element_rubric_and_unique_selectors.test_unique_selector_generation_resolves_to_exactly_one_element` | Scan 84 HTML page not found |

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

## Limits

The supplied Scan #297 review is the historical defect description, not paired
ground truth. Full historical scan evidence and independently adjudicated expected
website outcomes are needed to calculate production precision, recall or false
positive/negative rates. Controlled tests prove the stated implementation behavior
and cannot supply those missing accuracy rates. Remote CI and hosted-model
providers are separate from the local checker and local Ollama validation.
