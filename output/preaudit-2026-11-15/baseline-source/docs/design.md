TECHNICAL PRODUCT & SYSTEM DESIGN DOCUMENT

Automated AI-Powered Accessibility Audit & Remediation Platform

Autonomous standards monitoring, WCAG 2.2 auditing, AI-assisted remediation and continuous validation


| Item | Detail |
| --- | --- |
| Document version | 2.0 (revised and expanded from v1.0) |
| Status | Proposed — for architecture review |
| Primary standard | WCAG 2.2 (W3C Recommendation), Levels A and AA in scope for v1; AAA optional |
| Supporting sources | W3C ACT Rules, WAI techniques and understanding documents, EN 301 549 / Section 508 profiles (optional), organization-specific policy |
| AI engine | Qwen family models served locally through Ollama (text and vision variants) |
| Backend / automation | Python, FastAPI, Playwright, axe-core, job queue workers |
| Data / storage | PostgreSQL (with optional pgvector), S3-compatible object storage, Redis |
| Frontend | React |

Contents


# 1. About This Revision

This version converts the original design notes into a formal specification and strengthens the design in several places. The most important changes are summarized below; every change is reflected in the relevant section.


| # | Change | Why it matters |
| --- | --- | --- |
| 1 | Added an INCONCLUSIVE result state and confidence thresholds to the Decision Engine. | Forcing every check to PASS or FAIL makes low-confidence AI guesses look like facts and inflates both false positives and false negatives. |
| 2 | Reframed "zero human intervention" as full pipeline autonomy with policy-gated change control. | The original text required full automation but also listed patch-approval boundaries. The two are reconciled: the pipeline never waits for a human, but nothing reaches production without passing automated policy gates. |
| 3 | Added a rule promotion pipeline (staging, ACT test validation, shadow mode, versioning, rollback) for AI-generated rules. | AI-extracted rules must not become active audit rules without measured accuracy; otherwise a single bad extraction silently corrupts every scan. |
| 4 | Corrected the standards sources: IAAP is a professional association, not a publisher of technical standards. | The monitor should track W3C/WAI, ACT, and jurisdictional standards (e.g., EN 301 549, Section 508). IAAP remains useful as a guidance reference. |
| 5 | Added WCAG 2.2 specifics (new criteria, obsolete 4.1.1). | The crawler and rule set must cover the criteria introduced in 2.2 and avoid testing a criterion that no longer applies. |
| 6 | Added job orchestration, object storage and worker topology. | Crawling, browser testing and LLM inference are long-running and resource-heavy; they need queues and isolated workers. |
| 7 | Added finding fingerprints and grouping by component/template. | 346 raw failures should not become 346 tickets. Deduplication also enables reliable regression detection. |
| 8 | Introduced three remediation modes and a pull-request-based default for patches. | Safer, reviewable, auditable change delivery; direct production writes are prohibited. |
| 9 | Added an AI evaluation harness, determinism controls and prompt/model versioning. | LLM behaviour drifts. Without measurement you cannot know whether a model or prompt change improved or degraded audit quality. |
| 10 | Added crawler safety (domain verification, SSRF protection, rate limits) and expanded the security model. | A platform that fetches arbitrary URLs and runs AI-generated code paths is an attack surface. |
| 11 | Added non-functional requirements, KPIs, risks, open questions and a revised roadmap with exit criteria; moved continuous monitoring earlier than autonomous patching. | Turns the concept into something that can be planned, staffed and measured. |
| 12 | Clarified the compliance score definition and added an explicit automated-coverage disclosure. | Automated testing covers only a portion of WCAG; the score must never imply full conformance. |


# 2. Executive Summary

The proposed system is an autonomous web accessibility auditing and remediation platform. It monitors accessibility standards, converts them into executable rules, audits websites against those rules, explains each violation, proposes (and where permitted, applies) code fixes, and verifies that each fix actually resolves the violation. It then keeps watching for regressions.

The platform is built on one central principle:


| Central design principle Use deterministic browser and accessibility testing for facts, use Qwen for contextual reasoning and remediation, and use an automated validation loop to verify every proposed fix. Never let the AI be the sole source of truth where a program can produce a precise answer. |
| --- |


### Capabilities

- Monitor configured accessibility standards and guidance sources.
- Detect new or modified standards documentation.
- Extract accessibility requirements using AI.
- Convert applicable requirements into machine-readable audit rules, gated by validation.
- Crawl and render target websites, including JavaScript applications.
- Collect DOM, CSS, accessibility-tree, visual and interaction evidence.
- Execute deterministic and behavioral accessibility tests.
- Use Qwen for contextual and semantic analysis where programmatic tests are insufficient.
- Determine PASS, FAIL, NOT_APPLICABLE or INCONCLUSIVE for each applicable check.
- Generate root-cause analysis and detailed remediation recommendations.
- Optionally generate patches, deliver them as pull requests, rebuild and retest in a sandbox.
- Verify whether remediation resolved the violation without introducing new ones.
- Produce dashboards and audit reports with full evidence.
- Continuously monitor sites and detect accessibility regressions.

# 3. Problem Statement

Traditional accessibility auditing has several limitations:

- Manual audits are slow and expensive, and different auditors may interpret requirements differently.
- Standards and guidance evolve, so rule sets go stale.
- Existing automated tools mainly detect technically testable violations and often do not explain how to fix them.
- Regressions can be introduced by every deployment.
- Organizations may operate hundreds or thousands of pages, making sampling-based audits incomplete.
- Audit evidence is fragmented across tools and difficult to reproduce.
The platform addresses these problems with one automated pipeline: Standards → Requirements → Executable Rules → Website Audit → Violation Detection → AI Analysis → Remediation → Validation → Continuous Monitoring.

Figure 1 — End-to-end platform pipeline


# 4. Objectives and Success Metrics


## 4.1 Primary Objectives

