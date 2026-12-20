# Audit tool issue and fix log

## Report export across journeys · 20 December 2026

Two different findings could share a report ID when their controls had the same
selector and needed the same type of repair. The second journey then linked to
the first finding and export stopped. The report now distinguishes those cards
using the same grouping information as the scan. Unaffected IDs stay unchanged.
An offline test reproduced the failure on two pages and verified both findings,
their locations and separate repair guides in the exported report. The dashboard
PDF endpoint also returned both findings. The original UI scan was unavailable
in the local database.

## Windows capture, saved reports and dashboard performance · 20 December 2026

- **Windows screenshot losses.** The first isolated run exposed seven failures on paths of 260–268 characters. The immutable attempt file now has one UUID in the same scan directory. The capture ledger retains its page, selector, purpose, finding and digest. Published files also share one short per-target UUID. A separate Windows run exercised 81 screenshots under real 203-character parent directories. The longest path was 249 characters. The regression covers a failed highlight and its retry.
- **Database writes during reads.** Rendering a saved scan used to refresh the coverage table and commit a transaction. Reading a report now computes coverage without writing it. Scanning still owns the persisted cache. Schema changes are transactional, legacy foreign keys are checked before commit, and evidence lookup uses a page and evidence type index.
- **Unfinished scans.** Re-exporting a pending scan preserves the original status in structured data. The readable report warns that it uses saved evidence. Finalising a new scan follows a separate path.
- **Slow exports and lost recommendations.** Jira export now sanitises just the requested fields. It includes supported fixes, completion checks and a warning when one row represents several targets. This avoids processing full screenshot packets for CSV. Canonical JSON and appendix files stream through sibling temporary files. An interrupted write leaves the previous complete file intact.
- **Unwanted side effects.** Public dashboard reads and previews no longer rewrite inventory and appendix files. The dashboard opts into a compact findings response that keeps target identifiers and guidance. Other API consumers retain the full response.
- **Print layout.** A caption had occupied page 286 of the previous draft by itself. Captions now travel with their galleries. The PDF marks long observed HTML as excerpts limited to 12 lines or 720 characters, whichever comes first. The HTML retains the full recorded text. Proposed fixes remain separate and unabridged.
- **Incorrectly grouped controls.** A shared field name let distinct radio buttons merge. The tool now checks element identity, retains source IDs through grouping and separates the eight recorded radio controls. The original checks, page, finding and occurrence remain individually addressable.
- **Contrast precision.** AA and AAA guidance, tables, CSS comments and suggested changes use the same three-decimal display without rounding up. Decisions use unrounded values. The original detector evidence keeps its recorded precision.
- **Unavailable first frame.** An otherwise readable test page had an unavailable pixel inspection. The tool now tries one more screenshot when capture or decoding fails. Two unavailable frames leave the page partial. A valid blank frame is never retried to change the outcome.
- **Independent case comparison.** The earlier verifier incorrectly required a newly generated report group ID to appear in the list of source findings. The revised check validates matching, unique report IDs and action guides separately from the original database member IDs. It checks exact occurrence, finding, page, check, DOM, category and outcome links on the unchanged reference catalogue.
- **Validation harness.** Isolated tests now include the three deployment metadata files read by a static test. They do not start containers. The saved-evidence verifier reads separate screenshot metadata and checks each image against its own page, target, kind, ID and digest. The original failed attempts remain available.
- **Unsupported text alternatives.** A logo-like filename, page title or domain could cause an invented destination such as “W3 home” on a piece of decorative trim. Current suggestions rely on the recorded image and control context. A missing purpose triggers a review instruction. Existing raw evidence remains intact, including historical previews.
- **Link, keyboard and select instructions.** Script-like navigation no longer supplies accessible names. Forced focus loss calls for removing the blur handler and retesting with a keyboard. Duplicate link guidance distinguishes destinations. A select's label must point to a matching unique ID. A successful temporary attribute edit alone cannot establish that these repairs work.
- **Summary and dashboard.** Each priority repair names its location and links to the corresponding finding IDs. Location notes account for unavailable and privacy-masked evidence. At 320 CSS pixels the scan selector now shrinks alongside its label. Image controls, colour comparisons and code regions have explicit roles and accessible names.

