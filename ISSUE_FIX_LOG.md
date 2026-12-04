# Audit tool issue and fix log

## Pre-audit remediation - 2026-11-15

The active request is `PREAUDIT_TOOL_CHANGES.md`. The complete per-ID register for
C01-C06, R01-R12, H01-H09, S01-S04, A01-A04 and W01-W04 is maintained in
[`docs/PREAUDIT_REMEDIATION_2026-11-15.md`](docs/PREAUDIT_REMEDIATION_2026-11-15.md).
Reproductions and validation receipts are under `output/preaudit-2026-11-15/`.

Additional defects found during implementation/review:

| Issue | Correction | Evidence |
| --- | --- | --- |
| Redirect transport failure lost the actual failed hop | Preserve failed URL through retry and show requested/resolved/failure URLs separately | `document-review-reproduction.log`, document regression suite |
| Default hygiene exclusion could discard audit findings | Retain suspect pages/findings by default; tag and offer a count view | CLI profile and content hygiene regressions |
| Different measured contrast pairs shared a CSS-ID fix group | Include measured color pair, background kind, threshold and state in the root key | `contrast-group-reproduction.log` -> `contrast-group-fixed.log` |
| Duplicate image IDs returned the first image's pixels for another source | Require unique unchanged original DOM identity before associating pixels | `image-identity-reproduction.log` -> `visual-freeze.log` |
| Same-target contrast qualification rescanned every text target per finding | One exact-target browser evaluation per qualification | 200-target instrumentation regression |
| Failed HTTP-200 render could invent an HTTP-200 navigation defect | SITE_DEFECT HTTP warning requires actual status >=400 | transport/execution regression suite |
| Preliminary scope extraction duplicated completed page-shape records | Persist only the completed comparison record | resume integration regressions |
| Template-skipped pages lost content journey signals | Retain discovery signals, prefer journey representatives, inspect skipped pages for documents | scope/execution regressions |
| HTTP-200 HTML/cookie challenges bypassed document browser retry | Validate transport content inside the retry boundary, revalidate browser bytes, and share one total deadline | `document-http200-reproduction.log` -> `document-http200-validation.log` |
| AI-disabled PDF reports ended with an empty AI appendix | Render the appendix only for recorded AI activity, advisory records or explicit block reasons | `appendix-focused.log` and final PDF visual review |
| Legacy fake-AI responses depended on transient finding IDs | Match synthetic responses by unique stable evidence and explicitly opt fixture rules into AI | `golden-ai-diagnostic.log` -> `golden-ai-fixture-validation.log`; evaluation labels unchanged |
| Persistence grouping lost secondary criteria in report cards | Union explicitly retained criterion metadata from source checks and occurrences | `report-multisc-reproduction.log` and `report-final-corrections-exact.log` |
| Embedded PDF urgency policy hid its real critical journey factor | Preserve the observed journey factor; express the secondary-document urgency cap separately in the shared rubric and narrative | `report-critical-pdf-reproduction.log` -> `report-final-corrections-exact.log` |
| Same-target axe precedence used quadratic browser round trips | Resolve unique source/axe selectors in one identity batch | `visual-readonly-review/axe-precedence-round-trips.json`, visual strict policy suite |
| Custom contrast could declare a separate FAIL without an axe verdict | Keep custom measurements as NEEDS_REVIEW with no numeric fix; prove solid-background FAIL through actual axe | `visual-strict-policy.log`, frozen fixture contract |
| Optional historical tests could migrate or scope the original database | Read-only SQLite backup into each test's temporary database before migration/report work | `historical-isolation-validation.log`; original assertions retained |
| Contrast pixel sampling was absent from screenshot attempt totals | Record measurement attempts, inline PNG hashes and document association using a distinct capture purpose | final visual/capture regression suite and final capture accounting |
| Signed URL dictionary keys leaked credentials and erased numeric page counts | Recursively redact mapping keys, retain canonical private URL identity as a digest, preserve numeric counts and safely aggregate same-page fragment variants | `privacy-mapping-reproduction.log` -> `privacy-focused.log`; unchanged artifact secret scanner in `privacy-secret-fixed.log` |
| Reproduction steps exposed transient tool selectors and email heuristics invented footer context | Use only a measured unique source selector from the same observation; otherwise reference recorded evidence. Honor recorded landmark ancestry in the defect narrative | `report-source-target-focused.log`, `report-source-target-context.log`, `neo-source-target-preview/` and final refreshed PDF review |
| Link-color detector missed a visible underline from a link-only ancestor wrapper | Include effective ancestor decoration that distinguishes the link, while retaining the shared-paragraph negative control | `ancestor-underline-readonly-proof/`, focused browser regressions and final live Neo report |
| AI-assisted report mislabelled a selector as a navigation URL and showed injected attributes in suggested HTML | Derive page navigation from the same occurrence and keep tool attributes out of displayed implementation markup | final C06/R04 presentation regressions and rendered real Ollama report |

