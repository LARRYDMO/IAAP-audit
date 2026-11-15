# Accuracy and reliability upgrade — 2026-11-11

## Assessment and scope

The original application contains 72 Python modules (32,330 source lines) and
67 test files. It uses Typer and a local UI, Playwright/axe plus custom checks,
SQLite findings/evidence, optional Ollama analysis, and a shared Jinja report
model exported as HTML/PDF/JSON. This architecture is retained.

The main defects were inferred repair states from previews, inconsistent name
computation, weak focus heuristics, rounded/assumed contrast, occurrence loss
when grouping, incomplete capture denominators, unchecked PDF redirects and
unbounded browser downloads, ambiguous crawl dispositions, and AI counters that
mixed cache reuse, failed preflights and actual requests. Review also found that
stale AI dismissal could override a later human confirmation, unreadable PDFs
could invent metadata failures, and report quality filtering could hide a
detected finding.

Baseline: **563 passed, 8 skipped, 0 failed in 432.03 seconds**. Product-source
Ruff was clean. Repository-wide Ruff found 110 errors in generated QA scripts
under `output/`; those failures are retained in the baseline log. Generated
output and runtime caches are now excluded from source lint; product and test
checks remain enabled. Baseline logs, XML, architecture inventory and the
read-only historical database inventory are in
`output/engineering-upgrade-2026-11-11/`.

## Implementation map

Paths below are relative to `src/a11y_audit/` unless otherwise stated.

| Area and files | Defect and resulting behavior |
| --- | --- |
| `decision/status.py`, `decision/lifecycle.py`, `db/models.py`, `db/repo.py`, `decision/verification.py` | Add canonical finding/remediation/verification states, validated transitions and append-only history. Additive migrations preserve legacy links; previews never prove source implementation. Retests require newer matching successful execution after explicit implementation. |
| `decision/manual_register.py`, `manual_cli.py`, `lifecycle_cli.py`, `cli.py` | Persist manual observations, evidence, assignment, remediation, verification and history. Explicit CLI workflows require fresh proof before FIXED or verified resolution. |
| `checks/accessible_name.py`, `checks/semantic.py`, `checks/extended.py` | Share contextual DOM names and Chromium accessibility-tree confirmation. Validate ID references and native controls; inspect interactive parents, visible-label limitations, SVG and multiple images. Keep icon names, generic labels, repeated names and missing names distinct. Descendant underline, typography and hover/focus cues inform link distinguishability. |
| `checks/keyboard.py` | Compare actual Tab transitions with pre-focus CSS and bounded masked screenshot pairs, including related nodes/pseudo-elements. Preserve reverse traversal, exact locations and bounds. Transparent paint is not a visible cue; ambiguous/clipped measurements require review. Include observable empty-frame focus and exclude disappearing previous-control indicators from screenshot comparisons. Only complete author overlay coverage supports 2.4.11; partial coverage remains informational. |
| `checks/contrast.py`, `remediation/colors.py`, `remediation/templates.py`, `remediation/suggest.py` | Use unrounded contrast thresholds; handle descendant direct text, ancestor opacity, disabled controls and unknown backgrounds conservatively. No invented background or outline color. Suggested colors target threshold plus configurable margin; unknown pixels require measurement. Both form-advice paths require visible labels; select replacements preserve original choices and behavior, and incomplete source remains manual guidance. |
| `coverage/matrix.py` | Separate capability, execution, outcome and manual need across 55 criteria. Require real passing evidence; parsing failures contribute neither invented PDF failures nor successful execution. Canonical human confirmation overrides stale AI hints. |
| `decision/occurrences.py`, `decision/fingerprint.py`, `decision/engine.py`, `checks/_common.py` | Retain exact locations, original details, source HTML, capture outcomes and all evidence. Group only compatible mechanisms and lifecycle states. Keep query-distinct page identity separate from redacted display URLs. Guarded current-scan consolidation preserves original snapshots/history and redirects old IDs. |
| `evidence/inventory.py`, `evidence/packet.py`, `evidence/capture.py` | Record six explicit capture outcomes and attempts with locations/reasons. Require a unique target and qualify bounds/obstruction before and after capture; unavailable context cannot drive AI. Packet names use the shared DOM/AX resolver. Contrast retains its actual text/background or link/surrounding-text basis; uncertain compositing yields no invented ratio. Captured pixels do not establish successful semantic evaluation. Cache identity includes purpose/context and exact pixels. |
| `crawler/safe_fetch.py`, `checks/pdf_checker.py`, `crawler/render_quality.py`, `evidence/image.py` | Bound streamed downloads by size/time, validate each redirect hop, reuse applicable browser cookies, preserve signed URLs only on the wire and separate download/parse/check stages. Cover legacy embedded-PDF probes and direct image fetches too; retain local image and screenshot fallbacks. Deduplicate documents by resource identity, retain all referrers, and distinguish documents from host references. |
| `crawler/discovery.py`, `crawler/ledger.py`, `crawler/finalize.py`, `scan.py` | Account for extracted URLs, scopes, depth/size/budget skips, redirects, duplicates and HTTP failures. Discovery loading never means completed checks. Final dispositions follow actual page execution; scan/export exceptions fail visibly. |
| `ai/ollama_client.py`, `ai/call_wrapper.py`, `ai/schemas.py`, `ai/triage.py`, `ai/decorative.py`, `scan.py` | Cache model availability checks; stop unavailable models, cap requests/time, serialize model residency and unload before switches. Expand evidence-grounded verdicts with legacy adapters. Preserve deterministic evidence when AI fails; count attempts, retries, failures, preflights, grouped reuse and cache hits separately. Recommendations share budgets and telemetry. |
| `report/builder.py`, `report/occurrences.py`, `report/privacy.py`, `report/issue_log.py`, `report/templates/report.html` | Share canonical states and evidence across outputs, preserve each grouped review failure, display URL/document/capture accounting and recorded cross-page reference scope, and print crop qualifications beside findings. Reproduction text uses recorded locations and measurements. Retain imperfect findings with a warning and redact nested credentials, input values and internal paths. Both CSV exports neutralize untrusted formula prefixes without mutating canonical values. Emit tagged PDF/outline with scripts and network disabled during export. Required secondary export failures propagate. |
| `url_utils.py` | Preserve safe `mailto:` and `tel:` destination identity in redacted markup, selectors and guidance while removing query/fragment details. Offline saved-snapshot previews verify targeting without changing source evidence. |
| `config.py`, `config/default.yaml`, `pyproject.toml`, `requirements.txt` | Add validated AI budgets/cold-start settings and contrast margin. Make the already-used pypdf package a runtime dependency in both installation manifests. Require Playwright 1.42+ for tagged PDF/outline options. |

