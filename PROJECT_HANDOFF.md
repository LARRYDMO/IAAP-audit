# Project Handoff — Accessibility Pre-Audit Tool

Put this file in the project root next to AGENTS.md. AGENTS.md holds the coding rules; this file holds the goal, status and working agreements. Status items are based on reports from a previous AI assistant and have NOT all been verified against the code. Verify before relying on them.

## 1. Goal (what we are building and why)

A command-line tool that runs a one-time accessibility PRE-AUDIT on websites a client has authorized. It scans pages against WCAG 2.2 Level A/AA and produces a PDF/HTML report with:
- findings with evidence (screenshots, DOM snippets), severity and developer-ready fix suggestions
- a coverage matrix: every Level A/AA criterion marked tested automatically / partly tested / needs manual review, based on what actually ran on that scan
- a manual-review checklist with pre-filled evidence and test steps

It is an automated pre-audit, not a certification or compliance tool. It must never claim a site is "compliant", "certified" or legally conformant.

Business context: two people. I (the developer) build it; a colleague handles sales and marketing. First customers are in India, via our contacts. Plan: sell one-time pre-audit reports (optionally with a certified-auditor review through a partner), and later possibly licences or re-scans. Pricing is not a concern for this assistant.

Our differentiators: honest coverage reporting, guided manual checklist, runs fully locally (no client data sent to cloud AI), behavioral and cross-page checks beyond axe, AI contextual checks with confidence gating, developer-ready fixes.

## 2. Hard constraints

- Runs 100% locally on a Windows laptop: 24 GB RAM, RTX 5050 laptop GPU with 8 GB VRAM (about 1 GB already used by the OS/display).
- AI runtime: Ollama at http://localhost:11434. Installed models: `qwen2.5:7b` (text) and `qwen2.5vl:7b` (vision). Model names come from config, never hard-coded.
- Run models one at a time (unload before switching) to fit in VRAM.
- Stack: Python 3.11+, Playwright (Chromium), axe-core, Typer, Pydantic v2, SQLite, Jinja2 + Playwright PDF, pytest, ruff.
- Out of scope (do not add): web dashboard, PostgreSQL/Redis/Docker, continuous monitoring, auto-patching or pull requests, standards-monitoring engine, multi-tenant features.

## 3. Architecture in one paragraph

Crawl (Playwright) -> capture evidence -> deterministic checks (axe, target size, keyboard, contrast, behavioral, cross-page) -> AI contextual analyzers on pre-filtered candidates only (strict JSON schema, confidence threshold 0.85, otherwise INCONCLUSIVE) -> decision engine (PASS / FAIL / NOT_APPLICABLE / INCONCLUSIVE) -> findings de-duplicated by fingerprint -> coverage matrix and manual checklist -> fix recommendations -> report. Safety: only domains in `authorized_domains.txt` are scanned; private, loopback and cloud-metadata addresses are blocked; page content is untrusted data in prompts. Full design: `AI_Accessibility_Platform_Design_v2.docx` (convert to `docs/design.md` with `pandoc` if not done; only the "one-time pre-audit" subset is being implemented).

## 4. Status (verify against the repo)

### Reported as done
- Scaffold, CLI, config, SQLite schema, safety checks, crawler, evidence capture
- axe runner, custom checks (target size, keyboard, contrast), AI client and analyzers, decision engine, recommendations, report builder, resumable scans (by matching URL list to an existing scan)
- Evaluation harness with modes `axe-only`, `deterministic`, `full` and `all`, AI telemetry (`ai_runs` table), labels, results writer under `eval/results/<timestamp>/`, VRAM sampling, README benchmark generator (`eval/update_readme_benchmarks.py`)
- Desktop UI (thin front end over CLI, no server/cloud)
- **Updated test status**: 47 pytest tests passing (was 41 in previous report), ruff clean

### Previously listed as pending (now verified as COMPLETE)

