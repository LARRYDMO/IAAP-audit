# WCAG AAA, frontend and report update — 2026-12-17

The requested GitHub update completed as a fast-forward from `5fb10e3` to
`f7124a6ddba3e9fc2d158e555aa8a0e4ac6d3620`. The pulled source archive and hashes
of protected audit/evaluation files are retained in
`output/aaa-ui-report-2026-12-17/baseline.json`. This delivery is a working-tree
update; no commit, push or deployment was requested.

## Operation

From the repository, install `pip install -e ".[dev,web]"`, install Chromium
with `playwright install chromium`, then run
`python -m uvicorn api.main:app --host 127.0.0.1 --port 8000`.
Use `http://127.0.0.1:8000/` for the refreshed interface. The older `/workbench`
endpoint remains available for existing integrations. Local Word export and
web/test dependencies are now declared. No cloud service is required.

The scan launcher and `--wcag-level AA|AAA` choose the execution target. AA
remains the default with 55 criteria. AAA includes those criteria plus 31
additional criteria, for 86 total. The original AA inventory was preserved.
Both sets were compared against the official
[WCAG 2.2 Recommendation](https://www.w3.org/TR/WCAG22/): IDs, titles, levels and
source anchors match; obsolete 4.1.1 is excluded. Verification receipts are
`w3c-aa.txt` and `w3c-aaa.txt` in the update output directory.

AAA runs enable enhanced contrast, consistent link-purpose and no-exception
refresh axe checks. Rendered probes measure 44px targets and flag ambiguous
link-only names. Exceptions and contextual judgments remain review items.
Criteria lacking valid evaluation remain NOT_TESTED. The criterion inventory
is not a claim of exhaustive automated detection or website conformance.

## Frontend and reports

The local React interface uses a responsive restrained layout, first-run
launcher, clear error/retry/loading states and guarded selected-scan data.
The criterion table filters by level and preserves distinct untested,
inapplicable, review and failure states. The finding drawer separates the
WCAG requirement, recorded location, observation, repair and verification.
Keyboard focus returns to the invoking control; single-key review shortcuts
now require a modifier. Review records are created only by explicit actions.

Default HTML and PDF reports group actionable findings by A/AA/AAA. Each full
root-cause card appears once. They state the requirement, actual affected
pages/targets, observation, detailed repair guidance and verification steps.
The compact coverage appendix retains every selected criterion. HTML keeps
expandable evidence; JSON preserves the canonical complete inventory.
`render_report_html(..., report_detail="technical")` retains the detailed
technical layout for existing engineering consumers.

The [controlled AAA sample report](../output/aaa-ui-report-2026-12-17/aaa-proof-action-cards/release-report-final-v2/report.pdf)
shows the final layout against known local fixtures. All 15 pages were rendered
and visually inspected by Codex; this is not a recorded human audit decision.
Its original scan timestamp, evidence images and database remain unchanged.

Evidence qualifications and inference errors remain visible. A suggested
repair or successful temporary preview does not modify a website or resolve
a source finding. Reviewed-out findings cannot reappear from stale report
presentation data. AAA fixes preserve the recorded 7:1 / 4.5:1 contrast targets.
Recorded review tasks remain visible even without an actionable criterion card.
Grouped tasks retain bounded per-target measurements and required conditions;
unknown selectors use labeled source excerpts rather than guessed CSS. New AAA
review records persist the actual observed selectors. Focus guidance distinguishes
SC 2.4.7 visibility from separate SC 2.4.13 checks for an AAA target.
Findings outside configured journeys retain their recorded classification; a
scope disclosure explains their inclusion in issue and criterion totals.
Word/VPAT exports retain the optional AAA table without inventing AAA
regulatory clause mappings. HTML export escapes observed and branding text.

## PDF reading

The reader handles explicit viewer file links, a bounded simple HTML wrapper,
typed/download links, extensionless attachments, and object/embed elements.
Published download endpoints and signed query parameters are preserved.
Transport remains bounded and validates redirect hosts/IPs. The browser
fallback uses cookie-aware streaming rather than buffering an unlimited body.

PDF parsing uses a temporary local file with cleanup on success and failure.
Password-required, corrupt and failed/partial text extraction states are
explicit. Failed extraction is not called image-only. Download, parse, text
extraction and accessibility outcomes remain separate. OCR is not performed;
complex viewers, inaccessible encryption and external HTTP failures remain
explicit limitations.

The byte cap and network timeouts do not provide a separate CPU, decompressed-size
or page-count limit for PDF parsing. A slow-drip response can also exceed the
nominal download deadline during an individual socket read. These existing
resource-isolation limits remain; the temporary-file changes do not establish
a strict total parser wall-time guarantee.

Current live evidence: the W3C reading-order sample was read successfully.
All four configured Neo sample PDFs were also read: 9 pages, 13,460 extracted
characters and 2,070 words. Their apex requests returned HTTP 404; the
explicitly authorized `www` fallback succeeded. Every temporary-file cleanup
was confirmed. This is document-reading evidence, not an accessibility PASS.
Receipts and exact source hashes are in the `pdf` subdirectory.

Pulled-source regressions were also repaired: redacted URLs no longer inflate
query-distinct page-reference counts; image-purpose tasks preserve each page's
evidence and semantic context. Identical provider inputs can share a cached
inference, while different headings/context require separate evaluation. Cache
lookup still works after the inference budget expires. Unchanged existing
regressions and new semantic-context controls verify these boundaries.

The live local Gemma vision probe reached its bounded deadline: two attempts
timed out, no schema-valid response or successful cache entry was produced,
and evidence remained explicitly `needs_human` with an AI error. This proves
failure accounting, not successful live vision classification. Successful
provider-cache behavior is covered by controlled tests; it remains unverified
with this installed model inside the 120-second live budget. A model unload was
attempted afterward; the receipt does not confirm its success. See
`pdf/live-image-context/receipt.json`.

## Verification and preservation

Controlled scans use isolated databases. Synthetic localhost fixtures require
test-process-only authorization/classification allowances, recorded in their
receipts; production SSRF and content hygiene policies are unchanged. Protected
evaluation labels match the original hashes. The November validation counts in
older guides describe their original snapshots.

The first frozen diagnostic run completed all 1,236 cases: 1,207 passed,
21 failed, eight skipped and zero errors. Its failure receipt is preserved,
including a failed original-database protection gate. A mocked CLI scan used
a temporary profile without a database path; the real post-scan priority display
then called `init_db` on the default database. Its write follows the test profile
timestamp. The pulled schema adds two empty tables and indexes, and the four
existing November scans remain present.

The original baseline records a database hash but contains no byte backup;
searches found no matching original copy. Exact byte restoration and a complete
before/after row-value comparison are therefore unavailable. This limitation is
recorded in `database-drift/analysis.json`; the original baseline and failed
receipt are unchanged. Subsequent protection uses the separately named
`post-diagnostic-protection.json`, with the original evaluation-file hashes.
This is protection of the observed post-diagnostic state, not a claim that the
original database was unchanged.

The CLI display now opens the completed database read-only. Mocked scan fixtures
use explicit temporary databases; 14 focused CLI cases include byte/schema
preservation and missing-file/no-creation regressions. The corrected full-suite
runner also forces access to the default historical database into read-only mode
and records the accessing test. Temporary test databases remain writable.

The December 17 repeat was interrupted before producing a final receipt. It
remains incomplete evidence; its partial passes are not a completed acceptance.
Work resumed on December 18 with the protected hashes intact. Final acceptance
requires a fresh complete run against the final source snapshot.

Recovery found 693 completed cases and three interrupted cases, with no final
JUnit or acceptance receipt. One generated language-test HTML file remained in
the source tree; every pre-existing source file still matched the snapshot.
The generated file was preserved under `interruption-recovery`, and the two
dynamic language cases now use temporary directories and an isolated server.
The audit engine, final PDF generator and frontend assets were unchanged.

### Final acceptance — 2026-12-18

The fresh complete run finished at 13:26 UTC: **1,239 passed, eight skipped,
zero failures and zero errors**. All 1,247 collected identities match completed
tests and JUnit exactly across 120 modules. All three shards returned zero;
Ruff passed. Source, runner, the protection receipt and its protected files
were unchanged throughout the complete run. This preservation gate uses the
disclosed post-diagnostic database state; original database preservation
remains unverified.

| Verification | Recorded result |
| --- | --- |
| Complete suite and lint | 1,239 passed / eight skipped / zero failures or errors; Ruff passed |
| Frontend | Build passed; three real browser cases and six reviewed desktop/mobile screenshots; current source and compiled assets match their receipts |
| Final readable PDF | All 15 pages rendered and visually reviewed by Codex; requirements, target evidence, repair and verification sections retained; source/evidence hashes match |
| PDF retrieval | W3C sample and all four Neo PDFs read on December 17 with temporary-file cleanup; this is reading evidence, not an accessibility PASS |
| AA / AAA inventory | 55 / 86 criteria verified against W3C IDs, titles, levels and anchors |
| Protection | Original evaluation hashes retained; all three historical database accesses enforced read-only; post-diagnostic database bytes unchanged |
| Live vision | Two bounded timeouts, zero schema-valid replies; successful installed-model vision inference remains unverified |

The eight skips cover missing Scan 84 HTML (two cases), Scans 278, 53 and 7,
the optional Neo reference register (two cases), and an optional fresh-scan PDF
artifact path. They are not exercised passes. The separately retained controlled
PDF proof is fully rendered and reviewed.

The [acceptance receipt](../output/aaa-ui-report-2026-12-17/acceptance-receipt.json)
reports `PASS_WITH_DISCLOSED_LIMITATIONS` with no failed gates. Its checks bind
the final suite, current source, PDF/frontend artifacts and protection evidence.
The [complete suite receipt](../output/aaa-ui-report-2026-12-17/full-suite-release-2026-12-18/receipt.json)
and [independent reconciliation / skip reasons](../output/aaa-ui-report-2026-12-17/full-suite-release-2026-12-18.review.json)
retain exact counts and hashes. The detached runner exited and its stderr was
empty. No project commit, push or deployment was performed.

Intermediate diagnostic failures and interrupted runs remain unchanged and are
not acceptance evidence. See the separate
[issue/fix log](../ISSUE_FIX_LOG.md) for identified defects and repairs.
