# WCAG 2.2 AA Automated Pre-Audit Tool

A command-line tool and local audit engine that evaluates websites against **WCAG 2.2 Level A & AA** and produces a polished PDF/HTML report, Jira-ready CSV export, and stable JSON finding inventory.

Designed to run **100% locally** on a laptop without external cloud dependencies.

The current remediation request, `PREAUDIT_TOOL_CHANGES.md`, is tracked in
[the pre-audit remediation report](docs/PREAUDIT_REMEDIATION_2026-11-15.md) and
[the separate issue/fix log](ISSUE_FIX_LOG.md). It covers error-page accounting,
conservative visual measurements and fix selectors, shared media/form inventories,
report reconciliation, content-based journeys and bounded optional AI.

`--config config/neo_preaudit.yaml` loads the explicit Neo document-host/model
profile. Its published regulatory PDF links currently return HTTP 404; transport
failures remain NOT_TESTED coverage gaps. The profile does not expand HTML crawl
authorization. AI remains opt-in; `ai_enabled_rules` chooses eligible rules,
`ai_wall_budget_fraction` defaults to 0.2 of preceding deterministic runtime,
and `ai_budget_seconds` supplies an absolute cap. Set the fraction to `null`
explicitly when a bounded local-model test needs an independent absolute budget.

Current remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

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

- **Standard WCAG 2.2 Level A & AA Coverage**: Automated & heuristic checks covering 55 success criteria (including 2.5.8 Target Size with 24px circle rule, 2.4.11 Focus Not Obscured, 1.3.4 Orientation, 2.4.3 Focus Order, 1.3.2 Meaningful Sequence, and 1.3.3 Sensory Characteristics).
- **Server-Side PDF Auditing**: Automatic extraction and evaluation of linked and embedded PDF documents (tagged PDF, XMP title, document language, OCR/image-only check, bookmarks, and accessibility permissions).
- **Executive Summary & Confidence Box**: Reconciled accounting derived strictly from findings and the 55-criterion matrix, reporting discovered vs sampled coverage, opaque renders, untested criteria, and AI status.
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

### Scan a Single URL

Scans run without confirmation prompts by default. The tool derives the journey
scope automatically, or uses the file supplied with `--scope`. Use `--interactive`
only when you want to confirm the draft scope in a terminal.

```powershell
# Deterministic scan (AI disabled, default)
python -m tool scan https://example.com --no-ai --max-pages 5

# Scan with local AI contextual checks enabled
python -m tool scan https://example.com --ai --max-pages 5
```

### Scan Multiple URLs from a File

```powershell
# urls.txt with one authorized domain URL per line
python -m tool scan urls.txt --no-ai --output-dir output --report output/report.pdf
```

> **Domain Authorization:** Target domains must be authorized in `config/authorized_domains.txt` before scanning.

Empty URL files, unauthorized targets, and invalid page limits return a nonzero
exit code. Domain authorization and SSRF checks remain active in unattended mode.
Uncertain checks are recorded for follow-up without stopping for operator input.

For an unattended run with a PDF and companion reports:

```powershell
python -m tool scan urls.txt --non-interactive --no-ai `
  --max-pages 5 --output-dir output\audit --report output\audit\report.pdf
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
1. `report.pdf`: Polished executive PDF report with cover, metrics, findings, manual review queue, and coverage matrix.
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
