# Project Handoff — Accessibility Pre-Audit Tool

## Current remediation - 2026-11-15

The user's `PREAUDIT_TOOL_CHANGES.md` is the active implementation specification.
See [the new remediation report](docs/PREAUDIT_REMEDIATION_2026-11-15.md) for
the acceptance register, current-source test receipts, external document failures
and remaining limits. Earlier delivery counts below are historical.

Use `--config config/neo_preaudit.yaml` for the explicitly configured Neo document
host and locally installed model tags. The four linked regulatory PDFs currently
return HTTP 404; preserve those coverage gaps. Controlled fixture labels under
`fixtures/expected_findings.json` are separate from the protected evaluation data.

Current remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

## Detection engineering — 2026-11-12

The user's earlier master engineering prompt authorized that investigation and its fixes.
Use [the detection dossier](docs/DETECTION_ENGINEERING_2026-11-12.md) and the separate
issue/fix log for that dated acceptance state. The older validation and release
assessments below describe the earlier source snapshot.

Delivery validation: **966 passed, 8 optional-artifact skips, zero failures**. Controlled fixtures retain 27/27 unnamed-button targets and both contrast targets; 9/9 detection and 11/11 pipeline checks pass. Live local Qwen and persistent cache checks pass. See the dossier for blocked production accuracy/historical comparisons and remaining limits.

## Current accuracy upgrade — 2026-11-11

The user's `README_New.md` authorizes implementation, testing and documentation;
it supersedes older plan-only or test-only working restrictions. See
[`docs/ACCURACY_UPGRADE_2026-11-11.md`](docs/ACCURACY_UPGRADE_2026-11-11.md)
and [`ISSUE_FIX_LOG.md`](ISSUE_FIX_LOG.md) for the current assessment and evidence.
Historical status claims below remain dated historical information.

Completed validation on 2026-11-12: 877 passed, 8 optional-artifact skips and
zero failures; all project checks passed. Fresh deterministic and ten-page
Ollama-assisted runs share the final tested Python/template snapshot. Current
local testing used `qwen2.5:7b` and `gemma4:e2b-it-qat`; model-availability claims
in the older sections below are historical. Release assessment: controlled
pilot with auditor review, subject to the dossier's remaining limitations.

Put this file in the project root next to AGENTS.md. AGENTS.md holds the coding rules; this file holds the goal, status and working agreements. Status items are based on reports from a previous AI assistant and have NOT all been verified against the code. Verify before relying on them.

For the current automation and reliability update, see
[`ISSUE_FIX_LOG.md`](ISSUE_FIX_LOG.md). The dated status sections below are
historical; use that log for newly verified changes and remaining limitations.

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

### Current status (verified 2026-10-10)

- Coverage inventory verified against the official W3C WCAG 2.2 page: anchors, criterion numbers, titles, and levels match.
- Axe violations, incomplete, pass, and inapplicable results now feed execution coverage.
- Automated coverage allowlist is intentionally empty until precision is measured against reviewed labels.
- Deterministic and AI check IDs use a shared rule registry.
- Vision analysis is **not implemented**: no image payload is sent to the vision model.
- Reduced-motion and forced-colors checks are manual-only and do not create execution records.
- Test suite: **62 tests passing**; Ruff clean.

### Pending

- Cross-page results are currently stored against the first page.
- Skip-link detection is too loose and accepts any fragment link.
- Human review of labels (developer-owned; all remain `human_reviewed: false`).
- Full benchmark.
- Demo-site tests.
- PDF accessibility validation.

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
