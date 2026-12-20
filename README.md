# WCAG 2.2 AA / AAA Automated Pre-Audit Tool

A local audit engine with a command line and browser dashboard. Select **WCAG 2.2 AA (55 criteria)** or **AAA (86 criteria)** and generate a readable PDF/HTML report, Jira-ready CSV and a structured JSON inventory. Automated checks cover parts of these criteria; the inventory does not imply complete automated detection.

Designed to run **100% locally** on a laptop without external cloud dependencies.

## Current verification · 20 December 2026

The application now retains per-target evidence, avoids inferred image names,
and distinguishes a saved export from the completion of a new scan. The frontend
build, nine detection checks and eleven pipeline checks passed. The first full
test run was interrupted. Three report cases were corrected to require a
scope disclosure and test escaping on markup that survives report regeneration.
The earlier v15 and v16 results are historical.

See the [verification record](docs/LIVE_WEBSITE_REVIEW_2026-12-19.md) and
[issue log](ISSUE_FIX_LOG.md) for run limits and remaining manual work.

Historical v9 update (2026-12-19): each recorded occurrence keeps its own evidence,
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


Previous update validation (2026-12-18): **1,239 passed, eight unavailable-artifact checks
skipped, zero failures/errors** across all 1,247 collected cases; Ruff passed.
The [previous engineering record](docs/AAA_UI_REPORT_UPDATE_2026-12-17.md)
includes the GitHub fast-forward to `f7124a6`, reviewed sample PDF, frontend evidence,
partial automation limits and the diagnostic database-initialization incident.

Start the refreshed dashboard from the repository folder:

```powershell
pip install -e ".[dev,web]"
playwright install chromium
python -m uvicorn api.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/`. Create a first scan or choose an existing scan.
Select AA or AAA before starting. For a new public site, check **I have permission
to scan this website** to approve it for this run. You can leave the scan page,
review past reports and return to **New scan & compare**. Reloading the browser
reconnects to the running scan. Keep the dashboard server running until it finishes.

The dashboard automatically sizes local checks for the available CPU, memory
and number of pages awaiting inspection. It can check up to five loaded pages
at once. By default, at most two pages load simultaneously and navigation
starts are spaced by one second. The scanner still covers all eligible pages.

For a single page, independent fix previews can run in parallel on local
snapshots. Checks that change focus, scrolling or layout run in sequence on
the live page. The CLI still accepts `--parallel-pages` for a fixed limit.

Compiled assets are included in this checkout. After UI edits, run `npm ci` and
`npm run build` inside `frontend` using Node.js 22 or newer.

For an AAA command-line scan:

```powershell
python -m tool scan https://example.com/ --wcag-level AAA --no-ai
```

The default report groups findings by Level A, AA and AAA. Affected criteria
explain the requirement, location, observed barrier, repair and verification.
A compact appendix retains all selected criteria; detailed evidence remains
in HTML and JSON. Passing a temporary preview does not modify the website or
resolve its finding.

PDF parsing uses bounded temporary downloads with cleanup. Supported viewer
links, extensionless attachments and signed URLs are handled. Passwords,
corruption and extraction errors are explicit; OCR is not performed. The live
check on 2026-12-17 read all four Neo sample PDFs using the authorized `www` fallback
(apex URLs returned 404). This establishes retrieval, not accessibility.
Validation counts and external-link observations below are historical snapshots.

The November remediation history is retained in
[the separate issue/fix log](ISSUE_FIX_LOG.md). It covers error-page accounting,
conservative visual measurements and fix selectors, shared media/form inventories,
report reconciliation, content-based journeys and bounded optional AI. The original
November instruction attachment and standalone dossier are absent from this
checkout; use the [current project guide](PROJECT_GUIDE.md) for operation.

`--config config/neo_preaudit.yaml` loads the explicit Neo document-host/model
profile. Its apex regulatory PDF links returned HTTP 404 in November; the December
reading result is recorded above. Transport failures remain NOT_TESTED coverage gaps.
The profile does not expand HTML crawl
authorization. AI remains opt-in; `ai_enabled_rules` chooses eligible rules,
`ai_wall_budget_fraction` defaults to 0.2 of preceding deterministic runtime,
and `ai_budget_seconds` supplies an absolute cap. Set the fraction to `null`
explicitly when a bounded local-model test needs an independent absolute budget.

