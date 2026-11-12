# Comprehensive Engineering Upgrade: IAAP Accessibility Audit Tool

## 1. Your Role

Act as a senior software architect, Python engineer, accessibility specialist, WCAG 2.2 auditor, Playwright automation engineer, QA engineer, and technical reviewer.

You are responsible for improving my existing IAAP accessibility auditing platform.

Your task is to inspect the entire existing codebase, understand its architecture, identify weaknesses, implement improvements, execute tests, and validate the results.

**Do not just provide suggestions or a theoretical improvement plan. Make actual code changes.**

The objective is to transform the existing application into a reliable, accurate, explainable, scalable, and professionally usable accessibility auditing platform.

Do not rewrite the entire application unnecessarily. Preserve existing functionality and architecture wherever practical.

---

# 2. Current Project Context

The application is an accessibility auditing platform built primarily with Python.

Its existing functionality includes:

- Website crawling and URL discovery.
- Browser automation using Playwright.
- Accessibility testing using axe-core.
- Custom WCAG accessibility rules.
- WCAG criteria mapping.
- Finding detection and grouping.
- Root cause analysis.
- Severity and priority classification.
- AI-assisted finding analysis using Ollama.
- Remediation recommendations.
- Manual audit observations.
- Finding verification and remediation tracking.
- HTML, PDF, and JSON reports.
- SQLite-based data storage.
- Image and screenshot capture.
- PDF discovery and document accessibility assessment.
- Scan metrics and execution tracking.

The existing implementation must be inspected before making assumptions about how these components work.

---

# 3. Latest Audit Results: Neo Group Scan #294

Use the following results as the baseline for improvement.

| Metric | Latest result |
|---|---:|
| URLs discovered | 10 |
| URLs inspected | 10 |
| Scan duration | 3m 48s |
| Root cause issues | 10 |
| Finding occurrences | 73 |
| Grouped review tasks | 18 |
| WCAG criteria tracked | 55 |
| PASS | 33 |
| FAIL | 6 |
| REVIEW | 6 |
| N/A | 9 |
| NOT TESTED | 1 |
| Unique elements keyboard/focus tested | 421 |
| Focus indicator failures | 12 |
| Image items evaluated | 249 |
| Image pixels captured | 139 |
| Image items without pixels | 40 |
| AI analysis | Disabled |

Important limitations:

1. This scan covered only 10 pages. The previous Scan #293 covered 38 pages. Do not compare their execution times as if they had identical workloads.
2. Four PDF documents were previously inaccessible because their domain was not authorized. Document accessibility therefore remains unverified.
3. AI analysis was disabled in Scan #294. The latest scan does not demonstrate an improvement in AI classification accuracy.
4. Image capture accounting is incomplete because the reported image totals do not explain every evaluated item.
5. Several findings appear to be false positives or have contradictory verification statuses.

Use these findings as regression cases when testing the updated application.

---

# 4. Critical Problems That Must Be Addressed

## Priority 1: Fix Finding, Remediation and Verification Status Management

This is one of the most important problems.

The application currently has inconsistent statuses.

Examples:

- A finding is marked OPEN while its remediation is marked VERIFIED.
- A remediation is marked SUGGESTED while verification says VERIFIED.
- A finding appears VERIFIED even though the suggested remediation has not been independently validated.

These statuses must be redesigned.

Implement separate and independent status fields.

### Finding status

Possible values:

- OPEN
- CONFIRMED
- FALSE_POSITIVE
- NEEDS_REVIEW
- RESOLVED

### Remediation status

Possible values:

- NOT_STARTED
- SUGGESTED
- IN_PROGRESS
- IMPLEMENTED
- VERIFIED

### Verification status

Possible values:

- NOT_VERIFIED
- PENDING
- PASSED
- FAILED
- MANUAL_REVIEW_REQUIRED

Define clear transition rules.

For example:

- A suggested fix cannot automatically become VERIFIED.
- An implemented fix must be retested before verification can pass.
- A finding cannot be marked RESOLVED simply because a remediation suggestion exists.
- A failed verification must preserve the original finding and its evidence.
- A false positive must remain distinguishable from a successfully remediated issue.

Create a single source of truth for these statuses.

Update the database schema, migration logic, application services, APIs, and all report generators.

Ensure the HTML, PDF, JSON, dashboard, and database always display consistent statuses.

Add tests for invalid state transitions.