**Accuracy refinements (verified complete on 2026-10-10):**
1. ✅ Keep both the original parsed AI decision and the confidence-gated final state
   - DB schema has `original_decision` and `original_confidence` columns in `ai_runs` table
   - Analyzers code stores both original and gated decisions
   - Evaluation metrics report "before gating" and "after gating" accuracy
   - Test: `test_low_confidence_telemetry_keeps_original_decision_and_final_state` in test_ai_analyzers.py

2. ✅ Define and test matching when several results share one fixture + selector + criterion
   - Matching logic in `eval/run_eval.py` uses `_worst_state()` function
   - Worst state ordering: PASS < NOT_APPLICABLE < INCONCLUSIVE < FAIL
   - Duplicate count is tracked
   - Tests: `test_duplicate_results_use_worst_state_and_compare_gating` and `test_worst_state_ordering_is_correct` in test_eval_metrics.py

3. ✅ Include recommendation-model calls in LLM-call totals and report AI-analysis and recommendation time separately
   - `AnalysisStats` has `ai_elapsed_seconds` and `recommendation_elapsed_seconds` fields
   - `scan.py` adds suggestion calls to `stats.llm_calls` (line 174)
   - Benchmark summary now reports both timing fields separately
   - Test: `test_stats_tracks_ai_and_recommendation_time_separately` in test_ai_analyzers.py

### Still pending (in priority order)

Human review of all label files (all are `human_reviewed: false`). Only the developer sets them to true. Unreviewed labels are excluded from headline metrics.

First real benchmark run (`python eval/run_eval.py --mode all --pages 25 --repeat 1`), then reading wrong decisions before the summary percentages; then `--repeat 3` for stability.

Test on public demo sites (Neptune inaccessible/accessible pair, GDS tool audit, W3C BAD, practice.accessible.org) and produce a shareable review file.

PDF accessibility validation (tagged PDF, title, language, bookmarks; check with a PDF checker).

More isolated tests (progress callbacks, resume branches, AI branch, report branch).

Pilot materials (sample report, terms/permission form) — handled outside the code.

Minor: explicit `--resume <scan_id>` flag, structured remediation columns in the DB.

## 5. Working agreements (follow these strictly)

Plan first. For any non-trivial task, show a plan and wait for approval before editing files.

Small steps. One focused change at a time; run `pytest` and `ruff check .` and report results.

Never edit labels, fixtures or expected results to improve scores. Labels come from WCAG semantics and human review, not from the tool's current output. Never mark a label `human_reviewed: true` or invent a reviewer name.

Do not run the full benchmark or site scans unless explicitly asked. When asked to test, do not modify source code; report suspected bugs with reproduction steps instead.

Report honestly. If something was not measured, failed, or is uncertain, say so. Do not report numbers that did not come from an actual run.

No invented APIs or packages. Check library docs; say when unsure. Do not add dependencies without explaining why.

Stay in scope. If a task drifts into out-of-scope features, stop and ask.

Wording rule: no "compliant", "certified", "guaranteed" anywhere in code, reports or docs.

Never store or print credentials. Raw model output is stored only in evaluation mode.

Use `pathlib`; the machine runs Windows (PowerShell).

## 6. Known limitations (from the previous assistant's review)

- Resume works by URL-list matching, not an explicit scan ID option.
- Structured remediation fields are not all persisted as separate database columns.
- PDF accessibility is approximated (semantic HTML before export) and not yet validated by a checker.
- The old README benchmark (precision 1.000, recall 1.000) was deterministic-only and on a tiny label set; it must not be quoted. It was to be relabeled or replaced by generated tables.
- Synthetic fixtures likely overstate real-world accuracy.

## 7. Recent changes (2026-10-10)

- Added test `test_worst_state_ordering_is_correct` to verify duplicate matching logic
- Added test `test_stats_tracks_ai_and_recommendation_time_separately` to verify timing separation
- Updated benchmark summary to report AI analysis time and recommendation time separately
- Verified all three accuracy refinements are working correctly through code review and testing
- Test count increased from 45 to 47 tests passing