The [verification record](docs/LIVE_WEBSITE_REVIEW_2026-12-19.md) tracks the scope of each run.

## Historical review - 2026-12-19

Final release validation is pending. The latest completed v15 suite recorded
1,628 passed, 14 failed and seven existing skips; its live run timed out after
producing only a partial PDF. The v11 suite passed 1,471 tests with seven skips,
but its real website PDF export failed. Earlier
versioned validation below remains historical. See the
[live review record](docs/LIVE_WEBSITE_REVIEW_2026-12-19.md) for failed attempts,
evidence limits and the diagnostic sidecar incident.

| Identified issue | Repair / current verification |
| --- | --- |
| Readable report sanitization traversed millions of unused duplicate values and exceeded the private-clone diagnostic bound | Applied a presentation-only projection before the unchanged privacy pass; all 15 candidate presentation checks passed. Actual complete live export acceptance remains pending |
| Report metadata removed normative WCAG fragment links and altered quoted JavaScript source | Applied strict locally catalogued WCAG anchor preservation and inert source-snippet handling with privacy controls; the composed candidate check passed 71 cases, including the unchanged original reproduction |
| Contrast narrative rounded differently from its measurement table | Applied the same conservative canonical display string to both; installed regressions remain pending |
| New report helpers and provenance fields invalidated isolated historical test assumptions | Updated macro extraction and exact metadata contracts while preserving original assertions and thresholds; original failing suite retained |
| The output-only application verifier compared each candidate against a stale final row | Retained its failed receipt and helper. Independently reproduced the verifier error and checked all fourteen current files, their own candidate hashes, all actual prior backups and protected inputs; the separate verification receipt passed |
| PNG blank detection sampled filtered PNG residuals rather than decoded pixels | Applied a bounded Pillow decoder; 31 selected tests passed, including an actual browser screenshot rejected by the old code |
| Text cleanup could corrupt structured screenshot data and exact selectors | Applied shared structured privacy handling and key-aware wording cleanup; 77 selected report checks passed without source or protected-input mutation |
| Evidence grouping repeatedly copied its growing prefix | Applied one ordered union per group; five regressions passed, including logical work bounds and independent output ownership |
| Identical screenshots were repeatedly assessed for blankness | Applied a bounded per-report verified-byte assessment memo; each record still passes its own digest and identity checks |
| AAA contrast could record PASS for the same normal-text targets already failing AA | Applied the enhanced-check threshold correction while retaining other pinned options; old code had three failed regressions, candidate passed nine selected cases |
| A re-export could write JSON sidecars into the saved scan directory | Applied separate artifact destination and evidence lookup paths; two native regression cases passed, including unchanged saved files and exact screenshot pixels in HTML/PDF |
| Shared report data expanded to billions of text characters during repeated privacy traversal | Applied a bounded per-call traversal memo; 92 selected checks passed. Controlled logical redaction work fell from 1,447 calls to 25 with equal complete values and independent mutable outputs; real report timing remains pending |
| Repeated PNGs inside separately parsed JSON bypassed traversal reuse and were decoded again | Applied a separate per-report PNG validation-decision cache, capped at 1,024 entries and 32 MiB of ASCII encoded text; 105 selected cases passed, including real decode counts, unchanged pixels and exact own-location metadata |
| JSON export built and reparsed complete expanded output strings in memory | Applied incremental JSON writing with validation of the sanitized canonical metrics; six cases passed with exact legacy bytes and default conversions. The 25,190,972-byte controlled export used 1,406,846 traced working bytes versus 101,272,222 before repair; this measures the JSON boundary only |
| Real diagnostic JSON repeated detailed derived finding records and reached 5.35 GB | Applied schema-v2 references for repeated derived memberships; canonical findings, own occurrences, screenshots and target repair guides remain complete. All 24 selected checks passed; fresh real-export size remains pending |
| The dashboard JSON endpoint materialized its complete response | Applied streamed JSON responses; four focused cases passed with identical 25 MB bytes and reduced measured working memory |
| Criterion 2.1.1 was mistaken for WCAG version 2.1 and rewritten incorrectly | Applied shared criterion-aware prose normalization and explicit criterion labels while preserving recorded source code; 17 selected report checks passed |
| A proposed image repair repeated the unchanged defective markup and assumed an interactive purpose | Applied purpose-aware guidance that withholds invented source code and explains informative, functional and decorative alternatives; six selected checks passed |
| Deterministic decorative-image decisions were counted as AI advice | Applied explicit no-attempt provenance and historical report normalization only for recorded code-rule classifications; four selected checks passed, including genuine-AI controls |
| Wrapped inline text was rejected as obstructed because bounding-box samples hit parent whitespace | Applied bounded sampling within each actual client rectangle, retaining strict identity, overlay rejection and qualified colour proposals. Thirty selected checks passed, including actual two-line browser captures |
| Output-only draft preparation corrupted existing Unicode in two candidates | Corrected both candidates from exact reviewed UTF-8 bytes before application; preserved the rejected drafts and verified the complete intended diffs |
| Repository-wide Ruff classified an API import differently from the candidate-only lint context | Moved one import in the new projection regression module; exact import inventory, test function ASTs and assertions remain unchanged. The original v14 Ruff failure is retained; the v15 build, freeze and repository-wide Ruff checks passed |
| The controlled pipeline expected a single contrast threshold per selector even when it failed both AA and AAA | Retained the original failed proof and corrected only the output-only evaluation contract. The fresh proof requires all four rule/criterion/target pairs with distinct canonical occurrence/check identities, correct thresholds and all existing screenshot and non-application guards; it passed on unchanged source v15 |
| The v15 live run reached its overall deadline after native PDF creation | Retained the failed run and partial 432-page PDF unchanged. HTML, JSON and Jira exports did not complete; a bounded private-clone timing diagnosis is investigating the report phases. This is not accepted as a successful audit |