- Automatically monitor accessibility standards and identify relevant requirements.
- Automatically audit websites and classify issues.
- Automatically generate remediation recommendations and validate them.
- Maintain complete, reproducible audit evidence.
- Generate compliance reports and support continuous monitoring.

## 4.2 Secondary Objectives

- Understand modern JavaScript applications (React, Angular, Vue, Next.js and plain HTML).
- Analyze semantic context, screenshots and accessibility trees.
- Perform keyboard and focus-management tests.
- Detect regressions and attribute them to a deployment or page change.
- Produce developer-friendly, framework-specific fixes.

## 4.3 Key Performance Indicators

Each KPI is measured continuously by the evaluation harness (Section 17.4) and displayed on an internal quality dashboard.


| KPI | Definition | Initial target |
| --- | --- | --- |
| Finding precision | Share of reported FAIL findings confirmed correct against a labeled corpus and ACT test cases | ≥ 95% for deterministic rules; ≥ 85% for AI-assisted rules |
| Finding recall (automatable criteria) | Share of known violations in the labeled corpus that the platform detects | ≥ 90% on automatable criteria |
| INCONCLUSIVE rate | Share of applicable checks that end INCONCLUSIVE | ≤ 10% (trend downward) |
| Remediation success rate | Share of generated patches that pass validation without regressions | ≥ 70% on source-controlled sites within 3 attempts |
| Regression detection latency | Time from a deployment to the regression being reported | ≤ 30 minutes post-deployment scan |
| AI cost per page | GPU-seconds (or token count) consumed per audited page | Tracked; budget set per deployment |

Targets are initial planning values and should be recalibrated after the Phase 3 evaluation baseline.


# 5. Scope and Positioning


## 5.1 In Scope


| Area | Coverage |
| --- | --- |
| Standards | WCAG 2.2, W3C ACT Rules, WAI techniques, optional jurisdictional profiles (EN 301 549, Section 508), organization-specific requirements, future standards |
| Website analysis | HTML, CSS, JavaScript behaviour, DOM, accessibility tree, ARIA, forms, images, links, buttons, navigation, modals, tables, multimedia, keyboard interaction, visual presentation, reflow and zoom, target size |
| AI analysis | Semantic and context analysis, image interpretation, requirement interpretation, root-cause analysis, remediation and code-level recommendations, standards-change analysis |
| Reporting | Dashboard, audit reports, finding details with evidence, remediation, compliance statistics, historical comparison, exports |


## 5.2 Out of Scope (v1)

- Legal certification of conformance. The platform delivers an automated accessibility compliance assessment, not a legally certified conformance claim.
- Native mobile applications and PDF/document remediation (candidates for later phases).
- Testing with real assistive technology users or screen readers in production configurations (the platform can approximate via accessibility-tree analysis, but cannot replace this).

| Coverage disclosure Automated testing, including AI-assisted testing, cannot verify every WCAG success criterion. Industry studies commonly report that automated checks alone find only a portion of real-world issues (often cited between roughly 30% and 57%). Every report must therefore show an automated coverage indicator (which criteria were testable and tested) alongside any compliance percentage. |
| --- |


## 5.3 Autonomy Model

The original requirement was full automation with no human-in-the-loop for decisions. This design preserves that for the pipeline (no step ever blocks waiting for a person) while placing change control in automated policy gates:


| Concern | Autonomous behaviour | Policy gate |
| --- | --- | --- |
| Audit decisions | System always emits PASS / FAIL / NOT_APPLICABLE / INCONCLUSIVE | Confidence thresholds; INCONCLUSIVE never blocks the pipeline |
| New AI-generated rules | Generated automatically from standards | Must pass ACT test validation and shadow mode before activation |
| Code patches | Generated, built and retested automatically | Scope limits, path allowlist, regression guard; delivered as a PR or to staging |
| Production changes | Optional auto-merge when policy permits | Disabled by default; requires explicit per-site policy |

An optional review queue can be enabled for organizations that want people to confirm INCONCLUSIVE items or PRs; it is never required for the pipeline to complete.


# 6. Design Principles

- Facts from software, judgment from AI. Prefer a deterministic check wherever one exists. Invoke the LLM only for contextual decisions.
- Evidence first. Every finding must reference concrete, reproducible evidence (DOM node, screenshot, accessibility-tree entry, interaction trace).
- Structured everything. AI inputs and outputs use strict, versioned schemas. Malformed output is rejected, never repaired silently.
- The AI proposes; the backend disposes. Qwen cannot execute commands, write to disk outside a sandbox, or touch production.
- Every automated change is verified. A patch is successful only when the target check passes and no previously passing check regresses.
- Measure the auditor. Rule, prompt and model changes are evaluated against labeled data before release.
- Honest reporting. Distinguish confirmed failures, AI-judged failures and inconclusive checks; disclose coverage.

# 7. High-Level Architecture


## 7.1 Logical Layers


| Layer | Components | Technology |
| --- | --- | --- |
| Experience | Dashboard, finding detail, reports, administration | React |
| API | Authentication, RBAC, REST endpoints, webhooks | FastAPI |
| Orchestration | Scheduler, job queue, workflow state machine, retries, rate limiting | Redis + Celery / Arq (or Temporal for durable workflows) |
| Standards intelligence | Monitor, parser, requirement extractor, rule generator, rule promotion | Python workers, Qwen, pgvector (optional retrieval) |
| Audit | Crawler, evidence collector, deterministic engine, behavioral tester, AI analyzer, decision engine | Playwright, axe-core, custom rules, Qwen |
| Remediation | Framework detector, remediation generator, patcher, sandbox builder, validator | Qwen (code-capable), Git, containers |
| Data | Relational data, evidence blobs, vector index, cache | PostgreSQL, S3/MinIO, Redis |
| Platform | Observability, secrets, audit logging, model gateway | OpenTelemetry/Prometheus, Vault or cloud KMS, Ollama |


## 7.2 Worker Topology

