# WCAG 2.2 AA Automated Pre-Audit Tool

A command-line tool and local audit engine that evaluates websites against **WCAG 2.2 Level A & AA** and produces a polished PDF/HTML report, Jira-ready CSV export, and stable JSON finding inventory.

Designed to run **100% locally** on a laptop without external cloud dependencies.

> **Legal & Standards Notice:** This tool produces automated pre-audit findings to accelerate engineering remediation and guide human auditor review. It does not certify IAAP or WCAG legal conformance. IAAP certifies professionals, not websites.

---

## Features

- **Standard WCAG 2.2 Level A & AA Coverage**: Automated & heuristic checks covering 55 success criteria (including 2.5.8 Target Size with 24px circle rule, 2.4.11 Focus Not Obscured, 1.3.4 Orientation, 2.4.3 Focus Order, 1.3.2 Meaningful Sequence, and 1.3.3 Sensory Characteristics).
- **Server-Side PDF Auditing**: Automatic extraction and evaluation of linked and embedded PDF documents (tagged PDF, XMP title, document language, OCR/image-only check, bookmarks, and accessibility permissions).
- **Executive Summary & Confidence Box**: Reconciled accounting derived strictly from findings and the 55-criterion matrix, reporting discovered vs sampled coverage, opaque renders, untested criteria, and AI status.
- **Deduplicated Manual Review Queue**: Replaces boilerplate checklists with a risk-sorted review queue showing the exact reason why the tool could not decide.
- **Remediation & Jira Export**: Scoped, non-placeholder code fixes and an export CSV ready for Jira issue import (`id, criterion, priority, URL(sanitized), selector, fix, verification`).
- **Stable Finding IDs & Scan Diffing**: Stable finding IDs (`A11Y-...`) calculated from `sha1(rule_id + normalized_selector + sanitized_url_path + criterion)` that persist across re-scans.
- **Privacy & Security**: Automated URL redaction stripping query strings, access tokens, and AWS signatures. Input field blurring in screenshots. SSRF prevention and authorized domain whitelist.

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