Source was changed by domain in parallel after the clean functional baseline.
Lifecycle and evidence contracts were established first because report, grouping,
AI and document integration depend on them. Focused tests ran throughout, followed
by integration review and the complete project pipeline. No golden labels,
expected finding datasets or human-review declarations were changed.

## Lifecycle and manual workflows

Finding states: `OPEN`, `CONFIRMED`, `FALSE_POSITIVE`, `NEEDS_REVIEW`, `RESOLVED`.
Remediation: `NOT_STARTED`, `SUGGESTED`, `IN_PROGRESS`, `IMPLEMENTED`, `VERIFIED`.
Verification: `NOT_VERIFIED`, `PENDING`, `PASSED`, `FAILED`, `MANUAL_REVIEW_REQUIRED`.

```powershell
python -m a11y_audit finding-state show 12 --db data/a11y_audit.db --history
python -m a11y_audit finding-state update 12 --db data/a11y_audit.db --reason "Source change deployed" --remediation-status IMPLEMENTED --implementation-reference "change-123"
# Run a fresh scan, then supply its actual same-target/rule PASS check evidence:
python -m a11y_audit finding-state update 12 --db data/a11y_audit.db --reason "Fresh retest passed" --verification-status PASSED --verified-scan-id 6 --check-id 100
```

IDs above are examples, not a claim that these rows exist. `--check-id` can be
repeated; scan-level findings use `--scan-check-id`. A stale or unrelated scan,
missing PASS evidence, unresolved matching checks or unimplemented suggestion
cannot establish resolution. Consolidated old IDs identify their canonical ID
without silently changing another finding.