Different workloads have very different resource profiles and must scale independently:


| Worker pool | Responsibility | Resource profile |
| --- | --- | --- |
| crawler / audit workers | Headless browser sessions, evidence capture, deterministic tests | CPU and memory heavy; horizontally scalable; sandboxed |
| ai workers | Calls to the model gateway for analysis, extraction and remediation | GPU bound; concurrency limited to model capacity; batched |
| standards workers | Document fetch, parse, extraction, rule generation | Low volume; bursty |
| remediation workers | Clone, patch, build, retest in isolated containers | CPU, disk and network restricted; ephemeral |
| report workers | PDF/HTML report rendering and exports | Light |


## 7.3 Model Gateway

All LLM access passes through one internal model gateway in front of Ollama. It enforces JSON-schema-constrained output, per-task model selection, timeouts, queueing, token and latency metrics, and logs every request and response (with the prompt template version and model identifier) to the model_runs table. Temperature is set to 0 (or the lowest practical value) with a fixed seed for audit decisions to maximize reproducibility.


# 8. Standards Intelligence


## 8.1 Standards Monitoring Engine

Scheduled jobs poll configured sources, detect changes and hand changed documents to the extraction pipeline.


### Source registry


| Source type | Examples | Notes |
| --- | --- | --- |
| Normative standards | WCAG 2.2 and subsequent W3C Recommendations, errata | Authoritative; changes rare and significant |
| Test methodology | W3C ACT Rules and test cases | Primary basis for rule validation |
| Guidance | WAI Understanding/Techniques documents, IAAP-published guidance and resources | Informative; used for context and remediation advice, not as normative requirements |
| Jurisdictional | EN 301 549, Section 508 (optional profiles) | Mapped onto WCAG criteria |
| Organization | Internal accessibility policies and design-system rules | Highest local precedence for custom rules |

Each source carries a precedence level and an authority flag so that normative text always overrides informative guidance when they conflict.


### Monitoring workflow

Scheduled job

-> Fetch source (conditional GET / ETag / content hash)

-> Changed?  -- no --> record check, END

-> yes: archive raw document, record version

-> Parse and normalize (HTML / PDF / DOC)

-> Diff against previous version

-> Trigger extraction for changed sections only


## 8.2 Requirement Extraction

The extraction pipeline converts human-readable documents into structured requirements:

Document -> text extraction -> section detection -> requirement extraction

-> classification -> WCAG mapping -> testability analysis

Where possible, extraction uses retrieval over the stored standards text (pgvector) so the model is grounded in exact source passages, and every extracted requirement stores a source citation (document, section, character span).

Example input: "Images conveying information should have appropriate text alternatives." Example output:

{

"criterion": "1.1.1",

"title": "Non-text Content",

"level": "A",

"principle": "Perceivable",

"automation_level": "PARTIAL_AI",

"test_types": ["DOM", "AI", "context"],

"source_ref": {"doc": "WCAG22", "section": "1.1.1", "span": [1204, 1390]}

}


## 8.3 WCAG 2.2 Specifics

The seed rule set must include the success criteria introduced in WCAG 2.2:


| Criterion | Level | Testability |
| --- | --- | --- |
| 2.4.11 Focus Not Obscured (Minimum) | AA | Behavioral — focus and overlap geometry |
| 2.4.12 Focus Not Obscured (Enhanced) | AAA | Behavioral |
| 2.4.13 Focus Appearance | AAA | Behavioral + visual |
| 2.5.7 Dragging Movements | AA | Partial — detect drag-only interactions, AI to judge alternatives |
| 2.5.8 Target Size (Minimum) | AA | Deterministic — computed geometry, with exceptions |
| 3.2.6 Consistent Help | A | Cross-page comparison + AI |
| 3.3.7 Redundant Entry | A | Behavioral flow + AI |
| 3.3.8 Accessible Authentication (Minimum) | AA | Partial — AI plus flow analysis |
| 3.3.9 Accessible Authentication (Enhanced) | AAA | Partial |

Criterion 4.1.1 Parsing is obsolete and removed in WCAG 2.2; it must not be reported as a failure. Duplicate-ID and similar markup checks should instead map to the criteria they genuinely affect (for example, 4.1.2 or 1.3.1) where applicable.


## 8.4 Knowledge Base

The knowledge base is version-controlled and append-only: nothing is overwritten, so any historical audit can be reproduced against the exact rules and requirements active at that time.


### standards


| Field | Description |
| --- | --- |
| id | Unique ID |
| name / version | Standard name and version |
| source_url | Origin |
| authority | normative / informative / organizational |
| precedence | Integer precedence for conflict resolution |
| content_hash | Hash of the archived document |
| published_date / retrieved_date | Dates |


### requirements


| Field | Description |
| --- | --- |
| id / standard_id | Requirement ID and parent standard |
| criterion / title / description | WCAG criterion, title, text |
| level / principle | A / AA / AAA and POUR principle |
| automation_level | AUTOMATIC, PARTIAL_AI, AI_CONTEXTUAL |
| source_ref | Citation to exact source passage |
| status | active / superseded / withdrawn |


## 8.5 Rule Generation

The Rule Generation Engine turns requirements into executable tests. Example for criterion 1.1.1:


| Test | Question | Method |
| --- | --- | --- |
| TEST-001 | Does the img element contain an alt attribute (or equivalent accessible name)? | Deterministic |
| TEST-002 | Is the image decorative (role, context, CSS background)? | Heuristic + AI |
| TEST-003 | If decorative, is alt empty or role=presentation? | Deterministic |
| TEST-004 | Does a meaningful image have a useful alternative? | AI with visual input |
| TEST-005 | Does surrounding content duplicate the alternative? | AI / text similarity |


### Rule promotion pipeline (new)

AI-generated rules never enter production directly. Each rule version moves through these states automatically:

DRAFT -> VALIDATED -> SHADOW -> ACTIVE -> DEPRECATED