The live document acceptance check reached all four published Neo regulatory PDF
URLs on the separate configured host. Each returned HTTP 404. This external
blocker is retained explicitly; successful controlled downloads/parsing do not
turn those unavailable live documents into an audited PASS.

Current remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

This log records defects found while making the audit tool reliable and
unattended. It describes changes to the tool, not repairs to client websites.
Run-specific finding inventories are exported separately under
`<output-dir>/logs/scan_<id>/`.

## Detection reliability investigation — 2026-11-12

The updated master engineering instructions, baseline, architecture, DET-01 through
DET-31 defect register, changed module/test map and acceptance evidence are in
[`docs/DETECTION_ENGINEERING_2026-11-12.md`](docs/DETECTION_ENGINEERING_2026-11-12.md).
Reproductions, isolated test artifacts, source archives and measured benchmarks are
preserved under `output/master-detection-2026-11-12/`.

Confirmed defects included truncated axe failures, decorative heuristics suppressing
real text contrast findings, incomplete keyboard traversal reported as PASS, invalid
source verification, grouped occurrences omitted during rechecks, AI advice changing
canonical states, stale/incomplete cache keys, overwritten/unverified screenshots,
failed inspections becoming PASS, and invented coverage/contrast evidence.

Repairs preserve deterministic observations, require positive unique target proof
for every occurrence, separate advisory reviews from repairs, bind resume/cache
identity to the actual implementation and evidence, and report page/document/capture
execution separately. Report JSON is schema 3; comparison JSON is schema 2.

Final integration and visual review additionally found and reproduced text triage
attaching pixels to a text-only Ollama model (HTTP 400), delayed disclosure POSTs
escaping the discovery guard, and PDF report flags becoming truthy strings.
Routing is now explicit, the request guard survives delayed callbacks, numeric
PDF flags retain their types, and unparsed content remains unknown. The dossier
records failed attempts separately from corrected validation results.

The original 294/296 exports and independently adjudicated production ground truth
are absent. Their counts and production accuracy claims remain unverified. No
website source or deployment is repaired by this audit-tool work.

Delivery validation: **966 passed, 8 optional-artifact skips, zero failures**. Controlled fixtures retain 27/27 unnamed-button targets and both contrast targets; 9/9 detection and 11/11 pipeline checks pass. Live local Qwen and persistent cache checks pass. See the dossier for blocked production accuracy/historical comparisons and remaining limits.

Final exact commands, test counts, source receipts, benchmark limitations and all
acceptance states are in the detection dossier. No historical DB or golden dataset
was changed; final hashes match their recorded validation references.

## Accuracy upgrade — 2026-11-11 to 2026-11-12

Implementation details and file paths are recorded in
[`docs/ACCURACY_UPGRADE_2026-11-11.md`](docs/ACCURACY_UPGRADE_2026-11-11.md).
Validation artifacts are in `output/engineering-upgrade-2026-11-11/`.

