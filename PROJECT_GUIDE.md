# Accessibility Pre-Audit Tool: Project Guide

## Current remediation - 2026-11-15

Follow `PREAUDIT_TOOL_CHANGES.md` and the acceptance evidence in
[`docs/PREAUDIT_REMEDIATION_2026-11-15.md`](docs/PREAUDIT_REMEDIATION_2026-11-15.md).
Earlier delivery counts below describe their dated source snapshots. Preserve
historical audit/evaluation data and distinguish audit outcomes, execution state,
AI advisories, browser previews and verified source changes.

Current remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

Earlier detection/evidence changes and acceptance evidence are in
[`docs/DETECTION_ENGINEERING_2026-11-12.md`](docs/DETECTION_ENGINEERING_2026-11-12.md).
Read its schema/migration contract before comparing new and historical reports.

For the current accuracy architecture, lifecycle commands, configuration,
evidence inventories and validation results, read
[`docs/ACCURACY_UPGRADE_2026-11-11.md`](docs/ACCURACY_UPGRADE_2026-11-11.md).
The dated records distinguish automated evidence from checks requiring review.

This guide explains the project from first principles. It is intended for a
developer, tester, auditor, or stakeholder who has never seen the codebase.
It covers both the theory behind an accessibility pre-audit and the practical
steps required to install, run, understand, and extend this tool.

## 1. What the project does

The project is a locally run website accessibility pre-audit tool. Given one
authorized website URL or a text file containing authorized URLs, it:

1. discovers pages on the target website;
2. opens pages in a real Chromium browser;
3. runs automated accessibility checks;
4. captures evidence such as HTML, screenshots, and accessibility-tree data;
5. audits linked or embedded PDF documents when possible;
6. groups duplicate results into useful findings;
7. creates developer-oriented remediation suggestions; and
8. produces PDF, HTML, JSON, and Jira-ready CSV reports.

The result is an **automated pre-audit**, not a legal certification. Automated
software cannot reliably judge every accessibility requirement, especially
content meaning, task completion, keyboard usability in every state, and
whether an alternative is genuinely equivalent. The report therefore separates
automated outcomes from items requiring human review.

## 2. Accessibility theory in plain language

### 2.1 What accessibility means

An accessible website can be used by people with different:

- visual abilities, including people using screen magnification or screen
  readers;
- hearing abilities;
- motor abilities, including people who use only a keyboard or switch device;
- cognitive and learning needs; and
- combinations of these abilities.

Accessibility is not a single visual style. It is a combination of semantic
HTML, keyboard behavior, visual presentation, understandable content, robust
browser behavior, and equivalent alternatives.

### 2.2 WCAG and success criteria

WCAG 2.2 organizes accessibility requirements into four principles:

- **Perceivable:** information is available in forms users can perceive, such
  as text alternatives for images and sufficient color contrast.
- **Operable:** users can operate controls, navigate with a keyboard, and avoid
  focus traps or obstructed focus.
- **Understandable:** content, navigation, labels, and error messages are
  predictable and clear.
- **Robust:** content uses semantics and interfaces that assistive technology
  can interpret reliably.

Each principle contains guidelines and success criteria. A criterion such as
**1.1.1 Non-text Content** is a standard reference, while a local rule such as
`image-alt` is the implementation that checks part of that criterion.

This project evaluates WCAG 2.2 Level A and AA criteria in its configured
inventory. It deliberately does not report obsolete WCAG 4.1.1 Parsing.

### 2.3 Automated results are not the same as conformance

The tool uses these outcome states:

- **PASS:** the automated check found no issue in the tested condition;
- **FAIL:** the automated check found a likely accessibility defect;
- **NOT_APPLICABLE:** the tested feature was absent or the criterion did not
  apply to the observed content;
- **INCONCLUSIVE / NEEDS_REVIEW:** software found a signal but cannot safely
  decide without a human or an unavailable piece of evidence.

A PASS means only that the tested condition passed. It does not mean that the
whole site, page, or WCAG criterion is fully accessible.

## 3. System architecture

The main pipeline is:

```text
URL input
  -> authorization and SSRF checks
  -> same-domain discovery
  -> Playwright/Chromium page loading
  -> axe-core and deterministic checks
  -> evidence capture
  -> PDF document checks
  -> optional local AI contextual checks
  -> decision and deduplication
  -> scope/journey mapping
  -> remediation suggestions
  -> report generation
```

### 3.1 Important directories