Manual statuses are `OPEN`, `IN_PROGRESS`, `FIXED`, `PARTIALLY_FIXED`, `NOT_FIXED`,
`NOT_VERIFIED`, `NOT_APPLICABLE`.

```powershell
python -m a11y_audit register create --db data/a11y_audit.db --scan-id 6 --description "Dialog reading order needs review" --url https://example.com/account --criterion 1.3.2 --severity HIGH --evidence "Observed order differs from visual sequence"
python -m a11y_audit register list --db data/a11y_audit.db --history
python -m a11y_audit register update MANUAL-ID --db data/a11y_audit.db --status FIXED --reason "Retested repaired dialog" --verification-evidence proof.json
```

`proof.json` is a list of objects containing a timezone-aware ISO `observed_at`
and a nonempty `description`, `reference` or `evidence`. Proof must be newer
than the observation's previous update and cannot be future dated. Automation
does not invent human observations or mark them FIXED without that evidence.

## Configuration and operation

Install using `pip install -e ".[dev]"`, then `playwright install chromium`.
Authorized domains remain in `config/authorized_domains.txt`. Standard unattended
scan commands and the local UI remain available. AI remains opt-in (`--ai`);
`--no-ai` keeps deterministic operation independent of Ollama.

New defaults in `config/default.yaml`:

```yaml
ollama_cold_start_timeout_seconds: 180
ai_model_preflight: true
ai_max_inference_calls: 250
ai_budget_seconds: 300
contrast_safety_margin: 0.5
```

Model names come from config. Check Ollama `/api/tags`; unavailable configured
models are reported rather than downloaded or silently substituted. The AI
budget covers recommendation calls too. Image context is part of cache identity;
identical images in different roles must not reuse a semantic judgment.
Missing confidence and certainty markers do not become invented probabilities.
The raw bounded model score is retained separately, and an unusable score cannot
authorize automatic dismissal. Model triage disposition is separate from source
repair; deterministic code and later human decisions do not inflate AI resolution.

Each scan writes `logs/scan_<id>/issues_and_fixes.json` and `.csv`. Reports have
matching HTML/JSON/Jira CSV plus an occurrence appendix and URL inventory.
Image capture records retain status, attempts, evidence location and failure
reason. PDF stage counts distinguish download failures from parsing failures.
The report's audit duration excludes its own export; `performance_profile.json`
records final total and export timings. A historical scan without the new
inventory is explicitly labelled as legacy accounting.
Stage timers are nested and can overlap; do not sum them as independent work.
`database_commit_seconds` measures timed commits rather than every database
query or write. AI stage wall time includes preparation and bookkeeping; the
provider-latency total includes only actual sent requests, excluding cache hits
and calls blocked before sending.
Use `inference_attempts` / `ai_requests_sent` for provider traffic. The legacy
JSON `calls` field retains its logical cache-miss meaning for compatibility.
The request deadline prevents further model calls; context preparation and
bookkeeping can make the measured AI stage longer than that deadline.

## Validation and comparison

The complete validation results and live artifacts are recorded in the separate
run evidence directory and the final validation entry in `ISSUE_FIX_LOG.md`.
Regression coverage includes naming/parent context, SVG/native controls,
descendant underlines, focus screenshot uncertainty and overlay boundaries,
contrast rounding/background uncertainty, state transitions, legacy migration,
manual proof, lossless occurrences, query-distinct page identity, image
denominators, secure PDF transport, crawler failures and AI failure budgets.

Scan #294's 10 URLs, 3m48s, 73 occurrences, 249 image items and 33/6/6/9/1
criterion distribution are **user-supplied reference values**. The local default
database contains scans 1–4, not #294; its exact URL list, configuration, evidence
and labels are unavailable. Therefore a new bounded Neo Group run can validate
operation but cannot prove identical scope, improved precision/recall or a speedup.