| ID | Identified issue | Repair |
| --- | --- | --- |
| ACC-01 | Preview metadata could appear as verified source repair. | Canonical independent states, explicit implementation references, fresh retest guards and append-only transitions shared by reports/logs. |
| ACC-02 | Accessible-name rules disagreed about labels, ID references, SVG and native controls. | Shared DOM/Chromium AX name computation and precise diagnostics. |
| ACC-03 | Child images were judged without a named interactive parent. | Parent-context classification and common missing-control-name root cause. |
| ACC-04 | Link distinction ignored descendant decoration and keyboard cues. | Inspect rendered descendants, typography and hover/focus context; uncertain cues remain reviewable. |
| ACC-05 | Any style change could imply visible focus; near-total overlap could be called entirely hidden. | Pre-focus comparison, related-node/pseudo cues, bounded screenshot pairs, explicit uncertainty and complete-coverage geometry. |
| ACC-06 | Contrast rounded thresholds or assumed colors and missed ancestor effects/direct text. | Unrounded thresholds, actual opaque-background evidence, opacity/filter/blend review, disabled-control exemptions and configurable suggestion margin. |
| ACC-07 | Grouping lost occurrence/evidence detail and merged incompatible mechanisms or states. | Exact observation records, conservative root-cause identity, full evidence unions and measured counts. |
| ACC-08 | Privacy redaction collapsed query-distinct host pages. | Preserve actual page IDs/resource identities separately from safe display URLs. |
| ACC-09 | Intermediate PDF consolidation could remove audit history. | Same-scan/state guards, evidence/history transfer, source snapshots and actionable old-ID redirects. |
| ACC-10 | Image totals omitted items without pixel analysis. | Six-state item ledger with attempts, failures, locations and reconciled denominator; semantic success separate from pixel availability. |
| ACC-11 | PDF transport followed unchecked redirects and could read unbounded bodies. | Per-hop authorization/SSRF checks, bounded streaming, cookie-aware requests and distinct download/parse/check stages. |
| ACC-12 | HTTP errors/discovery loads/skips were ambiguously counted. | Final URL disposition ledger derived from actual completed checks; failures/skips have explicit reasons. |
| ACC-13 | AI availability, reuse, request attempts and failures were confused. | Cached preflight, shared budgets, sequential residency, context-sensitive cache, typed failures and reconciled telemetry. |
| ACC-14 | Human confirmation could be hidden or counted as dismissed by stale AI metadata. | Canonical lifecycle wins over advisory triage in findings, coverage and disposition summaries; code/human decisions do not inflate model resolution. |
| ACC-15 | Unparsed PDFs could fabricate metadata failures/execution; presentation filtering could hide findings. | Parse-gated document coverage and retained findings with evidence-quality warnings. |
| ACC-16 | Nested JSON, input values, authorization headers or internal paths could leak through secondary exports. | Shared recursive public-data boundary for main reports, issue logs and sidecars, with synthetic leak regressions. |
| ACC-17 | Logo/skip-link wording or an informative-image classification could automatically settle an unrelated adequacy/focus judgment. | Remove keyword dismissal shortcuts; assess existing alt text against actual image/context evidence; preserve measured keyboard/focus results. |
| ACC-18 | Missing or certainty-marker AI scores were replaced with invented confidence values. | Preserve bounded model-reported scores separately; unavailable/uncalibrated scores cannot drive dismissal; invalid scales/types retry and fail with real attempt telemetry. |
| ACC-19 | A native dropdown's complete option list could be reported as its visible label, producing incorrect 2.5.3 advice. | Separate rendered labels/action text from native values and options; keep visual hiding distinct from accessibility-tree hiding. |
| ACC-20 | CSS-visible elements could produce screenshots containing a covering overlay rather than target pixels. | Qualify target crops with bounds and sampled hit-testing; preserve explicit obstruction failures instead of presenting unrelated pixels as target proof. |
| ACC-21 | Blocked calls diluted model latency; partial timing records could fabricate request totals; displayed suggestions were blank. | Derive missing counters and sent-request latency from actual persisted attempts, separate blocked requests, and display recorded suggestion counts. |
| ACC-22 | Focus review guidance implied a 3:1 AA requirement and inert review buttons printed in PDFs. | Describe 2.4.7 visibility accurately, label 2.4.13 as AAA advisory, and hide inactive print controls. |
| ACC-23 | Journey membership and discovery-loaded pages could be mistaken for the complete inspected/candidate denominator. | Label journey matches separately and use the full final URL ledger for inspection scope. |
| ACC-24 | Embedded-PDF probing and direct image retrieval still bypassed bounded, validated resource transport. | Route those legacy paths through per-hop checks, byte/time limits and file-type validation while preserving local image/screenshot fallbacks. |
| ACC-25 | Non-unique selectors could attach the first element's context or pixels to a different observation. | Require exactly one target before/after capture and reject ambiguous AI context; retain original failure/evidence with the explicit match count and reason. |
| ACC-26 | Jira CSV fields did not share issue-log formula neutralization, and the writer contained unreachable duplicate code. | Share CSV cell protection and privacy redaction, preserve canonical values, and remove the unreachable block. |
| ACC-27 | AI evidence packets retained legacy select naming and alpha-blind contrast, contradicting measured checks. | Share DOM/AX names, qualify actual backgrounds and compositing, distinguish text/background from link/surrounding-text contrast, and retain uncertainty rather than invented ratios. |
| ACC-28 | Form-label remediation treated an invisible aria-label as complete visible instructions. | Require visible associated labels/instructions in both recommendation paths; retain the existing control instead of inventing a replacement input. |
| ACC-29 | A model-proposed dropdown replacement could omit choices, required attributes or event handlers. | Validate against authoritative source and fall back to preserving rule guidance; incomplete source excerpts never become complete replacement markup. |
| ACC-30 | Raw packet HTML truncation could cut a quoted attribute and appear to be complete replacement markup. | Preserve complete tag boundaries and quoted attributes, and explicitly mark shortened evidence excerpts as non-replacement markup. |
| ACC-31 | URL redaction removed `mailto:` and `tel:`, creating CSS selectors that did not match the recorded link. | Preserve these safe opaque schemes while removing query/fragment details; offline browser tests verify the exact target and keep preview success separate from source repair. |
| ACC-32 | Cross-page review scope counted a placeholder as one page; reproduction text and unavailable crop evidence could mislead readers. | Use recorded page/reference identities, explicit unknown scope and actual comparison URLs; print capture-qualified obstruction reasons beside the card. Reproduction guidance uses measured ratios and preserves uncertainty instead of inventing a 1.08 ratio or asserting an unconfirmed focus failure. |