| Location | Responsibility |
| --- | --- |
| `src/a11y_audit/cli.py` | Typer command-line entrypoint |
| `src/a11y_audit/config.py` | YAML and environment configuration |
| `src/a11y_audit/safety.py` | Authorized-domain and SSRF protections |
| `src/a11y_audit/crawler/` | Browser loading, discovery, and render-quality handling |
| `src/a11y_audit/checks/` | axe-core, semantic, keyboard, contrast, PDF, and WCAG checks |
| `src/a11y_audit/evidence/` | HTML, screenshot, accessibility-tree, and evidence packets |
| `src/a11y_audit/ai/` | Optional Ollama calls, schemas, triage, and confidence gating |
| `src/a11y_audit/decision/` | Status resolution, severity, fingerprints, and quality gates |
| `src/a11y_audit/scope.py` | Journey definitions and finding scope mapping |
| `src/a11y_audit/remediation/` | Framework detection and fix recommendations |
| `src/a11y_audit/report/` | Report context, exports, templates, and PDF generation |
| `src/a11y_audit/db/` | SQLite schema and repository operations |
| `tests/` | Unit, integration, regression, and report-invariant tests |
| `config/` | Authorized domains, WCAG inventory, rule mappings, and defaults |

### 3.2 Deterministic checks first

The tool follows a “facts from software, judgment from humans or AI” rule.
Checks that can be computed reliably are implemented in Python, JavaScript,
axe-core, or PDF parsing. Examples include:

- missing accessible names;
- missing or empty image alternatives;
- target size measurements;
- keyboard focus and trap behavior;
- focus obstruction by fixed overlays;
- color contrast measurements;
- page language and title presence;
- heading and list semantics; and
- PDF tags, title, language, figures, forms, and bookmarks.

Optional AI analysis is only for contextual cases that remain undecided after
deterministic pre-filtering. AI output is strict JSON validated by Pydantic.
Invalid output is retried once and then becomes INCONCLUSIVE. Confidence below
the configured threshold is not treated as a definitive result.

## 4. Safety and privacy model

The tool is designed for authorized, local pre-audits.

### 4.1 Domain authorization

Every target domain must be listed in
[`config/authorized_domains.txt`](config/authorized_domains.txt). This prevents
accidental scans of unrelated sites. Add one hostname per line, without
credentials.

### 4.2 SSRF protection

The safety layer blocks private, loopback, link-local, and cloud-metadata
addresses. Redirects and downloaded documents are checked against the allowed
domain policy.

### 4.3 Evidence privacy

Input values and editable text fields are redacted in screenshots by default.
URLs are sanitized in report-facing output so query strings, tokens, and
signatures are not unnecessarily exposed.

### 4.4 Untrusted page content

Page text is data, not instructions. It is delimited before being passed to a
local model. The AI layer must not execute page-provided commands or write
files outside the configured output directory.

## 5. Installation on Windows

### 5.1 Prerequisites

- Python 3.11 or newer;
- Git;
- a Chromium-capable Playwright installation; and
- optional Ollama for local AI analysis.

### 5.2 Create the environment

From PowerShell:

```powershell
cd "G:\Larry\IAAP-audit"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
playwright install chromium
```

The same dependency set is also declared in `pyproject.toml`. Use
`pip install -e ".[dev]"` instead when you want editable package installation
and the console scripts.

### 5.3 Optional local AI

AI is disabled by default. To enable it locally, install Ollama, start its
local service, and pull the model names configured in
[`config/default.yaml`](config/default.yaml):

```powershell
ollama pull qwen2.5:7b
ollama pull qwen2.5vl:7b
```

Model names are configuration values; do not hard-code a different model in
application code.

## 6. Running a practical audit

### 6.1 Scan one URL

```powershell
python -m tool scan https://example.com `
  --no-ai `
  --max-pages 5 `
  --output-dir output\example `
  --report output\example\report.pdf
```

Runs accept a derived journey scope automatically. Provide an explicit `--scope`
file to use a saved profile. Use `--interactive` to request scope confirmation in
a terminal; unattended execution is the default.

### 6.2 Scan URLs from a file

Create a UTF-8 text file with one authorized URL per line:

```text
https://example.com/
https://example.com/contact
```

Then run:

```powershell
python -m tool scan urls.txt `
  --no-ai `
  --output-dir output\batch `
  --report output\batch\report.pdf
```

Blank lines and lines beginning with `#` are ignored.

### 6.3 Journey-scoped scans