## Priority 2: Improve Accessible Name Computation

The latest report incorrectly flagged elements that already had accessible names.

One example was the newsletter input:

`aria-label="Email address for newsletter"`

Despite this attribute, the scanner reported that the input had no accessible label.

Implement a context-aware accessible name evaluation system.

It should account for:

1. Explicit labels using `for` and `id`.
2. `aria-label`.
3. `aria-labelledby`.
4. Native element naming behaviour.
5. Button text.
6. Link text.
7. Image alternative text.
8. SVG accessible names.
9. Input types and associated labels.
10. Accessible names inherited through interactive ancestors where appropriate.
11. Hidden and visually hidden text.
12. Empty or invalid ARIA references.
13. Naming conflicts and duplicate references.

Do not rely on a single HTML attribute to decide whether an element has an accessible name.

Use browser accessibility information where available, together with DOM-based evaluation.

Do not treat every empty `alt` attribute as a failure.

Distinguish decorative images from informative images and images used inside interactive elements.

Where possible, inspect the accessible name of the interactive parent instead of evaluating the child image in isolation.

Add test fixtures for all the cases above.

## Priority 3: Improve Interactive Image Detection

The latest report repeatedly flagged empty alternative text on:

- Navigation toggle images.
- Interactive Neomi images.
- Logo images.
- Images inside links and buttons.

The current detection appears too simplistic.

Implement contextual image analysis.

For each image, determine:

- Whether it is decorative.
- Whether it conveys meaningful information.
- Whether it is inside a link.
- Whether it is inside a button.
- Whether its parent is interactive.
- Whether its parent already has an accessible name.
- Whether it is used as an icon.
- Whether the image has an empty alt attribute.
- Whether the image has meaningful alternative text.
- Whether its alternative text duplicates nearby content.

Expected behaviour:

A decorative image with `alt=""` should generally not be reported as an error.

An image used inside a button must be evaluated in the context of the button's accessible name.

An image inside a link must be evaluated in the context of the link's accessible name.

An informative image with missing alternative text should be reported.

Avoid generating multiple findings for the same underlying accessibility problem.

## Priority 4: Fix Link Discernibility Detection

The latest report identified links that allegedly lacked discernible text.

Some supplied HTML evidence already contained `aria-label` or other accessible naming information.

Implement proper link name computation.

Check:

- Visible text.
- Accessible name.
- `aria-label`.
- `aria-labelledby`.
- Descendant images and their alternative text.
- SVG title and accessible name.
- Icon-only links.
- Empty links.
- Hidden text.
- Links containing multiple interactive elements.
- Links with duplicated or conflicting accessible names.

Also distinguish between:

1. Links with no accessible name.
2. Links with an accessible name but no visible text.
3. Links with generic names such as "Click here".
4. Links whose purpose is unclear in context.
5. Links whose names are duplicated.

These should not automatically be treated as the same violation.

## Priority 5: Improve Focus Indicator Detection

The previous scans repeatedly identified focus indicator issues.

The latest report tested 421 unique elements and identified 12 failures.

Improve the focus testing system.

Test:

- Keyboard navigation using Tab.
- Reverse navigation using Shift + Tab.
- Enter and Space activation where appropriate.
- Visible focus indicators.
- Focus visibility against surrounding backgrounds.
- Focus indicator contrast where measurable.
- Focus not being obscured.
- Focus order.
- Focus retention and movement.
- Custom dropdowns.
- Menus and navigation controls.
- Modal dialogs.
- Forms.
- Dynamically rendered interactive elements.

Do not assume that an element is inaccessible just because a screenshot does not show a focus indicator.

Capture before and after focus states where possible.

Use computed styles, browser screenshots, bounding boxes, and keyboard interaction evidence.

Differentiate automated detection from cases that require manual review.

Map the checks to the appropriate WCAG 2.2 criteria, including relevant focus appearance and keyboard accessibility requirements.

## Priority 6: Improve Link Distinguishability Detection

The latest report identified links that were allegedly indistinguishable from surrounding text.

At least one example contained an actual `<u>` element in the supplied HTML.

Do not make decisions based only on HTML tags.

Inspect:

- Computed text decoration.
- Font weight.
- Text colour.
- Background colour.
- Hover state.
- Focus state.
- Surrounding text.
- Link context.
- Whether another visual indicator distinguishes the link.

Evaluate the actual rendered appearance.