The report/image, AAA and export repairs were applied with actual before-file backups.
The final fresh scan, full suite and all-page PDF review must pass before a new
website PDF is published. No website source has been modified.

## Additional UI and benchmark corrections - 2026-12-19

| Issue identified | Repair and verification requirement |
| --- | --- |
| The drawer made the app shell inert, hiding its existing status announcement | Put the copy status inside the active dialog; announce clipboard success and failure, reset stale copied state after failure, and retain keyboard/focus behavior |
| The detection harness counted only contextual contrast, despite two canonical axe targets being retained | Count each actual expected target by its own canonical finding/check/occurrence identity; preserve both expected targets and all nine assertions |
| The pipeline harness expected all four intentionally short/error fixtures to be fully audited | Require the actual one failed HTTP503 page and three honestly partial short-content pages, their own stages, navigation and precise reasons; preserve all eleven assertions |
| Page IDs in the export were strings while execution IDs were integers | Normalize only positive integers and canonical ASCII decimal strings; reject invalid forms, missing IDs, mismatches and duplicate aliases; keep four exact unique identities |

The retained v8 standalone benchmark is **FAIL**: detection 9/9, pipeline 10/11.
Only the page-ID comparison failed; every other recorded pipeline partition
check passed. The actual export links each of the four pages to its own typed
execution record. This is an evaluation-contract correction, not a production
detection improvement or a change to fixture/expected/golden labels. The
candidate's 29 pure helper contracts passed separately; the fresh full v9
benchmark passed on the current frozen source. Fresh standalone benchmarks passed 9/9 detection and 11/11 pipeline assertions on current9. These controlled fixtures do not establish production accuracy or performance gains.

## Capture reliability correction - 2026-12-19