Historical remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

The detection investigation requested in `iaap_audit_master_engineering_prompt (1).md`
is recorded in [the earlier engineering dossier](docs/DETECTION_ENGINEERING_2026-11-12.md).
It records reproduced defects, report schema changes, controlled benchmarks and
acceptance evidence. Validation statements for the earlier upgrade below are dated history.

Earlier detection-delivery validation (2026-11-13): **966 passed, 8 optional-artifact skips, zero failures**. Controlled fixtures retained 27/27 unnamed-button targets and both contrast targets; 9/9 detection and 11/11 pipeline checks passed. See that dated dossier for its evidence and limits.

The accuracy upgrade requested in `README_New.md` is documented in
[`docs/ACCURACY_UPGRADE_2026-11-11.md`](docs/ACCURACY_UPGRADE_2026-11-11.md).
That document records the assessment, implementation, measured validation,
Scan #294 comparison limits, and release limitations. The separate
[`ISSUE_FIX_LOG.md`](ISSUE_FIX_LOG.md) records tool defects and repairs.

Earlier accuracy-upgrade validation (historical snapshot, 2026-11-12): **877 tests passed, 8 optional-artifact tests skipped**;
lint, dependency, compilation and W3C source checks passed. Fresh no-AI and
ten-page Ollama-assisted runs completed. See the
[latest validation report](output/engineering-upgrade-2026-11-11/live-neo-release/report.pdf)
and dossier for measured results and controlled-pilot limitations.

> **Legal & Standards Notice:** This report is an automated pre-audit. It is not a WCAG 2.2 conformance claim and does not replace an evaluation by a qualified accessibility professional (e.g. IAAP CPACC/WAS certified auditor).

---

## Features

Finding, remediation and verification are separate states. Generating a fix or
passing a temporary browser preview cannot resolve a source finding. Actual
resolution requires a recorded implementation reference and a fresh matching
successful scan. HTML, PDF, JSON and issue logs share these canonical states.

Image inventories account for every enumerated DOM image/background as
`CAPTURED`, `FAILED`, `NOT_APPLICABLE`, `SKIPPED`, `TIMEOUT` or `UNSUPPORTED`.
The URL ledger distinguishes inspection, skips, failures, redirects, blocked
targets and duplicates. Downloading a PDF does not establish that it was parsed
or that accessibility checks completed.

- **Selectable WCAG 2.2 AA / AAA inventory**: 55 or 86 criteria, with measured checks, contextual review and explicit untested criteria. AAA adds enhanced contrast, 44px target measurement, link-purpose review and stricter refresh probes.
- **Server-Side PDF Auditing**: Automatic extraction and evaluation of linked and embedded PDF documents (tagged PDF, document Info/Title, document language, text-extraction/image-only checks, bookmarks, and accessibility permissions).
- **Readable reports**: Findings grouped by level and criterion, showing the requirement, location, observation, fix and verification. The compact coverage appendix and JSON preserve complete accounting for the selected target.
- **Deduplicated Manual Review Queue**: Replaces boilerplate checklists with a risk-sorted review queue showing the exact reason why the tool could not decide.
- **Remediation & Jira Export**: Source-preserving suggestions when the recorded evidence supports a complete change, and explicit manual guidance when it does not. Jira CSV fields include `id, criterion, priority, URL(sanitized), selector, fix, verification`.
- **Stable Finding IDs & Scan Diffing**: Finding IDs (`A11Y-...`) retain compatible root-cause identity across scans, with exact occurrence evidence and query-distinct resource identity stored separately from redacted URLs.
- **Privacy & Security**: URL and credential redaction, input masking, authorized-domain checks and bounded document downloads. Browser traffic is not a hostile-target network sandbox; see the accuracy dossier's network and privacy limitations before deployment.

---

## Quickstart

### 1. Environment Setup

```powershell
# Clone or navigate to the repository
cd "G:\Larry\IAAP-audit"

# Create and activate virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Install dependencies in editable mode
pip install -e ".[dev]"

# Install Playwright browser binaries
playwright install chromium
```

### 2. Optional Local AI Setup (Ollama)

