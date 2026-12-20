# Evidence and repair presentation update — 2026-12-18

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

This update responds to the request for a professional audit workspace and
precise, screenshot-backed repairs in the UI and PDF. It follows the separate
[AAA/PDF update](AAA_UI_REPORT_UPDATE_2026-12-17.md); that update's receipts remain
historical evidence and do not validate these new changes.

## Changes

- Findings show their captured evidence prominently. A location selector switches
  the screenshot, measurements, proposed source change and verification steps
  together. Missing or failed captures retain an explicit explanation.
- Each actual occurrence owns its evidence. A representative root screenshot
  is never borrowed for another element. Current captures record the original
  viewport, a separate annotated locator and target crop, with selector, viewport,
  scroll, device pixel ratio and CSS-pixel coordinates where measured.
- A shared read-only action guide supplies the API and PDF with the WCAG
  requirement, actual location, observed result, measured values, proposed repair
  and verification instructions. Page/document checks do not invent pixel
  locations. The PDF groups A, AA and AAA findings and retains complete coverage.
- Qualified text contrast findings include the recorded foreground/background,
  exact proposed foreground hex value, required ratio and recalculated final
  8-bit ratio. The solver searches both lighter and darker alternatives. Display
  values cannot round a failure into an apparent pass.
- Exact colour changes require a unique visible target, solid opaque colour pair,
  and unobstructed measurements. Gradient, image, ambiguous and obstructed cases
  retain their limitations. Non-text issues do not assume a text-colour property.
- Reports no longer manufacture a generic colour from prose or a default palette.
  Proposals remain unverified source suggestions; preview success cannot resolve
  a website finding or claim an actual source change.
- Capture privacy masks are temporary and restore the original page state, so
  later checks measure the page's own styles. Raw contrast measurement frames
  remain in memory; the ledger retains their hashes and actual capture status.
  Report evidence uses separately masked captures.
- Dashboard recalculation retains failures supported by related findings or raw
  checks. Clearing a failure requires an accepted relevant decision that accounts
  for its recorded failed executions. The proof compares the UI's actual initial
  API response with the PDF's canonical criterion inventory.
- Related PDF sections link to the full finding and matching target. Page and
  scan check IDs use separate namespaces; one occurrence's location is not shown
  as another occurrence's proof. Associations recorded only for the root cause
  are labeled accordingly.
- A guide that withholds source code is authoritative. Neither PDF legacy code
  nor standalone after-code can restore an unsupported patch. Older findings
  without a guide retain a guarded rendering fallback.