| Issue identified | Repair and limit |
| --- | --- |
| A visible logo's strict DOM-handle acquisition expired after one second | Allow five seconds for the same strict acquisition; retain unique-selector, connected-node, original-markup and post-capture identity checks |
| A sibling's own crop failed at the native screenshot deadline | Bound padded-crop bounding, scroll, hover and locator-screenshot operations at five seconds; keep occurrence ownership and ambiguity rejection |
| All crop I/O could fail while terminal metadata retained a positive visibility reason and usable=true | Mark unsuccessful crops unavailable and unusable, preserve each actual exception in structured capture_failures, and expose concise first-line reasons to the UI/PDF |
| The frontend assertion could run while the real API-backed audit was still loading | Wait for its exact consumed findings request to finish and for the loading heading to disappear; retain original location/image assertions and verify actual image loading |
| An intermittent small-link failure omitted its capture metadata | Add metadata as assertion context without changing the predicate; retain the original failure and the isolated non-reproduction as separate evidence |

The [old-code regression](output/evidence-ui-2026-12-18/crop-regression-v6-red/receipt.json)
records one expected **failed test** with the original metadata defect. The
[repaired regression](output/evidence-ui-2026-12-18/crop-regression-v6-green/receipt.json)
records one actual passed test. Both reconcile the exact node, JUnit, phase and
read-only database guards. This narrow demonstration is separate from full-suite
acceptance; native deadlines are per operation, not a five-second total scan
deadline.

Current update (2026-12-19): each recorded occurrence keeps its own evidence,
WCAG requirement, observed barrier, supported repair guidance and verification
steps. Screenshots, CSS-pixel locations and exact repair values are included
only where recorded and qualified; unavailable captures or measurements remain
explicit. The [current source freeze](output/evidence-ui-2026-12-18/source-freeze-v9.json)
records source aggregate `bc85d06b10847e321ff69f8474d867f78790c1c3f50b302d5fd66c2ce6df39c6`. The actual stable frontend build passed with the complete
current source and compiled assets unchanged before and after.

The earlier capture repairs retain bounded five-second operations, strict
target identity and truthful unavailable metadata. The original regression
failed on old code and passed after repair; its failed JUnit is retained.
The drawer now announces clipboard results within the active dialog and clears
stale copied state on failure. Benchmark repairs preserve expected targets,
fixtures and assertion inventories while measuring canonical target identities
and the fixtures' actual partial/failed execution states.

The controlled current v9 pipeline proof uses local fixtures with AI disabled.
Assistant visual inspection covered all 27 rendered PDF pages and 15 UI
captures saved by the proof, separate from the
tool's Ollama path. Local Ollama vision remains unverified after two bounded
timeouts. PDF extraction does not perform OCR; unreadable or image-only content
can retain untested content checks. These checks and image review do not
establish PDF/UA or complete WCAG conformance.

**Historical v9 automated validation: PASS.** That suite recorded **1,440 passed, 0 failed, 0 errors and 7 historical optional-artifact skips** across 1,447 collected/finished/JUnit cases. Counts are derived from actual shard events/JUnit and match the independent review; they are not the latest source's acceptance result.

All eight exact selections passed within the complete current v9 suite: ui-build-v3 9/9, api-qualification 50/50, precise-colour 73/73, report-presentation 17/17, aaa-privacy 33/33, review-verdict-integrity 30/30, v5-regression-contracts 11/11, capture-diagnostics 22/22. Scopes overlap and are not summed.

The fresh controlled pipeline and automatic PDF/UI checks passed. Assistant visual inspection of saved images covered 27 actual PDF pages and 15 UI captures. The receipt reviewer_kind is model and human_review_performed is false. This inspection is separate from the tool's Ollama vision path, which remains unverified after two bounded timeouts.

Fresh standalone benchmarks passed 9/9 detection and 11/11 pipeline assertions on current9. These controlled fixtures do not establish production accuracy or performance gains.

Final acceptance is recorded separately by the pinned read-only collector after publication of these documents. Automated results do not establish complete WCAG or PDF conformance.

The preserved [v5 suite review](output/evidence-ui-2026-12-18/full-suite-final-v5.review.json)
is **FAIL**: 1,435 passed, four failed, zero errors and seven optional-artifact
skips across 1,446 cases. Its PDF/UI proof is historical. The retained v8
standalone run is also **FAIL** (detection9/9, pipeline10/11) because canonical
string page IDs were compared directly with integer execution IDs. Neither
failed run is relabelled as a pass. The original small-link capture failure was not reproduced in its unchanged
isolated check; its historical cause remains unresolved. Original evaluation
inputs and the current default database are checked against actual retained byte backups; the disclosed
earlier database-initialization incident is not reversed or concealed.