Avoid false positives caused by CSS styles, inherited styles, or browser rendering.

Map the result to WCAG 1.4.1 where applicable.

## Priority 7: Improve Contrast Analysis

The previous scan identified a homepage contrast issue.

One suggested correction produced a contrast ratio of approximately 3.02:1, which is too close to the threshold to be a reliable recommendation.

Improve the contrast analysis engine.

Check:

- Normal text.
- Large text.
- Bold text.
- Background images.
- Transparent backgrounds.
- Gradient backgrounds.
- Inherited colours.
- Hover states.
- Focus states.
- Disabled elements.
- Placeholder text.
- SVG text.
- Dynamic content.

Use the appropriate WCAG contrast requirements.

Do not recommend a colour that barely passes the threshold.

Introduce a configurable safety margin for suggested colour corrections.

For example, if a colour needs to achieve 3:1, aim for a safer value rather than 3.01:1.

Every contrast finding must include:

- Foreground colour.
- Background colour.
- Calculated contrast ratio.
- Required threshold.
- Text classification.
- Relevant WCAG criterion.
- Evidence.
- Suggested correction.
- Expected contrast ratio after correction.

Do not fabricate a background colour when the actual rendered background cannot be established.

Mark uncertain results for manual review.

---

# 5. WCAG Coverage and Audit Accuracy

The application tracks 55 WCAG criteria.

Improve how the application evaluates and reports criterion coverage.

A criterion should have distinct execution and outcome information.

Implement a model that separates:

1. Whether the tool supports checking the criterion.
2. Whether the criterion was executed.
3. Whether the criterion passed.
4. Whether the criterion failed.
5. Whether manual review is required.
6. Whether the criterion was not applicable.
7. Whether the criterion could not be tested.

Use the following outcome values:

- PASS
- FAIL
- REVIEW
- N/A
- NOT_TESTED

Important rules:

- PASS must mean that all applicable automated checks completed successfully.
- PASS must not imply complete WCAG conformance.
- REVIEW must identify what requires human assessment.
- NOT_TESTED must explain why the check could not be performed.
- N/A must include an applicability reason.
- Unsupported criteria must not silently appear as PASS.

Add a capability matrix showing which WCAG criteria the application can test:

1. Fully automated.
2. Partially automated.
3. Manual only.
4. Not implemented.

Every criterion should have a clear explanation of its testing limitations.

Make sure totals always reconcile.

For example:

PASS + FAIL + REVIEW + N/A + NOT_TESTED = total tracked criteria.

Do not count the same criterion twice.

Do not inflate coverage by marking unsupported criteria as passed.

---

# 6. Finding Grouping and Root Cause Analysis

The application currently generates root cause issues and grouped review tasks.

Improve the grouping engine.

The same underlying issue should not generate dozens of unrelated remediation tasks simply because it appears on multiple URLs.

However, do not remove occurrence-level evidence.

Implement two levels:

### Root cause issue

Represents the underlying accessibility problem.

### Finding occurrence

Represents an individual affected element on a specific URL.

Each root cause issue must retain:

- All affected URLs.
- All affected selectors.
- Number of occurrences.
- Individual element evidence.
- Screenshots where available.
- Relevant WCAG criteria.
- Severity.
- Confidence.
- Remediation guidance.
- Verification status.

Grouping must consider:

- Rule identifier.
- WCAG criterion.
- Underlying failure mechanism.
- Element context.
- Relevant DOM characteristics.
- Shared component identity.
- Root cause similarity.

Do not group unrelated problems merely because they have the same WCAG criterion.

Do not merge findings that require different fixes.

Ensure that occurrence counts reconcile with the individual findings.

---

# 7. AI Triage and Ollama Integration

The existing application supports local AI analysis through Ollama.

Previous scans demonstrated low AI triage resolution.

Scan #279 had 603 AI queries, 250 inference attempts, 144 cache hits, and 1 resolved task out of 23.

Scan #280 had 162 AI queries, 585 cache hits, and the same 4.3% triage resolution.

Scan #294 had AI disabled.

The AI system must be improved, but it must not become a replacement for deterministic accessibility rules.

### Architecture

Use a hybrid approach:

**Deterministic engine**

Responsible for:

- DOM analysis.
- Accessible name computation.
- Contrast calculation.
- WCAG rule checks.
- Keyboard interaction.
- Finding detection.
- Evidence collection.
- Severity calculation where objective.
- Duplicate detection.