WCAG references: [minimum text contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html),
[enhanced contrast](https://www.w3.org/WAI/WCAG22/Understanding/contrast-enhanced.html),
and [enhanced target size](https://www.w3.org/WAI/WCAG22/Understanding/target-size-enhanced.html).
Threshold comparisons use unrounded ratios; target-size exceptions remain
explicit verification tasks.

## Evidence protection

Before this update's tests, actual byte copies of the default database and three
evaluation inputs were saved and their hashes verified under
`output/evidence-ui-2026-12-18/baseline/`. The protected database starts from the
disclosed post-diagnostic state (`23a835a1…`), not the unavailable original
pre-initialization bytes. This backup does not undo or conceal the prior incident.
No website source repository was supplied; only the audit tool is modified.

## Capture reliability correction - 2026-12-19

| Issue identified | Repair and limit |
| --- | --- |
| A visible logo's strict DOM-handle acquisition expired after one second | Allow five seconds for the same strict acquisition; retain unique-selector, connected-node, original-markup and post-capture identity checks |
| A sibling's own crop failed at the native screenshot deadline | Bound padded-crop bounding, scroll, hover and locator-screenshot operations at five seconds; keep occurrence ownership and ambiguity rejection |
| All crop I/O could fail while terminal metadata retained a positive visibility reason and usable=true | Mark unsuccessful crops unavailable and unusable, preserve each actual exception in structured capture_failures, and expose concise first-line reasons to the UI/PDF |
| The frontend assertion could run while the real API-backed audit was still loading | Wait for its exact consumed findings request to finish and for the loading heading to disappear; retain original location/image assertions and verify actual image loading |
| An intermittent small-link failure omitted its capture metadata | Add metadata as assertion context without changing the predicate; retain the original failure and the isolated non-reproduction as separate evidence |

The [old-code regression](../output/evidence-ui-2026-12-18/crop-regression-v6-red/receipt.json)
records one expected **failed test** with the original metadata defect. The
[repaired regression](../output/evidence-ui-2026-12-18/crop-regression-v6-green/receipt.json)
records one actual passed test. Both reconcile the exact node, JUnit, phase and
read-only database guards. This narrow demonstration is separate from full-suite
acceptance; native deadlines are per operation, not a five-second total scan
deadline.

Current update (2026-12-19): each recorded occurrence keeps its own evidence,
WCAG requirement, observed barrier, supported repair guidance and verification
steps. Screenshots, CSS-pixel locations and exact repair values are included
only where recorded and qualified; unavailable captures or measurements remain
explicit. The [current source freeze](../output/evidence-ui-2026-12-18/source-freeze-v9.json)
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

**Current automated validation: PASS.** The complete current v9 suite recorded **1,440 passed, 0 failed, 0 errors and 7 historical optional-artifact skips** across 1,447 collected/finished/JUnit cases. Counts are derived from actual shard events/JUnit and match the independent review.

All eight exact selections passed within the complete current v9 suite: ui-build-v3 9/9, api-qualification 50/50, precise-colour 73/73, report-presentation 17/17, aaa-privacy 33/33, review-verdict-integrity 30/30, v5-regression-contracts 11/11, capture-diagnostics 22/22. Scopes overlap and are not summed.

The fresh controlled pipeline and automatic PDF/UI checks passed. Assistant visual inspection of saved images covered 27 actual PDF pages and 15 UI captures. The receipt reviewer_kind is model and human_review_performed is false. This inspection is separate from the tool's Ollama vision path, which remains unverified after two bounded timeouts.

Fresh standalone benchmarks passed 9/9 detection and 11/11 pipeline assertions on current9. These controlled fixtures do not establish production accuracy or performance gains.

Final acceptance is recorded separately by the pinned read-only collector after publication of these documents. Automated results do not establish complete WCAG or PDF conformance.

The preserved [v5 suite review](../output/evidence-ui-2026-12-18/full-suite-final-v5.review.json)
is **FAIL**: 1,435 passed, four failed, zero errors and seven optional-artifact
skips across 1,446 cases. Its PDF/UI proof is historical. The retained v8
standalone run is also **FAIL** (detection9/9, pipeline10/11) because canonical
string page IDs were compared directly with integer execution IDs. Neither
failed run is relabelled as a pass. The original small-link capture failure was not reproduced in its unchanged
isolated check; its historical cause remains unresolved. Original evaluation
inputs and the current default database are checked against actual retained byte backups; the disclosed
earlier database-initialization incident is not reversed or concealed.


## Current v9 verification - 2026-12-19

All eight exact selections passed within the complete current v9 suite: ui-build-v3 9/9, api-qualification 50/50, precise-colour 73/73, report-presentation 17/17, aaa-privacy 33/33, review-verdict-integrity 30/30, v5-regression-contracts 11/11, capture-diagnostics 22/22. Scopes overlap and are not summed.

| Exact reviewed scope | Passed within complete v9 suite | Current execution evidence |
| --- | ---: | --- |
| UI/build | 9 | Complete current v9 suite |
| API/action guide/occurrence | 50 | Complete current v9 suite |
| Precise colour | 73 | Complete current v9 suite |
| Report presentation | 17 | Complete current v9 suite |
| AAA/privacy | 33 | Complete current v9 suite |
| Review/verdict integrity | 30 | Complete current v9 suite |
| Regression contracts | 11 | Complete current v9 suite |
| Capture/identity/privacy diagnostics | 22 | Complete current v9 suite |

All eight exact selections are checked within `full-suite-final-v9/`: fresh
collection, one shard assignment, one live start, successful setup/call/teardown
and the matching successful JUnit case for every selected node. Scopes overlap;
their counts are not added. The complete suite and independent review reconciled every collected case
and the exact seven historical skip identities and reasons. No additional skips are automatically accepted.

Historical v6 focused PASS receipts remain unchanged as history. They are not
reused as current v9 acceptance evidence. There is no old-source compatibility
exception. UI acceptance binds the actual stable TypeScript/Vite build and the
entire current v9 source/assets inventory before and after.

Completed final evidence is retained in `pipeline-proof-v9/`, `ui-final-v9/`,
`visual-review-v9.json`, `pdf-quality-precheck-v9.json`,
`fresh-pdf-regression-input-v9.json`, `standalone-benchmarks-v9/`,
`full-suite-final-v9/` and `full-suite-final-v9.review.json`. Actual completed outcomes follow. The fresh controlled pipeline and automatic PDF/UI checks passed. Assistant visual inspection of saved images covered 27 actual PDF pages and 15 UI captures. The receipt reviewer_kind is model and human_review_performed is false. This inspection is separate from the tool's Ollama vision path, which remains unverified after two bounded timeouts. Fresh standalone benchmarks passed 9/9 detection and 11/11 pipeline assertions on current9. These controlled fixtures do not establish production accuracy or performance gains.
The complete current v9 suite recorded **1,440 passed, 0 failed, 0 errors and 7 historical optional-artifact skips** across 1,447 collected/finished/JUnit cases. Counts are derived from actual shard events/JUnit and match the independent review. The [independent current suite review](../output/evidence-ui-2026-12-18/full-suite-final-v9.review.json) is PASS.
| Skipped test | Recorded reason |
| --- | --- |
| `tests.test_element_rubric_and_unique_selectors::test_unique_selector_generation_resolves_to_exactly_one_element` | Scan 84 HTML page not found |
| `tests.test_journey_scope::test_arvesta_scan_acceptance` | Scan 278 not found in data/a11y_audit.db |
| `tests.test_pdf_shrink::test_scan_53_pdf_has_fewer_than_150_pages` | Scan 53 not found in data/a11y_audit.db |
| `tests.test_reference_audit::test_load_reference_audit_neo_group` | Optional Neo Group reference register is unavailable: no matching data/reference_audit_*.json artifact |
| `tests.test_reference_audit::test_reference_audit_rendered_in_html` | Optional Neo Group reference register is unavailable: no matching data/reference_audit_*.json artifact |
| `tests.test_remediation_acceptance::test_regression_scan7_canonical_metrics_and_report_reconciliation` | Optional historical Scan #7 is absent from data/a11y_audit.db |
| `tests.test_rule_remediation_templates::test_playwright_validation_of_the_six_scan84_fixes` | Scan 84 HTML page not found |

The reviewed disabled `acceptance-inputs-v9-suite-scopes.json` keeps false
readiness. A separate final manifest may be materialized only after the actual
proofs and five final documents pass every read-only acceptance gate. The
separate final acceptance receipt is still required. Final acceptance is recorded separately after final documentation publication; no conformance claim is made.


## Retained validation history

The first actual Chromium pipeline generated a diagnostic PDF, but its acceptance
gate found that enhanced AAA contrast lacked rendered repair qualification. Actual
UI inspection also exposed stale per-occurrence API details and incomplete target
screenshot associations. These defects were corrected before the later freezes
and fresh proofs. Failed receipts
remain under `output/evidence-ui-2026-12-18/pipeline-proof/` and are not acceptance.

The second proof passed the automatic gates, but actual visual review rejected
two presentation paths: a single-location PDF card omitted its detailed shared
guide steps, and one UI card used older grouped identity while its drawer showed
the correct occurrence. The partial visual rejection is retained in
`output/evidence-ui-2026-12-18/visual-review-v2-diagnostic.json`. A third source
freeze and proof validated those automatic gates, but further comparison found
two related-criterion failures being cleared in the dashboard without any saved
decision. Its PDF also lacked a related-target reference and printed generic
legacy focus-ring code after the qualified guide withheld it. The fourth
verification cycle covers these corrections; earlier proofs are not final
acceptance.

The first v3 UI capture attempt exceeded its 30-second wait for the actual cold
findings response (39.344 seconds); no UI PASS was claimed. The helper now uses
a bounded 60-second wait and binds the responses actually consumed by the SPA.
The failed report17 batch (16 passed, one failed) exposed the missing-guide
fallback exception and remains preserved separately from its corrected retry.

The first v4 UI harness attempt received the response within its bound, but
Chromium's inspector cache evicted the large response body before it could be
read. It produced no captures and no accepted UI result; its
[failure receipt](../output/evidence-ui-2026-12-18/ui-final-v4/failure-receipt.json)
is retained. The output-only retry transferred the exact route's response bytes
once and verified their SHA in the actual browser. The successful run used the
same frozen product and proof database; the
[binding update](../output/evidence-ui-2026-12-18/ui-binding-update-v4.json)
records the preserved attempt and new receipt.

An apparent missing-glyph observation in PDF previews was investigated and
retracted: the original and fresh isolated PNGs were byte-identical, and an
independent PDF engine showed the complete text. No PDF corruption or print-layout
repair is claimed. The output-only review helper additionally renders each final
page in an isolated process; this does not alter the delivered PDF.

## V4 suite and test-contract correction history

The complete v4 suite finished 1,446 cases: 1,431 passed, 8 failed, 0 errors and 7
optional-artifact skips. Its [independent FAIL review](../output/evidence-ui-2026-12-18/full-suite-final-v4.review.json)
passed every source/protection/accounting/JUnit/PDF/Ruff safety gate; runner-pass
and no-failure gates remained false. None of those failures was relabelled PASS.

Five reviewed test-only corrections retain the intended protections: sample raw
contrast pixels in RAM and assert actual PNG/hash/target association with no
persistence; compare numeric contrast rather than cosmetic decimals; explicitly
bind report images to their own occurrence and decode exact original bytes;
check semantic AI/colour state without searching opaque PNG base64 or old prose;
and stub the added capture hook in detector-only resume fixtures. No product
code, frontend asset, evaluation label or generic runner/plugin changed for v5.

The original [application byte-pin failure](../output/evidence-ui-2026-12-18/reviewed-test-contracts-v5-applied/application-receipt.json)
is retained. Root proved newline-only differences and restored exact reviewed
bytes, preserving original files and a
[resolution receipt](../output/evidence-ui-2026-12-18/reviewed-test-contracts-v5-newline-resolution/resolution-receipt.json).
The first [focused attempt](../output/evidence-ui-2026-12-18/regression-contracts-v5/validation-receipt.json)
stopped at lint and ran zero tests. Formatting-only threshold revision2 then
passed all 11 actual corrective cases and 66 independent reconciliation gates.

The v4 fixed quality PDF was preserved before its one exact-file removal;
[rotation provenance](../output/evidence-ui-2026-12-18/quality-input-rotation-v4/rotation-complete.json)
keeps reversible bytes. Fresh v5 input was subsequently created exclusively,
before the new suite. The old v4 27-page/15-capture model visual PASS and all
earlier failed/superseded receipts remain history, not final v5 acceptance.