## Precise evidence, repairs and professional UI - 2026-12-18

| Issue identified | Repair |
| --- | --- |
| Screenshots hidden and finding details hard to scan | Evidence-first workspace and drawer with prominent context/crop views, clear navigation and responsive controls |
| Grouped findings could show one element's evidence or repair against another | Keep screenshots, measured values, proposed code and verification steps tied to each recorded occurrence |
| Captures lacked explicit pixel-coordinate provenance | Separate raw viewport, annotated locator and target crop; record selector, viewport, scroll, DPR and CSS-pixel bounds |
| Capture files existed without an occurrence association | Attach only to a unique matching finding/page/selector occurrence; retain explicit unavailability for ambiguity |
| Same database page IDs represented as strings/integers incorrectly withheld images | Normalize identity representation while retaining mismatch rejection |
| Generic palette and image-overlay repairs invented exact values | Remove prose/default colour mining and unmeasured overlay CSS; propose exact values only from qualified measurements |
| Colour solver could choose the wrong lightness direction or miss final rounding | Search lighter/darker solutions and recheck final 8-bit hex colours against the unrounded threshold |
| Legacy thresholds could downgrade AAA or infer large text without font facts | Use explicit recorded classification/size/weight; conservative AA/AAA normal-text thresholds otherwise |
| A near-threshold failure could display as a passing rounded ratio | Truncate displayed measurements and retain evidence precision through report formatting |
| Non-text contrast assumed the responsible CSS property was text colour | Require border/fill/stroke/outline and adjacent-colour measurements before exact property repairs |
| Nested verification arrays reduced readability | Normalize shared verification instructions into individual text steps |
| New presentation fields could bypass public export redaction | Route API action guides through the existing recursive privacy boundary; regress nested source/capture redaction |
| An element could move or be replaced between the crop and context captures | Hold an identity/markup guard across capture, compare geometry, and publish no target images when those checks fail |
| Aggregate keyboard findings copied the first target's HTML, focus state and measurements to other targets | Scope facts to the recorded page/selector and retain each captured focus state's own evidence; keep unsafe aggregate facts as provenance |
| Empty or conflicting image identity could be treated as target proof | Withhold contradictory associations and retain explicit unknown-location limits |
| Frame/shadow context could still produce an exact CSS patch | Suppress unsupported source patches even when an individual path value is empty |
| AAA contrast was detected without the rendered qualifications needed for exact repairs | Apply the same conservative target qualification to enhanced contrast while retaining each recorded 7:1 or 4.5:1 threshold |
| Enrichment processed only the representative of a merged group | Enrich each exact occurrence/check target, preserve its own rule, colours and font facts, and cap browser work at 256 targets per page |
| API occurrence snapshots predated capture qualification | Refresh only from the exact matching scan/page/check/rule/selector; reject contradictory inner metadata and keep the cached context unchanged |
| Refreshed raw check details could expose private data | Redact the entire response, including nested occurrences and provenance, after enrichment |
| Duplicate observations of one proven node lost otherwise valid screenshots | Share captures only when all matching observations have the same proven node identity; retain ambiguity rejection |
| Later custom checks never received page context and target captures | Run a bounded post-check pass that skips already attempted finding/selector pairs |
| Default caret hiding reserialized input attributes and caused valid captures to be rejected | Preserve the caret during context/full-page capture and assert unchanged input markup with all three evidence views |
| The PDF repeated an identical implementation block above its target repair | Print the qualified target patch once; retain legacy code only when no authoritative action guide is available |
| A changed solid theme/font could qualify an old contrast measurement | Withhold exact proposals on measured state contradictions, preserve the original observation and show a remeasurement limitation |
| Screenshot privacy styling persisted into later checks and changed measured colours | Scope capture masking to each operation, restore the original page state on success and failure, and retain keyboard capture masks |
| Raw contrast measurement frames could be saved with editable content | Sample the original pixels in memory; retain the real capture hash and accounting without storing that frame; use separately masked report evidence |
| Single-location PDF cards omitted detailed repair and verification steps already present in the shared guide | Print the target's detailed steps for single-location findings and retain the existing fallback when those steps are unavailable |
| Summary cards could display a grouped representative's selector/image while the drawer showed the correct occurrence | Derive the card's location and screenshot from the same authoritative action-guide location as its detail view |
| Dashboard recalculation cleared related-criterion failures without any review decision | Preserve the canonical failure unless accepted decisions cover every relevant failed execution; keep page and scan check identities separate |
| Dismissing a detector finding could erase a confirmed or unresolved review task | Reconcile the complete recorded task inventory; confirmed review failures take precedence and incomplete decisions retain verification |
| Excluded raw test-content checks could block a legitimate reviewed dismissal | Use the canonical filtered failed-execution inventory when present, preserving authoritative empty lists |
| Related WCAG sections showed a failure without a route to the detailed evidence | Link the full root-cause repair and show only the matched occurrence's recorded location; label root-level associations explicitly |
| Legacy after-code could reappear after the qualified guide withheld it | Make the guide authoritative in the PDF and remove the standalone fallback that restored unqualified code |
| A legacy finding without an action guide raised a template exception | Supply an empty location inventory for the legacy path while retaining authoritative-guide gating |