\          \        \

rejected   rejected   auto-rollback on metric drop


| State | Entry criteria |
| --- | --- |
| DRAFT | Rule definition conforms to the rule schema and compiles to an executable test |
| VALIDATED | Passes W3C ACT test cases (where available) and the internal labeled corpus with precision and recall above thresholds |
| SHADOW | Runs in parallel on live scans without affecting results; disagreements with the active rule set are logged and measured over N scans |
| ACTIVE | Shadow metrics meet thresholds; rule version is pinned into new audits |
| DEPRECATED | Superseded, withdrawn by the standard, or auto-rolled back after a precision drop |

Each audit records the rule-set version it used, so results are reproducible and comparable across time.


# 9. Website Crawler

The crawler uses Playwright to render pages as a real browser would.


### Responsibilities

- Render JavaScript and handle single-page applications (route changes, lazy loading, infinite scroll).
- Discover pages from links, sitemaps and (optionally) configured journeys.
- Capture page state and execute scripted browser interactions (menus, modals, forms, tabs).
- Record the template or component that produced each page, to enable grouping (Section 13).

### Crawl process

URL -> open browser context -> render and wait for stable state

-> discover links / sitemap entries -> normalize and de-duplicate

-> enqueue within limits -> capture evidence -> next URL


### Controls


| Control | Detail |
| --- | --- |
| Limits | Maximum pages, maximum depth, per-page timeout, per-site time budget |
| Scope | Domain allowlist, include/exclude patterns, URL normalization, duplicate and near-duplicate detection (template clustering) |
| Sampling | For very large sites, template-aware sampling with full coverage of unique templates and critical user journeys |
| Sessions | Authenticated scans via stored encrypted credentials or session state; test accounts only |
| Politeness | Rate limiting, concurrency caps, honoring robots.txt for non-owned sites |
| Safety (new) | Domain ownership verification (DNS TXT or file) before scanning; SSRF protection blocking private, loopback and cloud-metadata addresses; download size limits; ephemeral, isolated browser contexts |


# 10. Evidence Collection

Every audit is evidence-driven. For each page and relevant state, collect:


| Evidence type | Details | Storage |
| --- | --- | --- |
| Page identity | URL, template ID, viewport, timestamp, browser version, rule-set version | PostgreSQL |
| Markup | Rendered DOM snapshot and original HTML | Object storage |
| Styling | Computed styles for relevant elements; relevant CSS rules | Object storage / JSON |
| Accessibility tree | Roles, names, states, properties from the browser accessibility tree | PostgreSQL (JSONB) |
| Visual | Full-page and element screenshots; zoom and reflow captures | Object storage |
| Interaction | Keyboard trace (focus order, traps, visible focus), event log | PostgreSQL (JSONB) |
| Inventory | Forms, images, links, media, interactive elements | PostgreSQL |

{

"url": "/login",

"element": "#email",

"html": "<input id='email'>",

"role": "textbox",

"accessible_name": "",

"focused": true,

"screenshot": "s3://evidence/2026/10/login-email.png",

"dom_snapshot": "s3://evidence/2026/10/login.dom.json"

}

Evidence is immutable and addressed by content hash, with retention policies configurable per tenant. Sensitive field values are redacted before storage.


# 11. Automated Testing Engine


## 11.1 Deterministic Tests

Used whenever a precise programmatic answer exists, via axe-core and custom rules.

- Contrast ratios (text, UI components, focus indicators); target size geometry
- Missing alt, missing labels, form control association
- Heading hierarchy, landmark structure, document title and language
- Invalid or conflicting ARIA, missing accessible names, duplicate IDs
- Keyboard focusability of interactive elements

## 11.2 Behavioral Tests

Browser-driven interaction tests exercise real behaviour:

Tab / Shift+Tab    focus order, traps, visible focus, skip links

Enter / Space      activation of controls

Escape             dismissal of dialogs, menus

Arrow keys         composite widgets (tabs, menus, listboxes)

Typing             form validation and error handling

Scroll / Zoom      reflow at 320 CSS px, 200% and 400% zoom, text spacing


## 11.3 AI-Assisted Tests

Used where context matters, for example whether alternative text is *meaningful*, whether link text is descriptive in context, whether error messages are helpful, or whether a drag interaction has a pointer alternative. AI tests only run on pre-filtered candidates (Section 18.1).


## 11.4 Automation Classification

Every rule is tagged internally, which also allows quality to be tracked by class:


| Class | Meaning | Expected reliability |
| --- | --- | --- |
| AUTOMATIC | Fully decided by deterministic code | Highest |
| PARTIAL_AI | Deterministic pre-filter, AI decides the residual | High; confidence thresholds apply |
| AI_CONTEXTUAL | Primarily semantic or visual judgment | Moderate; reported with confidence; more INCONCLUSIVE results expected |


# 12. AI Engine


## 12.1 Runtime and Model Selection

Runtime: Ollama behind the model gateway. Models: the Qwen family; the exact variants depend on available hardware and should be chosen per task:


| Task | Model type | Notes |
| --- | --- | --- |
| Requirement extraction, audit reasoning | Text instruct model (reasoning-capable) | Mid-size model; schema-constrained output |
| Screenshot and image analysis | Vision-language Qwen variant | Used only for image/visual criteria |
| Patch generation | Code-specialized Qwen variant | Produces unified diffs only |
| Embeddings (standards retrieval) | Embedding model | Optional; for pgvector retrieval |

Model identifiers are configuration, not code. A benchmark on the evaluation corpus (Section 17.4) should select the final models before Phase 3 is closed.


## 12.2 AI Responsibilities

- Interpret requirements and extract them from standards documents.
- Analyze context, screenshots and accessibility trees for pre-filtered candidates.
- Judge semantic correctness (e.g., alt text quality).
- Explain failures, determine root cause, generate remediation and code patches.
- Assist in validating proposed remediation (never as the sole validator).