No golden datasets, expected finding labels or human-review declarations were
changed. Compatibility tests were updated where their old assertions encoded
the corrected preview/source, cache/reuse or document/reference confusion.

### Accuracy-upgrade validation history

Failed and superseded runs remain under
`output/engineering-upgrade-2026-11-11/`; they are not final acceptance proof.

| Run | Actual pytest result | Interpretation |
| --- | --- | --- |
| Original baseline | 563 passed, 0 failed, 8 skipped; 432.03s | Functional baseline before this upgrade. Repository lint also found 110 generated-output errors; product-source lint was clean. |
| Initial integration | 723 passed, 12 failed, 8 skipped; 609.73s | Exposed real focus/evidence/state defects and obsolete contract assumptions, corrected in subsequent changes. |
| Pre-final integration | 761 passed, 3 failed, 8 skipped; 553.49s | Confidence, mock and schema failures were corrected. Source changed during execution, so this run cannot validate a frozen revision. |
| Pre-presentation pipeline | 844 passed, 2 failed, 8 skipped; 635.88s | Two obsolete wording assertions: discovery loads versus inspected URLs, and cache misses versus provider requests. Count assertions were retained; both corrected assertions passed their focused rerun. |
| Final frozen-source pipeline | **877 passed, 0 failed, 8 skipped; 838.12s** | All 885 collected cases accounted for; zero errors. Ruff, official W3C source validation, dependency compatibility, compilation and patch checks passed. |

Additional failed attempts are preserved: a live run failed when source was
edited during execution and imported mixed module versions; an initial smoke
wrapper incorrectly selected full mode and therefore failed its zero-AI
assertion; and synthetic Ollama checks rejected an initial schema mismatch and
an invalid confidence scale. Fresh isolated runs replaced those attempts.
The initial dependency check used unavailable `pip` inside a uv environment;
the supported `uv pip check --python` command passed subsequently.

An artifact check initially demanded replacement HTML even when the tool
safely withheld incomplete dropdown markup. The corrected check accepts either
a complete, option-preserving replacement or empty replacement code with
explicit manual guidance. The failed check and its correction remain recorded.

### Final verification — 2026-11-12

- Net test coverage increased by **314 cases**. The 318 new exact test keys
  include four semantic renames. Exact final JUnit reconciliation confirms
  **205 browser integration cases passed**, two optional browser cases skipped,
  and all **134 new browser regressions passed**. These are contract regressions,
  not a measured real-world precision/recall score.