| Reference weakness | New verifiable contract |
| --- | --- |
| Name/image false positives | Browser/DOM evidence distinguishes parent names, decorative context and missing names; contextual ambiguity stays reviewable. |
| Focus failures | Actual transitions, related styles and sampled pixels support decisions; unmeasured states stay REVIEW. |
| Coverage totals | 55 criteria reconcile with execution/outcomes; a failed document parse cannot establish PASS or invented metadata FAIL. |
| Finding state ambiguity | Source implementation, suggestion, sandbox preview and fresh source verification are separate. |
| 249 image items vs 139 captured + 40 missing pixels | Every enumerated item has one of six statuses; totals reconcile. This does not retroactively repair #294's missing records. |
| Document and URL accounting | Download, parse and supported checks are independent; resource identity and measured host references remain distinct. |
| Runtime/AI disabled | Record actual request/cache/failure budgets and audit/export times. Different scopes or AI modes cannot support a paired speed claim. |

## Remaining limits and release assessment

Use for **internal testing and controlled pilot deployment with auditor review**.
The tests establish covered behavior, not field precision for all websites or a
complete accessibility audit.
No independently reviewed real-world label set was added or relabelled.

- DOM naming fallback approximates the accessible-name algorithm when browser AX
  is unavailable; shadow trees, cross-origin frames and complex dynamic widgets
  remain limited.
- Content equivalence, generic links in full task context, visible instructions,
  PDF reading order and assistive technology task completion require review.
- Provider prompt/output token totals are not persisted by the legacy AI
  adapter. Request, retry, cache and latency accounting is measured; token usage
  remains unavailable rather than estimated.
- Root grouping conservatively retains distinct criterion obligations. A single
  visible label can address both an accessible-name failure and a separate
  visible-instruction issue; root counts are not a count of unique source edits.
- Focus screenshots confirm at most three controls per page; remaining/ambiguous
  cues stay REVIEW. Closed menus/dialogs and arbitrary transactions are not
  activated. Keyboard traversal has an explicit bound.
- CSS backgrounds and unrendered images can be UNSUPPORTED/SKIPPED; missing pixels
  cannot support visual classification. Capture success is not semantic success.
- Image/gradient/translucent contrast requires pixel measurement; no safe color
  is fabricated. Focus appearance 2.4.13 is AAA and is not added as an A/AA failure.
- PDF structural flags and generated PDF tags do not establish PDF/UA or complete
  screen-reader usability. Inaccessible/encrypted/unreadable documents remain
  NOT_TESTED where inspection cannot complete.
- Report cards, table rows and code blocks can continue across page boundaries;
  page 6 begins with the preceding review row's confidence continuation. No
  content loss was observed, but this pagination remains a presentation limit.
- The cross-page NEEDS_REVIEW card retains the generic subheading "Shared Defect
  Across 10 Pages", which is stronger than its undecided state. Its review badge,
  description and comparison steps remain explicitly review-oriented; an auditor
  must assess the observation rather than infer a confirmed defect from that heading.
- Domain/DNS validation and per-hop bounded PDF/sitemap transport are enforced.
  The browser is not a network-isolated security sandbox against malicious DNS
  rebinding or every subresource/redirect behavior. Use authorized client sites;
  network isolation remains necessary for hostile-target operation.
- Input masking/export redaction reduces exposure but does not discover all
  personal information rendered elsewhere in screenshots.
- Raw evidence and SQLite files remain private local artifacts whose access
  permissions depend on the operator. Download bounds are not parser process or
  decompression-memory isolation. Do not expose the legacy live-page JavaScript
  fix-validation helper as an untrusted public API; production previews use
  isolated saved-page contexts. See the targeted
  [security review](../output/engineering-upgrade-2026-11-11/security-review.json);
  it is not a penetration test or dependency-vulnerability audit.
- Historical evidence missing exact page/document provenance stays explicitly
  unknown. New metrics are not reconstructed as if older scans had recorded them.
- Lossless repeated evidence can make JSON exports large; the first ten-page
  validation produced an 87.6 MB JSON file. This is a scalability limit, not an
  occurrence denominator that can be reduced by dropping evidence.
- Discovery follows rendered links and sitemaps within page/depth/time limits.
  It does not enforce robots.txt exclusions, exhaust infinite scrolling or
  pagination, or automate authenticated login flows. Use an explicitly supplied
  authorized scope for routes that discovery cannot reach.