## 12.3 AI Input Design

Never give Qwen only a URL. Provide a compact evidence package scoped to one check:

STANDARD CONTEXT   criterion + requirement text + relevant understanding notes

ELEMENT CONTEXT    target element HTML, parent/sibling context, computed styles

A11Y CONTEXT       accessibility-tree entry and neighbours

VISUAL             cropped screenshot of the element (vision tasks only)

INTERACTION        keyboard/focus trace where relevant

DETERMINISTIC      results already established by programmatic tests

Page content is untrusted input. Prompts must delimit page data clearly and the system prompt must instruct the model to treat it as data only, to mitigate prompt injection from malicious page text or hidden elements.


## 12.4 Structured AI Output

All responses use a strict JSON schema, enforced by Ollama's structured output and re-validated by the backend. Malformed output triggers one bounded retry; if it still fails the check becomes INCONCLUSIVE.

{

"decision": "FAIL",

"confidence": 0.96,

"criterion": "1.1.1",

"severity": "HIGH",

"reason": "The image lacks an appropriate text alternative.",

"evidence_refs": ["dom:node/412", "screenshot:crop/412"],

"evidence": [

"img element has no alt attribute",

"Image appears to convey informational content"

],

"remediation": {

"description": "Add meaningful alternative text",

"code": "<img src=\"ceo.jpg\" alt=\"John Smith, Chief Executive Officer\">"

}

}

Note the new evidence_refs field: every cited piece of evidence must resolve to a stored evidence object. A decision that cites evidence that does not exist is rejected.


# 13. Decision, Findings and Severity


## 13.1 Decision Engine

The Decision Engine combines deterministic results, browser behaviour, the accessibility tree, AI analysis and the applicable standard.

1. Is the rule applicable to this element/page?       no  -> NOT_APPLICABLE

2. Hard deterministic result available?

FAIL -> FAIL        PASS (and rule is fully deterministic) -> PASS

3. Otherwise run AI analysis (on pre-filtered candidate).

4. Validate AI output: schema OK, evidence_refs resolve, criterion matches.

5. confidence >= threshold (default 0.85)   -> accept AI decision

confidence <  threshold OR validation fails -> INCONCLUSIVE

Final result states:


| State | Meaning | Pipeline behaviour |
| --- | --- | --- |
| PASS | Requirement satisfied with sufficient confidence | Recorded |
| FAIL | Requirement violated | Creates or updates a finding; enters remediation |
| NOT_APPLICABLE | Requirement does not apply (e.g., no video on page) | Recorded; excluded from score |
| INCONCLUSIVE | Automation could not decide with sufficient confidence | Recorded and reported separately; never blocks the pipeline; optional review queue; excluded from pass-rate but shown in coverage |

This keeps the system fully autonomous while remaining honest: low-confidence guesses are never presented as facts. Thresholds can be configured per rule class.


## 13.2 Finding Engine

Each unique failure becomes a finding with an ID such as A11Y-2026-000341 and a stable fingerprint:

fingerprint = hash(rule_id + normalized_selector + template_or_component_id)

The fingerprint de-duplicates the same issue repeated across pages (e.g., a header defect appearing on 140 pages becomes one finding with 140 occurrences) and makes regression detection exact. Findings can be grouped by component/template so one fix resolves many occurrences.


| Finding field | Description |
| --- | --- |
| Finding ID / fingerprint | Unique identifier and stable hash |
| Standard / criterion / level | Traceability to the requirement and rule version |
| Severity / confidence | Impact and decision confidence; decision source (deterministic or AI) |
| URLs / element / occurrences | Where it occurs and how often |
| Description / evidence / root cause | What is wrong and why |
| Recommendation / remediation status | Proposed fix and its lifecycle state |
| First detected / last seen / resolved | Lifecycle and regression tracking |


## 13.3 Severity Engine


| Severity | Meaning |
| --- | --- |
| Critical | Prevents access to important functionality |
| High | Significant accessibility barrier |
| Medium | Material accessibility issue |
| Low | Minor accessibility issue |

Severity is computed from a weighted function rather than set arbitrarily: WCAG level, user impact (blocks task vs. degrades), whether the affected element is on a critical journey (login, checkout, navigation), number of pages and occurrences, and the disability groups affected. The weights are configuration and are documented in each report.


## 13.4 Compliance Score

To avoid misleading numbers the platform defines the headline metric as:

Automated pass rate = PASS / (PASS + FAIL)    over applicable, decided checks

Automated coverage  = criteria with >=1 executed automated test / criteria in target level

Both values are always displayed together, along with the INCONCLUSIVE count.


# 14. AI Remediation Engine


## 14.1 Inputs and Outputs


| Input | Output |
| --- | --- |
| Failed requirement and finding | Root cause |
| DOM, CSS, relevant JavaScript | Recommended change |
| Detected framework | Before / after code |
| Evidence package | Implementation instructions |
| Site-specific design system or conventions (if provided) | Validation criteria (which checks must pass) |


## 14.2 Framework Detection

The platform identifies the technology stack (HTML, React, Next.js, Vue, Angular, PHP, WordPress, Django, and others) from response headers, markup signatures, bundle fingerprints and, when available, repository files. Remediation prompts then include framework-specific conventions so fixes use the idiomatic approach (for example, a component prop in React rather than raw DOM manipulation).


## 14.3 Remediation Modes

Each website is configured with exactly one mode, selectable by policy:


| Mode | Behaviour | Default |
| --- | --- | --- |
| 1 — Recommend | Generate root cause, instructions and before/after snippets. No source access required. | Sites without repository access |
| 2 — Pull request | Generate a diff, validate in sandbox, open a pull request on a branch with evidence attached. | Sites with repository access |
| 3 — Auto-apply to staging | As mode 2, then merge to a staging branch/environment when all gates pass. | Opt-in per site policy |