Contextual AI checks (alt text refinement, decorative image classification) run sequentially through local Ollama models to fit within 8 GB VRAM:

```powershell
# Install and start Ollama (http://localhost:11434)
# Pull recommended text model
ollama pull qwen2.5:7b

# (Optional) Pull vision model for image context inspection
ollama pull qwen2.5vl:7b
```

Set `model` and `vision_model` in `config/default.yaml` to exact installed Ollama
tags. Preflight reports missing models without downloading or substituting them.
The accuracy dossier records the local models actually tested and their limits.
Deterministic scans work without Ollama.

---

## CLI Usage

Run directly via `python -m tool` or `a11y-audit`:

### Scan from a starting URL

By default the scanner follows links and sitemap entries until it has checked
every discoverable page in the authorized scope. There is no default page count,
link depth or template sampling limit. A page with no discoverable link or
sitemap entry can be supplied as another starting URL.

For sites with a narrower authorization or endlessly generated URLs, set
`max_pages_per_site` or `max_depth` in the scan configuration before starting.
The dashboard and CLI honor these settings. A depth of zero checks only the
supplied URLs.

Scans run without confirmation prompts by default. The tool derives the journey
scope automatically, or uses the file supplied with `--scope`. Use `--interactive`
only when you want to confirm the draft scope in a terminal.

```powershell
# Deterministic scan (AI disabled, default)
python -m tool scan https://example.com --no-ai

# Scan with local AI contextual checks enabled
python -m tool scan https://example.com --ai
```

### Scan Multiple URLs from a File

```powershell
# urls.txt with one authorized domain URL per line
python -m tool scan urls.txt --no-ai --output-dir output --report output/report.pdf
```

Only scan sites you have permission to audit. For one run, pass `--authorize-target`
to approve the public hosts in the URL or file you supply, including their
`www` aliases. For example, use `python -m tool scan https://example.com/ --authorize-target --no-ai`.
This leaves `config/authorized_domains.txt` unchanged. Sites already listed there
can run without the flag.

Empty URL files and unauthorized targets return a nonzero
exit code. Domain authorization and SSRF checks remain active in unattended mode.
Uncertain checks are recorded for follow-up without stopping for operator input.

For an unattended run with a PDF and companion reports:

```powershell
python -m tool scan urls.txt --non-interactive --no-ai `
  --output-dir output\audit --report output\audit\report.pdf
```

The tool generates fix recommendations automatically. Browser verification tests
candidates in isolated captured-page previews; it does not change a target
website. A failed or unavailable check remains unresolved rather than becoming a
successful repair. Re-scan verification requires an observed successful check on
the same page and rule.

### Compare Scans (Diff Command)

Compare two consecutive scans by stable finding ID to track regressions and resolved issues:

```powershell
python -m tool diff output/scan_A.json output/scan_B.json
```

---

## Output Artifacts

Every completed scan writes a separate issue and fix inventory under
`<output-dir>/logs/scan_<id>/`:

- `issues_and_fixes.json`: detected findings, affected URLs, proposed fixes,
  preview verification, and unresolved check counts.
- `issues_and_fixes.csv`: the same finding inventory and check-count summaries.

These files are generated even without `--report` and remain available with
`--clean`. The tool's own defects, changes, and validation results are tracked in
[`ISSUE_FIX_LOG.md`](ISSUE_FIX_LOG.md).

When `--report` is provided, the scan also produces:

1. `report.pdf`: Readable summary and criterion cards separating requirements, affected targets, observations, repairs and verification, followed by review tasks and a compact coverage appendix.
2. `report.html`: Standalone accessible HTML report.
3. `report.json`: Canonical JSON export containing stable finding IDs and accounting data.
4. `jira_export.csv`: CSV export formatted for direct Jira import (`id, criterion, priority, URL(sanitized), selector, fix, verification`).

---

## Running Tests

Run the full pytest suite or targeted check modules:

```powershell
# Run lint and the complete test suite; returns nonzero if either fails
python scripts/check_project.py

# Run entire test suite
pytest

# Run deterministic coverage expansion tests
pytest tests/test_deterministic_coverage_expansion.py

# Run report invariants & accounting tests
pytest tests/test_report_invariants.py

# Run linter
ruff check
```