The v5 controlled PDF/UI proof passed within its recorded scope. Its full suite subsequently completed with 1,435 passed, four failed, zero errors and seven skips; the independent FAIL review remains unchanged. The earlier proof does not establish current acceptance.

Validation history is separate from the product repairs above. The complete v4
suite recorded 1,431 passed, eight failed, zero errors and seven optional skips;
its independent FAIL review retained all safety/accounting/protection gates.
Five test modules needed corrections for RAM-only measurement evidence, numeric
contrast formatting, exact own-image association/current unavailable wording,
semantic AI/colour checks and isolated resume browser I/O. All original
privacy/measurement/lifecycle safeguards remain; evaluation labels are unchanged.
The initial git-application byte-pin failure was resolved with verified
newline-only normalization. The first focused attempt was lint-only with zero
tests; formatting-only threshold revision2 then passed the 11-case retry.
Failed attempts and byte backups are retained, not counted as passes.

Validation and reviewed artifacts are recorded separately in the
[current engineering record](docs/EVIDENCE_UI_UPDATE_2026-12-18.md).
Earlier acceptance receipts below are retained unchanged.

## WCAG AAA, frontend and readable reports - 2026-12-17

GitHub was fast-forwarded from `5fb10e3` to `f7124a6`. Evaluation files retain
their original hashes. Default-database initialization during the diagnostic
run is recorded below; original byte preservation is not verified. See the
[engineering record](docs/AAA_UI_REPORT_UPDATE_2026-12-17.md) for test receipts.