Broader reviewed real-world accuracy, assistive technology testing, hostile-target
network isolation and document accessibility review remain necessary before
claiming unrestricted production readiness. No website source was supplied or
changed; this upgrade repairs the audit application.

## Primary references

- [WCAG 2.2 Recommendation](https://www.w3.org/TR/WCAG22/).
- [Accessible Name 1.1 Recommendation](https://www.w3.org/TR/accname-1.1/).
  [Accessible Name 1.2](https://www.w3.org/TR/accname-1.2/) was a Working Draft
  when checked; it is not represented as the normative Recommendation.
- W3C Understanding guidance for [contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html),
  [use of color](https://www.w3.org/WAI/WCAG22/Understanding/use-of-color.html),
  [focus visible](https://www.w3.org/WAI/WCAG22/Understanding/focus-visible.html)
  and [focus not obscured](https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html).
- [Playwright PDF API](https://playwright.dev/python/docs/api/class-page#page-pdf):
  `tagged` and `outline` require version 1.42 or later.

## Final release live validation and Scan #294 reference

The completed `live-neo-release` run inspected the ten URLs listed in its
[run manifest](../output/engineering-upgrade-2026-11-11/live-neo-release/run_manifest.json).
Its recorded 85 Python/HTML source files match the final validation pipeline,
including the mailto/tel identity, cross-page review scope/reproduction and
crop-disclosure corrections. The source snapshot was unchanged during the run.
It used an empty decision cache, an explicit local text-model override of
`qwen2.5:7b`, and vision-model override of `gemma4:e2b-it-qat`. The AI budget was
90 seconds with a maximum of 20 inference calls. The run completed with native
exit code zero in 705.67 seconds wrapper elapsed time. All 28 automated checks in
[live-artifact-qa.json](../output/engineering-upgrade-2026-11-11/live-artifact-qa.json)
passed in a separate 14.38-second artifact validation; this establishes the
checked accounting and evidence contracts, not independent accessibility accuracy.

| Metric | User-supplied Scan #294 reference | Completed release validation |
| --- | --- | --- |
| URL accounting | 10 discovered, 10 inspected | 47 URL-ledger entries: 10 INSPECTED and 37 SKIPPED, with reasons. The discovery denominators are not established as equivalent. |
| Duration | 3m48s; export boundary unavailable | 568.01s before report export; 700.04s final pipeline total, including 130.21s report generation. Wrapper elapsed time: 705.67s. |
| Root cause issues | 10 | 5 open root cause issues. |
| Finding occurrences | 73 | 16 retained occurrences. |
| Grouped review tasks | 18 | 19 review tasks; these remain separate from the five open findings. |
| Tracked criteria | 55 | 55: 54 executed and one not executed. |
| PASS / FAIL / REVIEW / N/A / NOT_TESTED | 33 / 6 / 6 / 9 / 1 | 32 / 4 / 9 / 9 / 1; total 55. |
| Observed keyboard targets | 421 unique elements reported | 421 distinct observed page/frame/document/path targets from actual keyboard focus traces. |
| Confirmed focus-indicator failures | 12 | Zero confirmed occurrences. Screenshot pairs are limited to three controls per page; uncertain unsampled appearances remain REVIEW. This is not proof that all focus failures were repaired. |
| Enumerated image items | 249 | 168. The historical DOM/state inventory is unavailable, so this is not a paired image-coverage comparison. |
| Image capture accounting | 139 captured plus 40 without pixels; 70 items unexplained | 88 CAPTURED + 2 FAILED + 66 NOT_APPLICABLE + 5 SKIPPED + 0 TIMEOUT + 7 UNSUPPORTED = 168. |
| Document accessibility | Four previously inaccessible PDFs remain unverified in the supplied context | No PDF documents discovered in this bounded scope; download, parse and document-check counts are all zero. This does not validate the four historical documents. |
| AI | Disabled | 119 logical lookups; four Gemma vision provider requests, three schema-valid responses, one timeout, and 116 blocked outcomes without a provider request. Cache hits: zero. These counters have different denominators. |
| AI disposition and source repair | No AI accuracy baseline | One escalated triage disposition; zero confirmed/false-positive dispositions, two displayed suggestions and zero source repairs. All five findings remain NOT_VERIFIED. |

The exact #294 URL list, configuration, evidence and reviewed labels are absent.
Matching the number of inspected URLs does not establish identical scope or page
states. Fewer findings or confirmed focus failures therefore cannot establish a
lower false-positive rate, better recall or repaired website source. Shared-name,
parent-context, contrast and selector regressions demonstrate their covered
behaviors; field precision, recall and accessible-name accuracy remain
**not measured**. The generated report has 31 PDF pages, language `en`, two
outline entries, a structure tree and text on each page. The manual-review
section begins on page 3, findings on page 6, and the coverage/document sections
on page 27; these checks do not establish PDF/UA conformance. Its JSON export
is 131,645,811 bytes, a material storage and export cost of retaining repeated
evidence.

All four sent requests in this run used `gemma4:e2b-it-qat`; the configured
`qwen2.5:7b` text requests were budget-blocked. A model name in configured or
blocked-call metadata does not establish that inference occurred. The separate
earlier [Ollama smoke](../output/engineering-upgrade-2026-11-11/ollama-smoke.json)
recorded successful real Qwen text and Gemma vision transport/schema responses
on synthetic inputs; it is not a field-accuracy benchmark. Review covered the
31-page contact sheet and selected full-resolution pages. The
[independent report review](../output/engineering-upgrade-2026-11-11/live-neo-release/qa/independent-final-report-review.json)
inspected pages 3, 5, 6, 8, 9, 10, 27 and 31 at full resolution and passed five
saved-artifact checks. No blocking layout defect was observed on those pages;
the continuation-page and generic review-heading limitations above remain.

The earlier `live-neo-verified` run and its
[pre-presentation QA snapshot](../output/engineering-upgrade-2026-11-11/prepresentation-live-artifact-qa.json)
remain preserved as superseded evidence. Those observations came from an
earlier source snapshot; the release measurements above come from a fresh scan.

## Release execution profile

The authoritative final totals are in
[performance_profile.json](../output/engineering-upgrade-2026-11-11/live-neo-release/performance_profile.json).
The live run shared the laptop with the full pytest workload.
These are observed diagnostic timings, not a benchmark or a speed comparison
with #294 or another live run. Stages overlap: screenshot and commit measurements
are included within broader work, and recommendation work can overlap AI
accounting. The following rows must not be summed into a new total.

| Measurement | Seconds |
| --- | ---: |
| Crawl | 104.26 |
| Audit browser initialization | 0.54 |
| Page navigation | 61.72 |
| Axe checks | 20.82 |
| Custom heuristics | 212.30 |
| Evidence capture | 22.95 |
| Screenshot operations | 15.45 |
| AI stage wall time | 112.80 |
| Summed sent-request model latency | 79.787 |
| Recommendation stage | 10.73 |
| Database commits only | 11.71 |
| Report HTML / PDF / JSON | 58.27 / 9.15 / 46.31 |
| Complete report generation | 130.21 |
| Audit before report export | 568.01 |
| Final pipeline total | 700.04 |
| Native-process wrapper elapsed | 705.67 |

Database commit time does not measure every SQL query or persistence operation.
The three successful model responses and one failed attempt are distinct from
116 blocked outcomes: reporting 117 AI error outcomes does not mean 117 failed
HTTP requests. No inference speedup or classification-accuracy improvement is
inferred from this run.

## Final automated validation results

The completed
[JUnit reconciliation](../output/engineering-upgrade-2026-11-11/validation-results.json)
matches actual test execution to the explicit browser inventory; no candidate
is counted as executed merely because it was collected. Both the deterministic
and ten-page release manifests match the final pipeline's 85-file Python/HTML
snapshot. The pipeline source guard confirms no changes during validation.

| Validation | Original baseline | Completed release |
| --- | ---: | ---: |
| Total pytest cases | 571 | 885 |
| Passed | 563 | 877 |
| Failed / errors | 0 / 0 | 0 / 0 |
| Skipped | 8 | 8 |
| Pytest elapsed seconds | 432.03 | 838.12 |
| Additional cases, net | — | 314 |
| New exact test keys, including four semantic renames | — | 318 |
| Conservative real-Chromium integration subset | Not classified separately | 207 candidates: 205 executed and passed, two skipped |
| New browser regression cases | — | 134 executed and passed, none skipped |

The four renamed tests cover context-sensitive cache identity, prompt-version
isolation and two corrected missing-confidence contracts. The 318 new exact
keys therefore do not mean 318 entirely new regressions. Browser counts exclude
mock transports, local image/color helpers, SQLite-only services and Jinja
string rendering; they are a conservative subset of integration coverage.
No browser inventory keys were missing from final JUnit.

All eight skips retain their assertions and require unavailable optional inputs:

| Missing optional input | Skipped cases |
| --- | ---: |
| Historical scans 7, 53 and 278 | 3 |
| Saved Scan 84 HTML for two browser checks | 2 |
| Neo Group human reference register | 2 |
| A legacy test's requested fresh-scan PDF fixture | 1 |

The last skip does not mean the release PDF was absent: the newly generated
release PDFs were checked independently. Failed and superseded intermediate
runs remain in the evidence directory and are not counted as final passes.
The final project pipeline, WCAG anchor check, dependency check, compilation
check and patch-whitespace check all exited zero; the main pipeline took
839.80 seconds including lint and pytest. The larger suite and concurrent live
workload prevent interpreting its elapsed time as a before/after speed measure.
These tests establish covered contracts, not reviewed field precision or recall.

## Deterministic operation and historical-data proof

A one-page, AI-disabled run of the frozen release source is preserved under
[`release-deterministic`](../output/engineering-upgrade-2026-11-11/release-deterministic/run_manifest.json).
It includes the opaque-link identity and report scope/crop-disclosure corrections.
The recorded snapshot covers Python source and report HTML templates and was
unchanged during the run. It completed with native exit code zero,
73.73 seconds wrapper elapsed time and 72.52 seconds final scan-profile time.
All seven recorded checks passed:
completed status, one inspected page, criterion accounting, image accounting,
zero persisted AI runs, required exports present, and an unchanged recorded
source snapshot. HTML, PDF, JSON, Jira CSV and performance-profile files were
generated. Its criterion outcomes were 31 PASS, 2 FAIL, 7 REVIEW, 5 N/A and
10 NOT_TESTED, totaling 55; its 15 image items were nine CAPTURED and six N/A.
This demonstrates no-AI operation on that page, not performance equivalence
with a ten-page scan.

A separate read-only
[artifact validation](../output/engineering-upgrade-2026-11-11/deterministic-artifact-qa.json)
completed with exit code zero in 4.41 seconds. All six checks passed: text on
each of the 17 PDF pages, a PDF structure tree, reconciled criterion totals,
zero inference attempts, zero sent requests in the profile, and no implemented
or verified source-repair claims. Text and tags do not establish PDF/UA or a
complete accessibility audit.

The earlier pre-presentation
[`final-source-deterministic`](../output/engineering-upgrade-2026-11-11/final-source-deterministic/run_manifest.json)
run remains preserved with its measured 76.36 seconds wrapper and 74.84 seconds
profile. It is prior-snapshot evidence and does not establish that the later
corrections were included.

The default database was inspected using SQLite URI `mode=ro` and
`query_only`, without initialization, migration or writes. The updated
[historical validation](../output/engineering-upgrade-2026-11-11/historical_validation.json)
confirms scans 1–4 remain present and the latest default-database scan is still
4. Scans 2–4 exactly match the original baseline's ID, creation time, status and
runtime. All four scans' metadata and child-record counts also match the prior
read-only validation: each retains one page, scans 1–3 retain four scan checks
each, and scan 4 retains zero. The original baseline has no row-content hashes,
so full historical row or byte equality remains NOT_TESTED. No #294 record
exists in this local default database. The final read-only recheck followed both
the completed release live run and all successful final validation-wrapper checks;
the previous validation snapshots remain preserved in the artifact.
