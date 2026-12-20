# Project Handoff — Accessibility Pre-Audit Tool

## Current verification · 20 December 2026

The application now retains per-target evidence, avoids inferred image names,
and distinguishes a saved export from the completion of a new scan. The frontend
build, nine detection checks and eleven pipeline checks passed. The first full
test run was interrupted. Three report cases were corrected to require a
scope disclosure and test escaping on markup that survives report regeneration.
The earlier v15 and v16 results are historical.

See the [verification record](docs/LIVE_WEBSITE_REVIEW_2026-12-19.md) and
[issue log](ISSUE_FIX_LOG.md) for run limits and remaining manual work.

## Historical v9 update - 2026-12-19

Current update (2026-12-19): each recorded occurrence keeps its own evidence,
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


The retained historical v6 focused source aggregate is `d22735ca98e959596db43566b187b7b4abe603e3bf2be8b3678865f7e71f729b`.
The v6 capture/test repairs, v8 drawer and benchmark fixes, and final v9 page-ID harness correction are recorded separately. The complete current v9 suite and proofs ran with the frozen source/tests/assets. Protect the actual post-diagnostic byte backups; installed Ollama vision remains unverified after its earlier two bounded timeouts.

## Previous update - 2026-12-17

The latest user request covers the GitHub update, selectable WCAG AAA, frontend
refresh and readable reports/PDF handling. Read
[the December engineering record](docs/AAA_UI_REPORT_UPDATE_2026-12-17.md)
and [README.md](README.md) for current operation and evidence. The November
specification and validation below are historical; do not reuse their counts
or external HTTP observations as current acceptance.

## Earlier remediation - 2026-11-15

The November instruction attachment and separate dossier are absent from this
checkout. Use the [current project guide](PROJECT_GUIDE.md),
[issue/fix log](ISSUE_FIX_LOG.md) and current evidence dossier above. Earlier
delivery counts and external document observations below are historical.

Use `--config config/neo_preaudit.yaml` for the explicitly configured Neo document
host and locally installed model tags. The four linked regulatory PDFs returned
HTTP 404 in the November run; those historical results remain coverage gaps. Controlled fixture labels under
`fixtures/expected_findings.json` are separate from the protected evaluation data.

Historical remediation validation (2026-11-15): **1116 passed, 8 skipped, zero failures/errors**. Real local Qwen/Gemma and all four export formats passed; four unavailable live PDFs remain NOT_TESTED. See the current remediation dossier and receipt paths.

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

<details>
<summary>Archived original handoff (2026-10-10): superseded instructions</summary>

The following original handoff is retained as history. Its plan-only, test-only
and no-dashboard restrictions are superseded by the user's explicit
authorization to update the audit tool, build the UI, repair code and run tests.
Its model inventory, implementation status, pending tasks and test counts are
historical statements, not current operating instructions or validation.

Put this file in the project root next to AGENTS.md. AGENTS.md holds the coding rules; this file holds the goal, status and working agreements. Status items are based on reports from a previous AI assistant and have NOT all been verified against the code. Verify before relying on them.

For the current automation and reliability update, see
[`ISSUE_FIX_LOG.md`](ISSUE_FIX_LOG.md). The dated status sections below are
historical; use that log for newly verified changes and remaining limitations.

## 1. Goal (what we are building and why)

A local command-line and browser tool that runs a one-time accessibility PRE-AUDIT on websites a client has authorized. It selects WCAG 2.2 through AA or AAA and produces a PDF/HTML report with:
- findings with evidence (screenshots, DOM snippets), severity and developer-ready fix suggestions
- a coverage inventory: all 55 AA or 86 AAA criteria, with outcomes and execution coverage based on what actually ran on that scan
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

</details>