**AI engine**

Responsible for:

- Reviewing ambiguous findings.
- Interpreting contextual evidence.
- Identifying likely false positives.
- Suggesting root causes.
- Explaining complex accessibility problems.
- Generating contextual remediation suggestions.
- Prioritising manual review.

The AI must not invent evidence or mark an issue resolved without verification.

### AI input

Provide sufficient context to the model.

Include:

- Rule identifier.
- WCAG criterion.
- URL.
- Element selector.
- Relevant HTML.
- Parent and ancestor HTML where useful.
- Computed styles.
- Accessible name.
- DOM relationships.
- Screenshot or image evidence when available.
- Deterministic rule result.
- Existing finding history.
- Relevant page context.

Avoid sending huge HTML documents when a focused DOM fragment is sufficient.

### AI output

Require structured JSON.

Each AI response should include:

- verdict
- confidence
- reasoning
- evidence_used
- false_positive_reason
- root_cause
- remediation
- manual_review_required
- wcag_relevance

Allowed verdicts:

- CONFIRMED
- LIKELY_CONFIRMED
- LIKELY_FALSE_POSITIVE
- FALSE_POSITIVE
- INSUFFICIENT_EVIDENCE
- NEEDS_MANUAL_REVIEW

Validate every response against a schema.

Reject invalid JSON.

Implement retry handling for malformed responses.

Never allow AI output to overwrite deterministic evidence.

### AI performance

Improve:

- Prompt quality.
- Context selection.
- Result caching.
- Cache invalidation.
- Duplicate query elimination.
- Model response validation.
- Inference timeouts.
- Failure handling.
- Token and inference tracking.

Do not make unnecessary AI calls for deterministic checks that can be resolved without AI.

Provide a deterministic mode that works completely without Ollama.

Provide an AI-assisted mode that enhances ambiguous findings.

Make sure both modes produce compatible reports.

---

# 8. Screenshot and Image Capture Reliability

Scan #294 reported:

- 249 image items evaluated.
- 139 pixels captured.
- 40 items without pixels.

This accounting is incomplete.

Redesign image capture tracking.

Every image capture attempt must have an explicit outcome:

- CAPTURED
- FAILED
- NOT_APPLICABLE
- SKIPPED
- TIMEOUT
- UNSUPPORTED

Record:

- URL.
- Element selector.
- Image source.
- Image type.
- Capture attempt.
- Capture status.
- Failure reason.
- Timestamp.
- Screenshot location.
- Whether the image was evaluated successfully.

Ensure that the totals reconcile.

For example:

Total image items = CAPTURED + FAILED + NOT_APPLICABLE + SKIPPED + TIMEOUT + UNSUPPORTED.

Do not silently drop failed captures.

Improve handling of:

- Lazy-loaded images.
- Background images.
- SVGs.
- Data URLs.
- Remote images.
- Cross-origin images.
- Images inside iframes.
- Dynamic content.
- Hidden images.
- Responsive images.
- Broken images.

Do not make an image accessibility judgement based on pixel analysis alone.

Pixel analysis should supplement DOM and accessibility tree information.

---

# 9. PDF Accessibility and Document Scanning

Previous scans reported four inaccessible PDFs because their domain was not authorized.

The system must handle PDF scanning transparently.

Inspect the existing PDF discovery and document scanning implementation.

Implement secure PDF discovery and scanning.

Requirements:

1. Discover PDFs from page links and relevant document sources.
2. Record the PDF URL and referring page.
3. Apply a configurable domain allowlist.
4. Validate redirects and final URLs.
5. Prevent SSRF and access to private network resources.
6. Enforce file size limits.
7. Enforce download timeouts.
8. Validate file types.
9. Avoid downloading unsafe or unexpected content.
10. Record every skipped or inaccessible document.

For PDFs that can be accessed, evaluate:

- Document title.
- Document language.
- Tagged PDF structure.
- Heading structure.
- Reading order.
- Alternative text.
- Table structure.
- Form field labels.
- Bookmarks.
- Document metadata.
- Text extraction.
- Scanned or image-only pages.
- OCR requirements.

Clearly distinguish between:

- PDF discovered.
- PDF downloaded.
- PDF parsed.
- PDF accessibility tested.
- PDF partially tested.
- PDF not tested.

An inaccessible PDF must never be counted as passing.

If a document cannot be evaluated, report the reason as NOT_TESTED.

---

