# Audit tool issue and fix log

This log records defects found while making the audit tool reliable and
unattended. It describes changes to the tool, not repairs to client websites.
Run-specific finding inventories are exported separately under
`<output-dir>/logs/scan_<id>/`.

## Changes in this update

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