A scope profile describes user journeys such as policies, grievance handling,
contact/support, forms, and financial reporting. It can match URL patterns,
selectors, and documents. Shared components such as headers, navigation, and
footers can belong to all journeys.

Example:

```powershell
python -m tool scan https://example.com/ `
  --scope config\arvesta_scope.yaml `
  --scope-only `
  --no-ai
```

Use `--scope-only` when deep checks should run only on pages that match a
defined journey. Other discovered pages receive the lighter axe-only path.

### 6.4 Compare two scans

```powershell
python -m tool diff `
  output\baseline\report.json `
  output\new\report.json
```

Stable finding IDs make it possible to distinguish new, fixed, and unchanged
findings between runs.

## 7. Understanding the generated files

Each completed scan normally produces:

- `report.pdf`: printable executive report;
- `report.html`: standalone report source that is useful for inspection;
- `report.json`: canonical structured result;
- `jira_export.csv`: Jira-compatible finding rows;
- `findings_appendix_*.json`: detailed occurrences and evidence references;
- `url_inventory_*.json`: discovered and sampled URL information;
- `performance_profile.json`: timing and pipeline telemetry; and
- a numbered raw output folder containing page artifacts when cleanup is not
  enabled.

### 7.1 How to read the report

Start with:

1. the scope and method disclosure;
2. the executive outcome distribution;
3. the findings grouped by root cause;
4. the manual review queue;
5. the WCAG coverage matrix; and
6. the remediation and Jira export.

Look at the evidence attached to each finding. A visual screenshot should
identify the affected element, while page-wide checks should rely on textual,
structural, or metadata evidence rather than implying that the whole page is
the defect.

## 8. Testing and quality checks

### 8.1 Run the test suite

```powershell
pytest -q
```

### 8.2 Run linting

```powershell
ruff check .
```

### 8.3 Run focused tests

Examples:

```powershell
pytest -q tests/test_ai_layer.py
pytest -q tests/test_journey_scope.py
pytest -q tests/test_evidence_capture.py
pytest -q tests/test_report_invariants.py
```

Tests should verify both positive behavior and truthful failure behavior. For
example, a missing screenshot must remain an explicit human-review condition;
it must not silently become a successful AI decision.

## 9. Development rules

When changing the project:

1. preserve the authorized-domain and SSRF protections;
2. use `pathlib` for filesystem paths;
3. add type hints and public-function docstrings;
4. prefer deterministic checks over AI when facts are measurable;
5. require stored evidence for findings;
6. validate all structured AI responses with Pydantic;
7. keep page content delimited as untrusted data;
8. do not claim that a website is compliant, certified, or legally conformant;
9. add or update tests for every behavior change; and
10. run Ruff and the smallest relevant pytest selection before the full suite.

Do not commit generated scan output, local databases, credentials, model
artifacts, or client-specific evidence unless explicitly required for a
reviewable fixture.

## 10. Common problems

### “Domain is not authorized”

Add the target hostname to
[`config/authorized_domains.txt`](config/authorized_domains.txt), then rerun.
Use the hostname rather than a path or credential-bearing URL.

### “Browser executable not found”

Install the Playwright browser:

```powershell
playwright install chromium
```

### A page is discovered but not deeply audited

Check whether it was excluded as a test/staging URL, skipped by a scope profile,
or classified as an opaque/failed render. The report's page and coverage
disclosures explain these cases.

### A result says INCONCLUSIVE

This is intentional when the evidence is insufficient, the model confidence is
below threshold, a crop could not be captured, or a criterion needs human
judgment. Inspect the evidence and perform the documented manual verification.

### PDF generation fails

Confirm Chromium is installed and inspect the report HTML first. The HTML
contains the same report context and is easier to debug than the final PDF.

## 11. Scope boundaries

This repository implements a one-time pre-audit. It does not include:

- continuous monitoring;
- automatic code patching;
- pull-request creation;
- a hosted dashboard;
- multi-tenant cloud execution;
- a standards-monitoring service; or
- a legal accessibility certification.

Those features would require separate authorization, threat modeling, product
decisions, and operational infrastructure.

Current detection validation: Delivery validation: **966 passed, 8 optional-artifact skips, zero failures**. Controlled fixtures retain 27/27 unnamed-button targets and both contrast targets; 9/9 detection and 11/11 pipeline checks pass. Live local Qwen and persistent cache checks pass. See the dossier for blocked production accuracy/historical comparisons and remaining limits.