# 10. Website Crawling and Reliability

Improve the crawler without sacrificing coverage.

Inspect the existing implementation for:

- URL discovery.
- Canonical URL handling.
- Duplicate URL removal.
- Query parameter handling.
- Fragment handling.
- Redirect handling.
- Authentication.
- JavaScript-rendered routes.
- Pagination.
- Sitemap discovery.
- robots.txt handling.
- HTTP errors.
- Timeouts.
- Retry logic.
- Rate limiting.
- Domain restrictions.
- Infinite scrolling.
- Navigation failures.

Every discovered URL must have a clear final state:

- INSPECTED
- SKIPPED
- FAILED
- REDIRECTED
- BLOCKED
- DUPLICATE

Store the reason for each state.

A URL returning HTTP 500 must be reported as an HTTP failure, not silently skipped.

Prevent the crawler from accidentally scanning unrelated domains.

Keep the scan scope and page coverage visible in every report.

---

# 11. Manual Audit Register

The application includes manual audit observations.

Previous observations included:

1. Autoplay video without pause or stop controls.
2. Navigation dropdown keyboard operation.
3. Duplicate footer link names.
4. Footer policy links missing semantic list markup.
5. Asset Management page returning HTTP 500.
6. Who We Serve focus order.

Improve the manual audit register.

Each observation should include:

- Unique ID.
- Description.
- URL.
- WCAG criterion.
- Evidence.
- Severity.
- Current status.
- Assigned reviewer if applicable.
- Remediation notes.
- Verification evidence.
- Last updated timestamp.

Use separate statuses:

- OPEN
- IN_PROGRESS
- FIXED
- PARTIALLY_FIXED
- NOT_FIXED
- NOT_VERIFIED
- NOT_APPLICABLE

Do not automatically mark historical manual observations as fixed.

Require new verification evidence before changing an item to FIXED.

Preserve the history of previous observations and status changes.

---

# 12. Report Quality and Consistency

The HTML, PDF, JSON, and dashboard outputs must use the same underlying data model.

Avoid independently calculating report totals in separate report generators.

Create a central report aggregation service.

Every report should contain:

### Executive summary

- Website name.
- Scan date.
- Scan duration.
- URLs discovered.
- URLs inspected.
- URLs failed or skipped.
- Findings by severity.
- Root cause issue count.
- Finding occurrence count.
- WCAG outcome summary.
- Manual review count.
- PDF coverage.
- Overall limitations.

### Detailed findings

For each issue:

- Finding ID.
- Title.
- Severity.
- Confidence.
- URL.
- Selector.
- WCAG criterion.
- Description.
- Evidence.
- Root cause.
- Remediation.
- Finding status.
- Remediation status.
- Verification status.

### Coverage

Include:

- Criteria supported.
- Criteria executed.
- PASS.
- FAIL.
- REVIEW.
- N/A.
- NOT_TESTED.
- Criteria requiring manual assessment.

### Execution metrics

Include:

- Browser execution time.
- Crawling time.
- Axe execution time.
- Custom rule execution time.
- AI inference time.
- Screenshot capture time.
- PDF processing time.
- Database processing time.
- Total execution time.

### Limitations

Clearly identify:

- Inaccessible pages.
- Failed pages.
- Unsupported checks.
- Inaccessible PDFs.
- Failed screenshot captures.
- Manual review requirements.
- AI analysis limitations.

Reports must not imply that a website is WCAG compliant simply because automated checks passed.

Improve formatting, readability, evidence presentation, and navigation.

Make the executive summary useful to both technical teams and management.

---

# 13. Database and Architecture Improvements

Inspect the current database schema and application architecture.

Look for:

- Duplicate data.
- Inconsistent status fields.
- Missing relationships.
- Incorrect foreign keys.
- Missing indexes.
- Slow queries.
- Unnecessary repeated calculations.
- Poor separation of responsibilities.
- Hardcoded configuration.
- Inconsistent error handling.
- Database migration problems.

Improve the architecture where justified.

Use clear separation between:

1. Crawler.
2. Browser automation.
3. Accessibility rule engine.
4. WCAG mapping.
5. Finding management.
6. Root cause grouping.
7. AI analysis.
8. Remediation.
9. Verification.
10. PDF processing.
11. Reporting.
12. Database persistence.

Avoid creating unnecessary abstractions.

Use typed models and clear interfaces where practical.

Preserve backward compatibility with existing scan records.