| Hard rule No mode writes directly to production. Any production deployment follows the organization's existing release process. |
| --- |


## 14.4 Automatic Patch Generation

Finding -> locate source file(s) -> AI generates unified diff

-> validate diff -> apply in sandbox -> build

The AI must output a patch/diff, not file replacements:

- <img src="ceo.jpg">

+ <img src="ceo.jpg" alt="John Smith, Chief Executive Officer">

Locating source from the rendered page is a distinct problem: the platform maps DOM nodes back to source through source maps, component names, data attributes injected in development builds, and text/attribute search in the repository. If a reliable mapping cannot be found, the finding stays in Mode 1 (recommendation only) rather than guessing.


### Patch policy

- Maximum files and lines changed per patch (configurable); path allowlist and denylist (e.g., never touch CI configuration, secrets, lockfiles).
- No new dependencies, no changes to build scripts, no network calls introduced.
- Patch must apply cleanly and pass linting and the project's existing tests.

## 14.5 Validation Engine

Patch -> build -> start app in sandbox -> Playwright re-crawl of affected pages

-> deterministic + behavioral + AI re-test

-> compare BEFORE vs AFTER

A remediation succeeds only if all of the following hold:

- The target check changes from FAIL to PASS on every occurrence in scope.
- No previously PASS check on the tested pages changes to FAIL (regression guard).
- Project build and existing automated tests still pass.
- Optional visual-regression diff stays within a configured tolerance, to catch unintended layout changes.
BEFORE   WCAG 1.1.1 -> FAIL

AFTER    WCAG 1.1.1 -> PASS     (no new failures)   => remediation recorded


## 14.6 Automatic Retry

Attempt 1 -> FAIL -> failure evidence returned to Qwen -> Attempt 2 -> retest

Attempt 2 -> FAIL -> ... -> Attempt 3 -> FAIL -> AUTOMATED_REMEDIATION_FAILED

MAX_REMEDIATION_ATTEMPTS = 3 (configurable). Each retry receives the failed diff, the build/test output and the new evidence. If all attempts fail, the finding is marked AUTOMATED_REMEDIATION_FAILED and the system still reports the problem with the best proposed alternatives and all attempt logs.


# 15. Continuous Monitoring and Regression Detection


## 15.1 Scan Schedules


| Trigger | Use |
| --- | --- |
| After every deployment (webhook / CI) | Fast targeted scan of changed pages and critical journeys |
| Daily | Full scan on a configurable budget; standards polling |
| Weekly / monthly | Deep scans including expensive AI and vision tests |
| Manual | On demand |

Recommended enterprise configuration: standards daily; websites after every deployment plus a daily full scan.


## 15.2 Regression Detection

Because findings carry stable fingerprints, comparing two scans yields exact sets of new, resolved and persisting findings. Comparison must normalize for crawl differences (a new page is not a regression in an old page).


| Metric | Yesterday | Today |
| --- | --- | --- |
| Pages | 120 | 123 |
| Checks executed | 920 | 951 |
| Failures | 32 | 47 |
| Critical | 2 | 7 |

Example output: 15 new accessibility regressions, attributed to a deployment ID/commit (via the CI webhook) or to a specific page and template. Notifications are sent via email, Slack/Teams webhook or ticket creation, and CI integration can optionally fail a build when regressions of configured severity appear.


# 16. User Interface


## 16.1 Dashboard


| Section | Content |
| --- | --- |
| Overview | Automated pass rate and coverage, pages scanned, checks executed, passed, failed, inconclusive, critical and high issues |
| WCAG principles | Perceivable, Operable, Understandable, Robust breakdown |
| Trends | Compliance over time, new, resolved and regression findings, mean time to remediate |
| Findings | Filter by severity, criterion, component, page, remediation status |
| Remediation | Open PRs, success rates, failed attempts |
| Coverage and quality | Automated coverage per criterion, INCONCLUSIVE rate, rule-set and model versions used |


## 16.2 Finding Detail Page

A11Y-2026-000341          WCAG 1.1.1  |  Level A  |  Severity: High

URL: /about   Element: .hero-image   Occurrences: 1   Decision: AI (0.96)

---------------------------------------------------------------------

PROBLEM        Image has no meaningful text alternative.

EVIDENCE       [DOM]  [Screenshot]  [Accessibility tree]

ROOT CAUSE     Component <Hero> omits alt prop.

RECOMMENDED    Add meaningful alternative text.

BEFORE         <img src="ceo.jpg">

AFTER          <img src="ceo.jpg" alt="John Smith, Chief Executive Officer">

VALIDATION     Rule passed after remediation; no regressions (attempt 1 of 3)

PR             #482 (open)


# 17. Data, API and Quality Architecture


## 17.1 Database Architecture

tenants -> users

tenants -> websites -> website_verifications

websites -> pages -> page_snapshots

websites -> audits (scans) -> audit_results (checks)

audit_results -> findings <-> evidence

findings -> remediations -> remediation_attempts -> validations

standards -> requirements -> rules -> rule_versions -> rule_sets

model_runs  (every LLM call: model, prompt_version, input hash, output, latency)

audit_log   (every privileged action)

Notable design points: audits reference a pinned rule_set version; findings are keyed by fingerprint and linked to many audit_results; evidence references object-storage URIs and content hashes; all tables carry tenant_id for isolation (row-level security recommended).


## 17.2 API


| Method | Endpoint | Purpose |
| --- | --- | --- |
| POST / GET | /api/websites, /api/websites/{id} | Register and read sites; trigger domain verification |
| POST / GET | /api/audits, /api/audits/{id} | Start and read audits (async; returns job ID) |
| GET | /api/audits/{id}/findings, /api/findings/{id} | List and read findings |
| GET | /api/audits/{a}/compare/{b} | Diff two audits (new, resolved, persisting) |
| GET | /api/standards, /api/standards/{id} | Standards and requirements |
| GET / POST | /api/rules, /api/rules/{id}/promote | Rule management and promotion |
| POST | /api/remediation/{finding_id} | Generate remediation (mode per site policy) |
| POST | /api/remediation/{id}/validate | Run validation |
| GET | /api/reports/{audit_id} | Report (HTML / PDF / JSON / SARIF-style export) |
| POST | /api/hooks/deployment | CI/CD deployment webhook triggers a scan |