- The eight skips require absent optional artifacts: historical scans 7, 53 and
  278; two Scan 84 HTML cases; two Neo Group reference-register cases; and one
  legacy fresh-PDF fixture path. The newly generated release PDF was checked
  separately. Exact test names and reasons are retained in
  [`validation-results.json`](output/engineering-upgrade-2026-11-11/validation-results.json).
- Both isolated release runs' 85 Python/template hashes match the final
  pipeline snapshot. The full pipeline's source hash guard passed; no golden,
  fixture or expected-data files changed.
- Fresh deterministic mode completed with exit zero in 73.73s wrapper time,
  72.52s scan-profile time and **zero AI requests**. All seven scan checks and
  six additional export checks passed.
- The fresh ten-page Neo Group run completed with exit zero: 568.01s audit
  before export, 700.04s profile total and 705.67s wrapper time. It started with
  an empty AI cache. The run overlapped pytest on the same laptop, so these are
  diagnostic timings, not a paired benchmark or speed claim.
- Live accounting reconciles: 47 URL records (10 INSPECTED, 37 SKIPPED); 55
  criteria (32 PASS, 4 FAIL, 9 REVIEW, 9 N/A, 1 NOT_TESTED); five root issues,
  16 occurrences and 19 grouped review tasks. All five findings remain
  NOT_VERIFIED; no website source repair is claimed.
- All 168 image items reconcile: 88 CAPTURED, 2 FAILED, 66 NOT_APPLICABLE,
  5 SKIPPED, 0 TIMEOUT and 7 UNSUPPORTED. No PDFs were discovered in this
  bounded live scope; local document regressions supply document-path proof.
- Ollama sent four real requests: three schema-valid responses and one timeout.
  Another 116 outcomes were blocked without sending a request under the
  configured AI budget. The separate text/vision transport smoke also passed.
  These tests do not measure model classification accuracy.
- All 28 live artifact checks passed. The 31-page PDF has text on every page,
  tags and an outline; those properties do not prove PDF/UA conformance.
  Public exports preserve corrected selector identity and explicit capture
  limitations. Preview success remains separate from source verification.

Current evidence: [release report](output/engineering-upgrade-2026-11-11/live-neo-release/report.pdf),
[artifact reconciliation](output/engineering-upgrade-2026-11-11/live-artifact-qa.json),
[complete validation history](output/engineering-upgrade-2026-11-11/validation-history.json)
and [accuracy dossier](docs/ACCURACY_UPGRADE_2026-11-11.md).

## Previous reliability update — 2026-11-09

