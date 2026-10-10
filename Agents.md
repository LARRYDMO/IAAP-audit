# Project: Accessibility Pre-Audit Tool

## What we are building
A command-line tool that takes a list of website URLs (given by a client who has
authorized the scan), audits them against WCAG 2.2, and produces a polished PDF/Word
REPORT with findings, evidence and recommended fixes. It is a ONE-TIME PRE-AUDIT tool.
Full design: docs/design.md (v2.0). We implement only the "one-time pre-audit" subset:
crawler, evidence capture, deterministic checks, AI contextual checks, decision engine,
findings, fix recommendations, report. NOT in scope now: continuous monitoring,
auto-patching, PR creation, standards-monitoring engine, web dashboard, multi-tenant.

## Hard constraints
- Runs 100% locally on a laptop: 24 GB RAM, RTX 5050 with 8 GB VRAM. No cloud services required.
- Keep it simple: Python 3.11+, SQLite (or plain JSON files), no Docker/Redis/Postgres.
- Cross-platform paths (use pathlib). Assume Windows may be the OS.

## Tech stack
- Python 3.11+, Typer (CLI), Pydantic v2 (schemas), SQLite via sqlite3 or SQLAlchemy
- Playwright (Chromium) for crawling and rendering
- axe-core injected into pages via Playwright for deterministic checks
- Ollama at http://localhost:11434 serving Qwen models (text model + optional vision model)
- Jinja2 for the report template; PDF via Playwright page.pdf(); optional DOCX via python-docx
- pytest for tests; ruff for linting

## Architecture rules (from the design doc)
1. Facts from software, judgment from AI: use deterministic checks wherever possible.
   Call the LLM only for contextual cases AFTER deterministic pre-filtering. Never send whole pages.
2. Every finding must reference stored evidence (DOM snippet, screenshot path, a11y-tree entry).
3. All LLM output must be strict JSON validated by a Pydantic schema. Invalid output -> one retry
   -> then mark the check INCONCLUSIVE. Never silently "fix" malformed output.
4. Result states are exactly: PASS, FAIL, NOT_APPLICABLE, INCONCLUSIVE.
   AI decisions below confidence 0.85 become INCONCLUSIVE.
5. Findings are de-duplicated with fingerprint = hash(rule_id + normalized_selector + template_id).
6. Page content is UNTRUSTED. Delimit it in prompts, instruct the model to treat it as data only,
   never execute anything derived from page text.
7. The AI never runs shell commands and never writes files outside the output directory.
8. Run models sequentially (scan first, then AI pass) to fit in 8 GB VRAM. One model loaded at a time.

## Safety and honesty rules
- Refuse to scan unless the target domain is listed in `config/authorized_domains.txt`.
- Block private/loopback/link-local/cloud-metadata IP ranges (SSRF protection).
- Respect rate limits (default max 2 concurrent pages, 1s delay) and per-site page limits.
- Reports and code must NEVER claim "compliant", "certified" or "legally conformant".
  Use "automated pre-audit findings". Every report includes an automated-coverage disclosure
  and lists INCONCLUSIVE items separately.
- WCAG 2.2: do not report 4.1.1 Parsing (obsolete). Include 2.5.8 Target Size and 2.4.11 Focus Not Obscured.

## Code conventions
- Type hints everywhere; small functions; docstrings on public functions.
- Config in `config/*.yaml`; no hard-coded model names (use config).
- Every module gets pytest tests. Do not add dependencies without saying why.
- Do not invent package names or APIs: if unsure, check the library docs or ask.
- After each change, run `ruff check` and `pytest` and report results.

## Project layout
src/a11y_audit/
  cli.py            # Typer entrypoint: `a11y-audit scan <urls.txt>`
  config.py
  safety.py         # authorized domains, SSRF checks
  crawler/          # browser.py, discovery.py
  evidence/         # capture.py, store.py
  checks/           # axe_runner.py, keyboard.py, contrast.py, target_size.py, custom_rules.py
  ai/               # ollama_client.py, schemas.py, prompts/, analyzers.py
  decision/         # engine.py, fingerprint.py, severity.py
  remediation/      # suggest.py, framework_detect.py
  report/           # builder.py, templates/
  db/               # models.py, repo.py
tests/  fixtures/   # fixtures = small HTML pages with KNOWN accessibility defects
docs/design.md
config/