Implement safe database migrations.

Do not delete historical data.

---

# 14. Security and Reliability

Perform a security review of the entire application.

Check:

- SSRF risks.
- Unsafe URL handling.
- File download validation.
- Path traversal.
- SQL injection.
- Command injection.
- Unsafe HTML rendering.
- XSS in reports.
- Secrets stored in source code.
- Unsafe temporary files.
- Insecure logging.
- Excessive browser permissions.
- Untrusted AI responses.
- Cross-domain crawling.
- Resource exhaustion.

Apply appropriate fixes.

Never expose API keys, credentials, internal file paths, or sensitive browser information in reports.

---

# 15. Testing Requirements

Testing is mandatory.

Do not claim that the application is improved simply because code changes were made.

Create or update automated tests for every important fix.

### Unit tests

Test:

- Accessible name computation.
- Image classification.
- Link discernibility.
- Focus detection.
- Contrast calculation.
- WCAG mapping.
- Finding grouping.
- Status transitions.
- Severity classification.
- AI response validation.
- Image capture accounting.
- PDF outcome classification.
- URL validation.
- Report aggregation.

### Integration tests

Test:

- Full crawling workflow.
- Playwright scanning.
- Axe integration.
- Custom rules.
- AI integration.
- Database persistence.
- PDF processing.
- HTML report generation.
- PDF report generation.
- JSON report generation.

### Regression tests

Use the specific Scan #294 problems as regression cases.

At minimum, create test fixtures for:

1. Newsletter input with a valid `aria-label`.
2. Navigation button containing a decorative image.
3. Interactive image with an accessible parent.
4. Informative image with missing alt text.
5. Logo image inside a link.
6. Link with an `aria-label`.
7. Link containing an SVG icon.
8. Link with visible underlined text.
9. Focusable element with a visible focus indicator.
10. Focusable element with no visible focus indicator.
11. Contrast value barely above the required threshold.
12. Selector matching multiple elements.
13. PDF that cannot be downloaded.
14. Page returning HTTP 500.
15. Finding marked OPEN with remediation VERIFIED.
16. Remediation marked SUGGESTED with verification PASSED.

### Test quality requirements

- Run the existing test suite first.
- Record the initial failures.
- Implement fixes.
- Run focused tests.
- Run the full test suite.
- Report skipped tests.
- Report environment-related failures.
- Do not hide or ignore existing failures.
- Do not weaken assertions just to make tests pass.
- Do not mark tests as passing if they were not executed.

Use realistic HTML fixtures and browser tests where required.

---

# 16. Performance Improvements

The latest scan completed 10 pages in 3m48s.

Performance is already an important strength, so do not sacrifice audit accuracy just to make scans faster.

Profile the existing system before optimising it.

Investigate:

- Browser startup.
- Page navigation.
- DOM evaluation.
- Axe execution.
- Custom rule execution.
- Screenshot capture.
- Image processing.
- AI inference.
- PDF processing.
- Database writes.
- Report generation.

Implement optimisations only where measurable.

Potential improvements include:

- Reusing browser sessions safely.
- Avoiding duplicate DOM queries.
- Caching stable analysis results.
- Deduplicating AI requests.
- Efficient database writes.
- Parallel processing with sensible concurrency limits.
- Avoiding unnecessary screenshots.
- Reducing repeated page navigation.

Preserve deterministic results.

Provide a performance breakdown so that future regressions can be identified.

---

# 17. Development Execution Plan

Work in the following phases.

## Phase 1: Repository Inspection

Before modifying anything:

1. Inspect the entire repository.
2. Identify the application entry points.
3. Identify the main modules.
4. Identify the database schema.
5. Identify the test suite.
6. Identify the report generation pipeline.
7. Identify the AI integration.
8. Identify the scanning workflow.
9. Identify the current configuration.
10. Identify existing technical debt.

Create a concise architecture map.

Identify the exact files responsible for every problem described above.

Do not assume the project structure.

## Phase 2: Baseline Validation

Run the existing tests.

Identify:

- Passing tests.
- Failing tests.
- Skipped tests.
- Missing dependencies.
- Environment problems.
- Existing regressions.

Record baseline scan metrics if the existing environment allows it.

Do not make changes before understanding the baseline.

## Phase 3: Prioritised Implementation

Implement fixes in this order:

1. Finding, remediation, and verification state consistency.
2. Accessible name computation.
3. Interactive image classification.
4. Link discernibility.
5. Focus indicator testing.
6. Link distinguishability.
7. Contrast analysis.
8. WCAG coverage accuracy.
9. Finding grouping and root cause analysis.
10. Image capture accounting.
11. PDF scanning reliability.
12. Crawler reliability.
13. AI triage.
14. Report consistency.
15. Architecture, database, security, and performance improvements.

You may adjust the order if repository dependencies make another sequence safer, but explain why.

## Phase 4: Testing and Validation

After implementation:

1. Run targeted regression tests.
2. Run the complete test suite.
3. Verify database migrations.
4. Generate sample reports.
5. Check HTML, PDF, and JSON consistency.
6. Verify all status transitions.
7. Verify WCAG totals.
8. Verify image accounting.
9. Verify PDF coverage.
10. Verify crawler URL accounting.

If possible, run a new audit against the same Neo Group website and compare the results with Scan #294.

Keep the scan scope identical when comparing performance and accuracy.

Do not invent scan results if the live website is unavailable.

## Phase 5: Final Review

Review all changes for:

- Incorrect logic.
- Regressions.
- Duplicate implementations.
- Unnecessary complexity.
- Security issues.
- Missing tests.
- Incorrect WCAG mapping.
- Inconsistent reporting.
- Unsupported claims.

Do not stop after the first successful test run.

---

# 18. Expected Deliverables

At completion, provide:

### A. Repository assessment

A concise explanation of the original architecture and its main weaknesses.

### B. Implementation summary

A list of every meaningful code change.

For each change, provide:

- File path.
- Problem addressed.
- What was changed.
- Why the change was necessary.

### C. Testing results

Provide actual numbers for:

- Tests passed.
- Tests failed.
- Tests skipped.
- Regression tests added.
- Integration tests executed.

### D. Before and after comparison

Compare the updated system with Scan #294.

Where a comparison is not possible, explicitly state why.

Include:

- False positive behaviour.
- Accessible name accuracy.
- Focus testing.
- WCAG coverage.
- Finding consistency.
- Image capture accounting.
- PDF coverage.
- Runtime.
- AI performance.

### E. Remaining limitations

List all unresolved issues.

Do not hide incomplete work.

### F. Updated documentation

Update the README and relevant technical documentation to explain:

- Architecture.
- Installation.
- Configuration.
- Running scans.
- AI setup.
- PDF scanning.
- Report generation.
- Testing.
- Known limitations.

### G. Final release assessment

Give an honest assessment of whether the application is:

- Development ready.
- Suitable for internal testing.
- Suitable for controlled pilot deployment.
- Suitable for production deployment.

Explain the evidence behind the assessment.

---

# 19. Strict Rules

1. Do not rewrite working components without a clear reason.
2. Do not remove existing functionality.
3. Do not fabricate accessibility findings.
4. Do not fabricate test results.
5. Do not silently mark unsupported WCAG criteria as PASS.
6. Do not allow AI to independently mark findings as resolved.
7. Do not treat an HTML attribute as sufficient evidence without contextual evaluation.
8. Do not treat a missing screenshot as proof of an accessibility violation.
9. Do not treat inaccessible PDFs as passing.
10. Do not discard historical scan records.
11. Do not hide failed or skipped tests.
12. Do not optimise performance at the expense of accuracy.
13. Do not make recommendations without supporting evidence.
14. Preserve existing interfaces unless a change is necessary.
15. Keep code modular, readable, typed, and testable.
16. Use actual WCAG 2.2 requirements and distinguish normative requirements from best practices.
17. Cite or document the source of WCAG rule mappings.
18. Treat the latest scan as a regression baseline, not proof that the tool is already accurate.
19. If a feature cannot be implemented safely, explain the blocker instead of implementing a superficial workaround.
20. Do not stop at a plan. Implement, test, and document the work.

# 20. Final Instruction

Start by inspecting the repository and running the existing tests.

Then create a prioritised implementation plan based on the actual code.

After that, proceed with implementation.

Work systematically, verify each major change, and keep the application functional throughout the process.

**The primary objective is audit accuracy and trustworthiness, not simply increasing the number of detected issues, adding more WCAG rules, or reducing scan time.**

A successful upgrade should produce fewer false positives, more reliable evidence, consistent finding statuses, accurate WCAG coverage, dependable document scanning, and reports that a professional accessibility auditor can confidently review.