| ID | Identified issue | Change | Validation |
| --- | --- | --- | --- |
| AUTO-01 | Terminal scans request scope confirmation; empty or unauthorized input can look successful. | Default to unattended execution, retain opt-in `--interactive`, reject invalid inputs, close summary database handles. | Focused CLI/authorization tests and final suite passed. |
| CHECK-01 | Browser inspection failure can fabricate a bypass-block PASS. | Preserve an inconclusive result for failed or unusable inspection; avoid raw exception disclosure. | 21 focused tests passed. |
| SCOPE-01 | Cross-page findings lose affected URLs and page counts. | Preserve unique sanitized affected URLs and their evidence associations. | 4 focused tests passed. |
| VERIFY-01 | A prior scan for another target can be selected; absence of a violation can be treated as repair without retesting. | Match target lists and require a successful check on the same page and rule. | 31 focused tests passed. |
| PRIVACY-01 | URL redaction retains embedded usernames/passwords. | Remove URL user information as well as query strings and fragments from report-facing URLs. | Focused redaction regression passed. |
| LOG-01 | Finding exports depend on PDF report generation. | Export JSON and CSV issue/fix inventories for every completed scan, outside folders removed by cleanup. | 12 exporter tests and final browser/report pipeline tests passed. |
| PREVIEW-01 | Repair previews can execute captured scripts or fetch live resources, reuse prior patches, and continue with stale row variables. | Isolate saved-page previews per finding, require a unique target, and keep failures unverified. | 22 focused tests passed; one existing artifact-dependent skip. |
| VERIFY-02 | AI fix validation can misread axe result objects and falsely verify a remaining or untested failure. | Require explicit, correctly parsed same-rule execution results. | 70 focused AI/verification tests passed. |
| BENCHMARK-01 | The benchmark CLI defaults to a missing optional root data copy. | Use the existing canonical dataset resolver by default; retain explicit `--expected` overrides. | Included in the full suite; benchmark labels are unchanged. |
| QUALITY-01 | Repository-wide lint reports 170 existing formatting/import/control-flow issues. | Format the generator without changing its AST, simplify an equivalent criterion branch, and remove an unused entrypoint import. | Repository Ruff clean; generator AST identical. |
| CSV-01 | Page-controlled text in the new CSV export can be interpreted as spreadsheet formulas. | Escape formula-leading CSV cells while keeping canonical JSON unchanged. | Included in the 12 exporter tests. |
| PDF-01 | Windows text conversion changes PDF byte offsets and breaks parsing. | Mark PDFs as binary in Git; restore the fixture byte-for-byte from HEAD. No fixture content or golden expectations changed. | Six focused PDF/browser tests passed; fixture hash matches HEAD. |
| TEST-01 | Benchmark tests require an untracked real scan database and write run files into the repository. | Isolate accounting/delegation tests in temporary databases and directories. All existing assertions retained. | Seven command tests and two delegation tests passed. |
| RESUME-01 | Resuming an incomplete scan discards completed-page inputs to cross-page comparisons. | Persist/reuse page shapes; reconstruct legacy evidence through the authorized loader; retain prior results if reconstruction fails. | Five resume regressions plus two existing scan tests passed. |
| SKIP-01 | Arbitrary fragment links, missing destinations, or inaccessible skip links can be treated as working bypass mechanisms. | Share measured candidate inspection across both checks, verify content destinations and focusability, preserve uncertainty for alternatives, and honor the configured early focus window. | 17 real-browser cases plus existing compatibility tests; 57 combined pipeline tests passed. |
| TEST-02 | Historical reference/scan tests assume private artifacts exist whenever the database file exists. | Check for the actual optional reference register and historical scan; add independent synthetic reference rendering coverage. | One independent reference test passed; three explicit missing-evidence skips. |
| RESILIENCE-01 | New comparison-shape extraction initially aborted scans when metadata was unavailable. | Validate observations, retain completed page checks, disclose incomplete comparisons, and continue recommendations without inventing a successful comparison. | Seven focused recovery/scan tests passed. |
| TEST-03 | Mocked AI and deterministic scan tests use the application's default database and can resume each other's partial runs. | Give each test its own temporary database. | Covered by focused recovery tests and the final suite. |

The reusable `python scripts/check_project.py` command runs repository-wide Ruff
and pytest and returns nonzero if either fails. Dependencies are installed in the
project's ignored `.venv`; no new runtime dependency was added.

## Final validation — 2026-11-09

- All 67 test files were run against the completed code in three groups:
  **571 cases, 563 passed, 8 skipped, 0 failures, 0 errors**.
- Repository-wide `ruff check .` passed. Patch whitespace checks passed.
- A separate offline browser-to-PDF-and-logs smoke test passed using Playwright's
  standard browser installation, without a custom browser-path environment setting.
- The eight skips require unavailable optional artifacts: historical scans 7, 53,
  and 278; two scan-84 HTML checks; two Neo Group reference-register checks; and
  one fresh-report PDF check. Their original assertions remain intact.
- One parallel run encountered a Chromium screenshot protocol error. All eight
  render-quality tests passed in isolation, then the entire affected group passed
  when rerun alone. No assertion or expected result was relaxed for this error.
- The benchmark generator's attribute-free Python AST is unchanged. The PDF
  fixture matches the committed bytes exactly. Benchmark labels, golden results,
  and human-review flags were not changed.
- Local detailed results are in `G:\Larry\.cache\iaap-final-summary.json` and
  `iaap-final-1`, `iaap-final-2`, and `iaap-final-3` XML/log files in that directory.
- Dependencies and Chromium are installed for the local project environment.
  Automatic approval review rejected optional default-database cleanup because
  that database could contain meaningful audit history; it was left intact.

## Limits and follow-up

- Unattended execution does not make every WCAG criterion decidable by software.
  Review, error, and untested states remain visible in outputs.
- No target website was supplied; this update uses local fixtures and isolated
  browser tests. Live target behavior and installed Ollama models are not assumed
  to have been measured.
- Benchmark labels and human-review flags are unchanged. No accuracy percentage
  is inferred from unit-test results.
- Optional historical client reference and scan artifacts are not fabricated.
  Artifact-dependent regressions run only when their real inputs are available.