Long-running operations are asynchronous; clients poll job status or receive webhooks. The API is versioned (/api/v1).


## 17.3 Suggested Project Structure

accessibility-platform/

backend/app/

main.py

api/            websites, audits, findings, standards, remediation, hooks

orchestration/  scheduler, tasks, workflows

crawler/        crawler, browser, discovery, safety (SSRF, verification)

accessibility/  axe_engine, keyboard, contrast, custom_rules

ai/             model_gateway, ollama_client, auditor, standards, remediation, prompts/

standards/      monitor, parser, extractor, rule_generator, promotion

decision/       decision_engine, severity, fingerprint

remediation/    analyzer, source_mapper, patcher, sandbox, validator

reports/        report_generator, pdf_generator

database/       models, migrations, database

frontend/src/     pages, components, services, App.jsx

rules/            wcag/, custom/

eval/             labeled_corpus/, act_cases/, harness

tests/

docker/

README.md


## 17.4 AI Evaluation Harness (new)

LLM behaviour changes with model, quantization, prompt and context. The platform therefore includes an evaluation harness that is part of the release process:

- A labeled corpus of pages and components with known violations and known passes, including adversarial cases (misleading alt text, hidden text, prompt-injection strings).
- The W3C ACT test cases as external ground truth for rule validation.
- Automatic computation of precision, recall, INCONCLUSIVE rate, latency and cost for every candidate model, prompt version or rule version.
- A release gate: a model, prompt or rule change is promoted only if metrics do not regress beyond tolerance.
- Golden-output tests run in CI with temperature 0 to detect unintended behavioural drift.

# 18. Performance, Security and Guardrails


## 18.1 Performance Strategy

Do not send entire websites to Qwen. Reduce inference load aggressively:

Crawler -> identify relevant element -> extract local context

-> run deterministic test -> ONLY THEN invoke AI

200 images -> deterministic filtering -> 23 candidates -> Qwen analyzes 23


| Need | Tool |
| --- | --- |
| Simple check | Python |
| Known accessibility rule | axe-core / custom rule |
| Contextual decision | Qwen (text) |
| Visual interpretation | Qwen (vision) |
| Complex remediation | Qwen (code-capable) |

Additional levers: cache AI decisions by content hash (identical element + context = reuse); evaluate each unique component once rather than per page; batch candidates per model call within context limits; run expensive AI tests on deeper scheduled scans rather than every deployment scan.


## 18.2 Security Requirements

The platform may access source repositories and authenticated websites, so security is critical.

- API authentication (OIDC/OAuth2), role-based access control, tenant isolation.
- Encrypted credentials and secrets in a secret manager; least-privilege repository tokens (scoped to a branch/PR).
- Sandboxed browser execution; restricted network egress; SSRF protection; domain verification.
- Repository isolation: ephemeral clones, no cross-tenant access.
- Audit logging of all privileged actions; logging of all model inputs and outputs with PII redaction.
- Prompt-injection resilience: page content treated as untrusted data; no tool execution driven by page text.
- No arbitrary shell commands from AI and no unrestricted filesystem access for AI.

| Rule Qwen must never directly execute commands. The AI may request an approved tool action; the backend validates it against an allowlist and executes it inside a sandbox. |
| --- |


## 18.3 AI Guardrail Chain

AI output

-> Schema validation

-> Rule validation (criterion and evidence refs exist)

-> Security validation (no commands, no secrets, no disallowed paths)

-> Patch validation (applies cleanly, within scope limits)

-> Build validation

-> Accessibility retest + regression guard

-> PR / staging delivery

Never: Qwen -> production. Always: Qwen -> structured patch -> backend validation -> sandbox -> build -> tests -> accessibility audit -> PR.


# 19. Non-Functional Requirements and Deployment


| Area | Requirement (initial) |
| --- | --- |
| Scalability | Horizontally scalable crawl/audit workers; AI throughput scales with GPU count; support at least 10,000 pages per site per full scan |
| Performance | Deterministic audit of a typical page ≤ 60 s (p95); AI step ≤ 30 s per candidate batch; deployment-triggered scan results within 30 minutes |
| Reliability | Idempotent, resumable jobs; retry with backoff; dead-letter queue; scan checkpointing so a worker crash does not restart a full scan |
| Reproducibility | Any audit reproducible from pinned rule-set, model, prompt versions and stored evidence |
| Observability | Metrics, traces and structured logs per job; model latency/cost dashboards; alerting on queue backlog and failure rates |
| Data governance | Configurable retention for evidence and logs; PII redaction; data stays on-premises when using local Ollama |
| Availability | Dashboard/API ≥ 99.5%; scanning degrades gracefully if AI workers are unavailable (deterministic results still produced; AI-dependent checks marked INCONCLUSIVE) |
| Accessibility of the platform | The dashboard itself must meet WCAG 2.2 AA |


### Deployment

Containerized with Docker; Docker Compose for development and a single node, Kubernetes for scale. GPU nodes host Ollama; browser workers run as non-root containers with seccomp profiles and no access to internal networks.


# 20. Development Roadmap

The roadmap is reordered from v1.0. Continuous monitoring is moved ahead of autonomous patching because it delivers value cheaply and produces the history needed to trust later automation. An evaluation harness is built alongside AI integration, not afterward. Each phase has an exit criterion.


