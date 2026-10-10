# a11y-audit

Automated accessibility pre-audit tool (WCAG 2.2). Runs 100% locally on a laptop.

## Project Status

The local scan pipeline and a native Windows-friendly desktop UI are implemented.
The UI is intentionally a thin front end over the same scan pipeline as the CLI;
it does not add a server, cloud service, or database service.

## Setup (Windows)

### 1. Create a virtual environment

```powershell
cd "C:\Larry\work_PC\WORK\IAAP Audit"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install the package in editable mode

```powershell
pip install -e ".[dev]"
```

### 3. Install Playwright browsers (needed for crawling, later)

```powershell
playwright install chromium
```

### 4. Verify

```powershell
a11y-audit --help
pytest
ruff check
```

## Usage

```powershell
# Create a text file with one URL per line
echo "https://example.com" > urls.txt

# Run the scan
a11y-audit scan urls.txt --output-dir output --report output/report.pdf

# Open the desktop UI
a11y-audit ui
# Or use the dedicated entry point
a11y-audit-ui
```

In the UI, paste one URL per line or load `urls.txt`, choose an output directory
and PDF path, then click **Start scan**. The domain must be listed in
`config/authorized_domains.txt`. Enable **Skip contextual AI** for a deterministic
run without Ollama. The UI displays live progress and can open the generated PDF.

## What is implemented

- Local crawler with same-domain discovery, sitemap support, rate limits, page/depth limits,
  authorized-domain enforcement, and SSRF protection.
- Rendered HTML, full-page screenshots, accessibility-tree JSON, element evidence, and hashes.
- Axe-core WCAG checks plus target-size, keyboard, focus-obscured, and contextual contrast checks.
- Local Ollama contextual analysis with strict schemas, prompt-injection boundaries, retries,
  confidence gating, caching, and optional Qwen vision configuration.
- Decision engine, finding de-duplication, severity weighting, grouping, metrics, and recommendations.
- Accessible HTML/PDF report generation with coverage disclosure and INCONCLUSIVE listing.
- Resumable scan behavior, `--no-ai`, evaluation fixtures, benchmark script, and this desktop UI.

## Known limitations

- There is no explicit user-selected scan ID; resumability currently reuses the most recent matching
  URL list and skips completed pages.
- Structured remediation fields are not all persisted as separate database columns; the report currently
  displays the persisted recommendation text.
- PDF tagging is approximated with semantic HTML and has not been independently checked with a PDF
  accessibility validator.
- The evaluation benchmark is deterministic-only, so its LLM-call metric is zero.

## Project Layout

```
src/a11y_audit/
  cli.py            # Typer entrypoint: `a11y-audit scan <urls.txt>`
  config.py         # Pydantic + YAML config loading
  safety.py         # Authorized domains, SSRF checks
  crawler/          # browser.py, discovery.py
  evidence/         # capture.py, store.py
  checks/           # axe_runner.py, keyboard.py, contrast.py, target_size.py, custom_rules.py
  ai/               # ollama_client.py, schemas.py, prompts/, analyzers.py
  decision/         # engine.py, fingerprint.py, severity.py
  remediation/      # suggest.py, framework_detect.py
  report/           # builder.py, templates/
  db/               # models.py, repo.py
tests/
fixtures/             # Small HTML pages with known accessibility defects
config/
  default.yaml
  authorized_domains.txt
docs/
```

## Configuration

Edit `config/default.yaml` to change model, crawler, and decision settings.

Edit `config/authorized_domains.txt` to list domains the tool is allowed to scan.

## Development

```powershell
# Run tests
pytest

# Lint
ruff check

# Type check (once mypy is added)
# mypy src/
```

## Safety

- The tool refuses to scan domains not listed in `config/authorized_domains.txt`.
- Private/loopback/link-local/cloud-metadata IP ranges are blocked (SSRF protection).
- Reports never claim "compliant" or "certified" — only "automated pre-audit findings".

## Benchmarks on RTX 5050 / 24 GB

The benchmark harness supports three cache-cold modes and repeated runs:

```powershell
python eval/run_eval.py --mode all --pages 25 --repeat 1
```

All labels currently ship as `human_reviewed: false`, so headline metrics remain
pending until you review and mark labels as true. Synthetic fixtures likely overstate
real-world accuracy. Generate this section from a completed results file with:

```powershell
python eval/update_readme_benchmarks.py eval/results/<timestamp>/results.json
```

<!-- BENCHMARKS:START -->
**Pending:** no approved benchmark results have been generated yet.

FAIL is the positive class. INCONCLUSIVE is treated as not-detected for recall and
reported separately. Unreviewed labels are excluded from headline metrics.
<!-- BENCHMARKS:END -->