| Issue identified | Repair |
| --- | --- |
| No selectable AAA inventory or execution | Explicit AA/AAA configuration, CLI/API/UI selection; 31 additional criterion records; AAA axe probes and conservative rendered checks |
| First scan inaccessible with an empty dashboard | First-run launcher and clear loading/error/retry states |
| Scan details could be overwritten by an older response | Guarded data selection and stale response handling |
| Dense interface and finding details | Responsive restrained layout and requirement/location/observation/fix/verification drawer |
| Plain letter/number shortcuts could alter review selection | Modifier-key shortcuts, focus management and explicit persistence |
| Reports repeated large cards for every criterion | Detailed action cards by A/AA/AAA, compact complete coverage appendix, optional technical HTML |
| PDF stage labels and report references unclear | Separate download/parse/extraction/audit status; document/host counts and recorded targets |
| Viewer/download URLs and extraction errors mishandled | Bounded wrapper resolution and temporary-file parsing; explicit locked/corrupt/extraction states and cleanup |
| Browser PDF fallback buffered unrestricted responses | Cookie-aware bounded streaming with redirect, host and IP validation |
| Dashboard dependencies missing from installation | Declared local web, test and Word-export dependencies; lazy Word import |
| Review-decision export used stale finding presentation | Rebuild report presentation from current canonical findings at render time |
| AAA repair formatter lowered contrast thresholds | Preserve 7/4.5 thresholds and evidence-specific AAA repair guidance |
| Empty accessible names appeared in suggested link code | Suppress unsupported repair code and retain manual guidance |
| Redacted URLs inflated signed-query page-reference counts | Preserve raw reference identity and avoid counting derived display aliases again |
| Pixel grouping dropped distinct page context and evidence | Keep per-page tasks and semantic context; cache only equivalent provider inputs |
| Expired inference budgets blocked valid cached results | Look up persistent cache before enforcing uncached inference limits |
| Ratio formatting altered timestamps containing `:1` | Restrict contrast normalization to complete ratio tokens |
| Merged printable cards omitted secondary measured targets | Print a compact per-target observed/required table and criterion repair guidance |
| Simplified layout hid failed-page reasons and recorded report disclosures | Restore printable URL/HTTP/reason and scope details; keep raw counts, triage and actual advisory history expandable in HTML |
| Verification tasks disappeared without an actionable criterion card | Render each unmatched recorded task once, retaining its reason, instructions and known location |
| AAA review records lost selectors and grouped reports hid measured targets | Persist observed selectors; print bounded per-target evidence with actual measurements, requirements and recorded source fallback |
| Focus guidance described AAA as outside an AAA-selected audit | Separate SC 2.4.7 visibility from the additional SC 2.4.13 evaluation without inventing an executed AAA check |
| Journey-scope label claimed an appendix while findings remained in criterion sections | Preserve recorded journey classification, explain inclusive totals, and label retained findings accurately |
| Blocked or stale image classification could be shown as advice | Require an eligible recorded state and retain errors separately from recommendations |
| Missing pixels produced only a generic preflight message | Add explicit manual-inspection/recapture guidance while retaining every missing field and blocking inference |
| CLI summary initialized the default database after a mocked scan | Open the completed scan database read-only; use explicit temporary mock databases; regress exact-byte/schema preservation and no creation on missing persistence |
| Upstream tests expected retired model caps and discarded semantic image context | Align request-setting expectations with pulled code and match the actual evidence prompt; retain retry, budget, schema and context-isolation assertions |
| Interrupted language tests left generated HTML inside the source tree | Preserve the residue as diagnostic evidence and serve dynamic fixtures from per-test temporary directories |

Temporary previews remain separate from source changes and verified resolution.
The report never treats an untested criterion or downloaded PDF as a PASS.

The first frozen suite completed 1,236 cases (1,207 passed, 21 failed, eight
skipped, zero errors). The failed receipt remains intact. Its database hash
guard also caught the CLI initialization: two empty upstream tables/indexes
are present and the four existing November scans remain. No original byte
backup was available, so exact restoration and before/after row comparison
cannot be claimed. See
[the database investigation](output/aaa-ui-report-2026-12-17/database-drift/analysis.json).
The corrected run protects the separately recorded post-diagnostic state and
opens the default database read-only during tests; it does not replace the
original baseline or rewrite the failed gate.

Final validation on 2026-12-18 completed all 1,247 collected cases: **1,239
passed, eight skipped, zero failures/errors**. Ruff passed. The skips require
unavailable historical/reference artifacts or an optional fresh-report path;
they are not counted as exercised passes. Source, runner, protection receipt
and the disclosed post-diagnostic database state stayed unchanged during the
complete run. The interrupted December 17 repeat remains incomplete evidence.
See the [final acceptance receipt](output/aaa-ui-report-2026-12-17/acceptance-receipt.json)
and [exact skip reasons](output/aaa-ui-report-2026-12-17/full-suite-release-2026-12-18.review.json).

## Pre-audit remediation - 2026-11-15

The November work covered crawler, report, visual measurement, AI and workflow
repairs. Its original instruction attachment and separate per-ID dossier are
absent from this checkout; the retained historical repair notes follow. Refer to
the current evidence dossier above for the present validation cycle.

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

Historical remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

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