| Phase | Scope | Exit criterion |
| --- | --- | --- |
| 0 — Foundations | Repo, CI, Docker, PostgreSQL schema, job queue, object storage, auth skeleton, observability baseline | A no-op job runs end to end through the queue with traces and logs |
| 1 — Core scanner | URL → Playwright → axe-core → database → basic dashboard; domain verification and crawler safety | A real website is scanned and findings with evidence are displayed |
| 2 — Custom engine | Keyboard, contrast, ARIA, forms, interactive components, accessibility tree, WCAG 2.2 criteria (target size, focus not obscured); finding fingerprints and grouping | Precision/recall measured against ACT cases; fingerprints stable across rescans |
| 3 — AI analysis + evaluation harness | Ollama/model gateway, Qwen structured output, decision engine with INCONCLUSIVE, labeled corpus, release gates | AI-assisted rules meet precision targets on the corpus; models selected by benchmark |
| 4 — AI remediation (recommend) | Root cause, framework detection, before/after code, instructions | Every finding has an actionable recommendation; reviewer-rated quality above threshold |
| 5 — Continuous monitoring | Scheduler, deployment webhooks, scan comparison, regression detection, notifications | Regressions attributed to a deployment within the latency target |
| 6 — Standards intelligence | Source monitor, extraction, requirement DB, rule generation, promotion pipeline (draft → shadow → active) | A standards change flows to a validated, shadow-tested rule automatically |
| 7 — Autonomous remediation | Source mapping, patch generation, sandbox build, regression guard, retries, PR delivery (modes 2 and 3) | ≥ 70% patch success on pilot repositories with zero production writes |


# 21. Worked Example

An organization registers https://example.com (domain ownership verified) with a connected source repository.


| Step | Event | Result |
| --- | --- | --- |
| 1 | Crawler discovers pages (template clustering applied) | 142 pages, 18 unique templates |
| 2 | Deterministic, behavioral and AI-assisted checks run | 3,842 checks executed |
| 3 | Decision engine outcomes | 3,496 PASS · 346 FAIL (raw) |
| 4 | AI analysis of contextual candidates | 42 semantic, 18 image-context and 11 keyboard issues identified |
| 5 | Fingerprint de-duplication groups 346 raw failures | 71 actionable findings |
| 6 | Remediation engine produces recommendations | 71 recommendations |
| 7 | Source mapping succeeds for source-controlled components | 39 patches generated (32 remain mode 1) |
| 8 | Patches built and re-audited in sandbox | 31 pass · 8 fail |
| 9 | Failed patches retried (up to 3 attempts) | 5 corrected · 3 remain unresolved |
| 10 | Pull requests opened with evidence for the 36 successful patches | 36 PRs awaiting normal review/release |

Final report: 346 original failed checks → 71 findings → 36 auto-remediated (delivered as PRs) → 35 findings remaining, each with a recommendation. Note: the "346" figure counts raw failed checks; the "71" figure counts de-duplicated findings. Reporting both avoids the ambiguity present in the earlier draft.


# 22. Risks and Mitigations


| Risk | Impact | Mitigation |
| --- | --- | --- |
| LLM false positives/negatives | Misleading audit results | Pre-filtering, confidence thresholds, INCONCLUSIVE state, evaluation harness, release gates |
| Model/prompt drift | Silent quality degradation | Pinned versions, golden-output tests, metric-gated promotion |
| Bad AI-generated rule goes live | Systemic wrong results across all scans | Rule promotion pipeline, ACT validation, shadow mode, auto-rollback |
| Incorrect or harmful patch | Broken UI or new barriers | Scope limits, regression guard, visual diff, PR review, no production writes |
| Prompt injection via page content | Manipulated decisions or tool misuse | Untrusted-data delimiting, no tool execution from page text, output validation |
| Crawler abuse / SSRF | Internal network exposure, legal exposure | Domain verification, address blocklists, egress control, rate limits |
| Over-claiming compliance | Legal and reputational risk | Coverage disclosure, wording policy, no certification claims |
| GPU capacity / latency | Slow scans, cost overruns | Pre-filtering, caching, batching, tiered scan depth, graceful degradation |
| Mapping rendered DOM to source fails | Low remediation automation rate | Source maps and component hints; fall back to Mode 1 |
| Authenticated-site credential exposure | Security incident | Secret manager, test accounts only, scoped tokens, audit logging |


# 23. Open Questions and Assumptions

- Hardware: available GPU memory determines the Qwen variants and concurrency; a benchmark is required before final selection.
- Tenancy: is the platform single-organization (internal) or multi-tenant? The data model assumes tenant isolation either way.
- Conformance target: WCAG 2.2 Level AA is assumed as the default; confirm whether AAA criteria or specific jurisdictional profiles are needed.
- Source access: which sites provide repository access, and which Git hosting platforms must be supported first?
- Authenticated journeys: which critical user journeys must be scripted, and how are test accounts provisioned?
- Reporting language: legal/compliance review of the wording used in reports and dashboards.
- Data retention: required retention periods for evidence, screenshots and model logs.

# 24. Final Product Definition

The platform consists of six autonomous engines operating as a closed loop:


| Engine | Function | Key safeguard |
| --- | --- | --- |
| 1. Standards Intelligence | Monitor → Extract → Understand → Promote rules | Rule promotion pipeline |
| 2. Audit Engine | Crawl → Test → Collect evidence | Immutable, reproducible evidence |
| 3. AI Analysis Engine | Context → Reason → Decide | Confidence thresholds, INCONCLUSIVE state |
| 4. Remediation Engine | Explain → Suggest → Generate patch | Scope limits, PR-based delivery |
| 5. Validation Engine | Apply → Build → Retest → Verify | Regression guard |
| 6. Continuous Monitoring | Schedule → Detect → Remediate → Notify | Fingerprint-based regression detection |


| Summary Use deterministic browser and accessibility testing for facts, Qwen for contextual reasoning and remediation, and an automated validation loop to verify every proposed fix. The result is a fully autonomous pipeline that is measurable, reproducible and safe to operate — and that reports honestly about what automation can and cannot establish. |
| --- |
