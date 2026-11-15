# Pre-Audit Tool — Remediation Spec

**Derived from:** review of `neo_full_ai_report.pdf` (Scan #297, 2026-11-13, target `https://www.neo.group/`)
**Audience:** AI code runner / engineer working on the automated WCAG 2.2 pre-audit tool
**Overall completion estimate:** **58 %** (breakdown in §9)

---

## 0. How to read this document

Every change has:

- **ID** — stable reference (`C` = correctness blocker, `R` = reporting integrity, `H` = heuristic gap / false positive, `A` = AI pipeline, `W` = wording/legal)
- **Priority** — P0 (ships wrong answers; fix first) → P3 (polish)
- **Evidence** — the exact place in Scan #297 where the defect is visible
- **Required change** — what to implement
- **Acceptance criteria** — how to prove it is fixed. Where a fixture page is mentioned, add it to the regression suite in §8.

Module names below (`crawler`, `contrast-heuristic`, `report-renderer`, `pdf-fetcher`, `ai-triage`, `scope-mapper`, `coverage-matrix`) are logical names; map them to the real package layout.

Work in the order: **§1 → §2 → §3 → §4 → §5**. Do not start on AI-pipeline tuning (§5) until §1 is green; the AI stage is currently consuming 35 % of runtime and resolving 0 findings.

---

## 1. P0 — Correctness blockers

### C01 · HTTP error pages are recorded as "full automated pipeline"

**Module:** `crawler` / page executor
**Evidence:**
- Header: *"26 loaded; 26 full automated pipelines; 0 partial; 0 failed"*.
- Manual register, Issue 14: *"https://www.neo.group/asset-management returns HTTP 500. Rendered content: '500 - An unexpected error occurred'. Body length 33 characters."*
- Yet `/asset-management` appears as a normally-checked page in the 3.2.6 finding, with recorded header help links — the tool evaluated an error page (or a cached SPA shell) and counted it as a clean pass across ~30 criteria.

**Required change:**
1. Capture the final HTTP status and body length for every sampled URL (follow redirects, record chain).
2. Classify the page as `FAILED` when status ≥ 400, or `PARTIAL` when status is 2xx but the rendered `<main>`/body text is below a configurable threshold (e.g. < 200 chars) or matches error-page patterns (`/^\d{3}\s*-\s*/`, "unexpected error", "page not found").
3. Exclude `FAILED` pages from every PASS denominator in the coverage matrix; show them in a dedicated "Pages that could not be evaluated" block with status code and a note that the unavailability is itself a barrier (link to it from 2.4.1/2.4.5 notes is optional).
4. For SPAs: wait for network idle and check that the document title/`<main>` changed from the shell before running checks; if the shell persists, mark `PARTIAL`.
5. Emit a scan-level finding "Page in primary navigation returns HTTP 500" (not a WCAG SC, flag as `SITE_DEFECT`) when a failed page is linked from the header nav of ≥ 50 % of sampled pages.

**Acceptance:** fixture page returning 500 with a 33-byte body is reported `FAILED`, contributes to no PASS counts, and the header line reads `25 full … 1 failed`.

---

### C02 · Contrast heuristic measures the wrong background (text over images/video) and emits harmful fixes

**Module:** `contrast-heuristic` (custom rule `contextual-contrast`) and fix generator
**Evidence:**
- A11Y-f28e852f69: white breadcrumb text *"Who We Are"* reported at 1.03:1 against `rgb(255,251,242)`; the representative screenshot shows white text on a **dark photograph**. Suggested fix turns the text grey (`#6D6D6D`), which would make it unreadable on the real background.
- A11Y-4cafda0e0e: `h2.hero-title "Corporates"` reported at 1:1 (white on white); screenshot shows white text on a dark hero image. Fix suggests `#888888`.
- A11Y-8bfca168df: same pattern on `/wealth-management`.
- A11Y-dfd6475a1d (`.dogood`) and A11Y-47116fd209: *"9/9 sampled hit-test points blocked"* — the tool **already knows** the sampled background is obstructed, but still reports FAIL with a numeric fix.
- These three groups account for **~130 of the 199 element FAILs** in the report.

**Required change:**
1. Before computing a ratio, walk ancestors to find the effective background. If any ancestor between the text node and `<body>` has `background-image`, a `<video>`/`<img>`/`<canvas>`/`<picture>` sibling positioned behind the text, or `backdrop-filter`, classify the background as `IMAGE`.
2. For `IMAGE` backgrounds: sample the actual rendered pixels from the screenshot (min/max luminance within the text's bounding box after masking the glyphs), compute **worst-case** ratio, and emit outcome `NEEDS_REVIEW` with the sampled range — never `FAIL` from the CSS-declared colour.
3. If hit-testing reports **any** obstruction (`blocked > 0`), the finding must be `NEEDS_REVIEW`, and the fix generator must not run. Remove the current path where a "Temporary browser preview: PASS" is printed for an obstructed target.
4. The "Recommended Fix" must only be generated when: background is `SOLID`, hit-test is 9/9 clear, and the element is visible (see C03).
5. Keep the axe-core `color-contrast` result as the source of truth where axe gives a verdict; the custom heuristic should only add `NEEDS_REVIEW` items axe marked *incomplete*, never create its own `FAIL`s that contradict axe.

**Acceptance:** fixture with white text over a dark `background-image` → `NEEDS_REVIEW` with sampled range, no CSS fix. Fixture with white text on solid `#FFFBF2` → `FAIL`. Fixture with `blocked = 1` → no fix generated.

---

### C03 · Visually-hidden / screen-reader-only elements are contrast-checked

**Module:** `contrast-heuristic`, element-visibility filter
**Evidence:** A11Y-47116fd209 — `#svelte-announcer` (`clip: rect(0 0 0 0); clip-path: inset(50%); width:1px; height:1px; aria-live=assertive`) reported at 1.04:1 on 3 pages, with a fix that then **fails its own re-check** (claimed 5.06:1, re-scan 4.00:1).

**Required change:**
1. Add a shared `isVisuallyHidden(el)` predicate (clip/clip-path inset, 1×1 px, `opacity:0`, `visibility:hidden`, off-screen `left:-9999px`, `font-size:0`, `aria-hidden` subtree, `display:none` ancestors). Use it in **every** visual rule: contrast, contextual-contrast, images-of-text, target-size, focus-visible, link-in-text-block, reflow.
2. Elements that are hidden are excluded from contrast and counted under `NOT_APPLICABLE`.
3. The fix generator must re-run the exact same contrast function it used for the claim; if the re-check disagrees with the claim by > 0.05, log an internal error and suppress the fix. (The 5.06 vs 4.00 discrepancy means two different ratio implementations exist — unify them.)

**Acceptance:** `#svelte-announcer` produces no finding; unit test that `claimedRatio === recheckRatio` for 100 random colour pairs.

---

### C04 · Same-domain PDFs blocked by the SSRF guard

**Module:** `pdf-fetcher` / URL safety policy
**Evidence:** Document section: *"4 discovered; 0 downloaded; 4 download failures"*, all with *"could not fetch: unauthorized or unsafe address"*. These are `Investor_Charter.pdf`, `Investor_Complaints_Reports.pdf`, `Escalation_Matrix.pdf`, `Investment_Advisor_Disclaimer.pdf`, hosted from `/nwp_regulatory_notice`. They are the regulatory/grievance documents — the single most important documents on a financial-services site for an accessibility audit.

**Required change:**
1. Log the **resolved absolute URL** of each document and the exact rule that rejected it (host mismatch, non-HTTPS, private IP, redirect to another host, missing content-type, size cap, etc.). Surface the reason verbatim in the report instead of the generic string.
2. The SSRF guard was correctly triggered by `http://169.254.169.254/latest/meta-data/` in the URL ledger — keep that. But allow: (a) any URL on the seed host or its `www.`/apex variant; (b) any host explicitly listed in `allowed_document_hosts` config (CDNs such as `*.cloudfront.net`, `*.amazonaws.com`, DocSend); (c) a redirect chain that ends on an allowed host.
3. If the link is `docsend.com/…` or another viewer that does not expose a raw PDF, report `NOT_RETRIEVABLE (third-party viewer)` instead of "unsafe address".
4. Add a retry with a browser-context fetch (same cookies/headers as the page) before declaring failure, since some hosts reject bare HTTP clients.

**Acceptance:** re-run against `/nwp_regulatory_notice` downloads ≥ 1 PDF and runs the tag/language/bookmark checks; any remaining failure shows a specific reason.

---

### C05 · Autoplaying looping video is not flagged (2.2.2), and media criteria are contradictory

**Module:** media rules (1.2.x, 1.4.2, 2.2.2), `coverage-matrix`
**Evidence:**
- Manual register Issue 3: *four `<video autoplay muted loop>` elements, no pause control* — status **NOT FIXED**.
- Coverage matrix: **2.2.2 Pause, Stop, Hide → PASS** on 26 pages.
- Coverage matrix: 1.2.1 / 1.2.3 / 1.2.5 → **N/A "No audio, video … found on page"**, while 1.2.2 shows *4 pages executed* and the review queue lists 4 `video-caption` items. The same scan both found and did not find videos.

**Required change:**
1. New deterministic check under 2.2.2: for each `<video>`/`<audio>` with `autoplay` (attribute or `play()` within 2 s of load) **and** (`loop` or duration > 5 s), and no visible pause/stop control (native `controls`, or a focusable element with name matching /pause|stop|play/i within the same section) → `FAIL`. Also cover CSS/JS animations: elements with `animation-iteration-count: infinite` and animated area > 10 % of viewport → `NEEDS_REVIEW`.
2. Media detection must be a single shared inventory (`mediaInventory(page)`) consumed by 1.2.1–1.2.5, 1.4.2 and 2.2.2. Classify each item: `has_audio_track`, `muted`, `autoplay`, `loop`, `duration`, `has_captions_track`, `is_decorative_background` (muted + no controls + `object-fit: cover` behind content).
3. Outcomes: muted background video with no audio track → 1.2.1 (video-only) `NEEDS_REVIEW` ("confirm purely decorative; if informative, text alternative required"), 1.2.2/1.2.3/1.2.5 `N/A` only if **no** item has an audio track; a `<video>` with no `<track kind=captions>` and `has_audio_track = true` → 1.2.2 `FAIL`, not `PASS`.
4. 1.4.2 Audio Control: `FAIL` if any media auto-plays with sound > 3 s and no control.

**Acceptance:** fixture `<video autoplay muted loop>` behind hero → 2.2.2 `FAIL`, 1.2.1 `NEEDS_REVIEW`, 1.2.2 `N/A`. Fixture with un-muted autoplay → 1.4.2 `FAIL`.

---

### C06 · Suggested CSS selectors are global and the "matches 1 element" claim is false

**Module:** fix generator (selector synthesis)
**Evidence:** Suggested implementations use `span:nth-of-type(1)`, `div:nth-of-type(1)`, `li:nth-of-type(1)`, `p:nth-of-type(1)`, `a[href="/"]`, each annotated *"(matches 1 element on page)"*. On any real page these match dozens to hundreds of elements; applying them would recolour the site.

**Required change:**
1. Synthesise selectors with a deterministic strategy: `#id` → unique stable class combination (excluding framework hashes matching `/^svelte-|^css-|^sc-|^jsx-/`) → `[data-*]` attributes authored by the site → **else** a path from the nearest landmark/ID ancestor (`main > section:nth-of-type(2) > h2`).
2. Verify `document.querySelectorAll(sel).length === 1` in the live page and store the measured count; print the real count. If uniqueness cannot be achieved, print the DOM path and say "scope this rule to the component's own class in source".
3. Never emit a selector consisting solely of a tag + `:nth-of-type` or a bare `a[href="/"]`.
4. Strip tool-injected attributes (`data-a11y-*`) from all "Observed HTML" blocks — they are not in the site's source and confuse the reader.

**Acceptance:** unit test: for 50 sampled findings, every emitted selector matches exactly 1 element and contains no `svelte-*`/`data-a11y-*` tokens.

---

## 2. P1 — Reporting integrity

### R01 · Multi-journey findings are rendered once per journey

**Evidence:** A11Y-5fa17454d6 (3.2.6) is printed **four times** in full (under Read policies, Apply or enquire, Contact and support, Financial reporting), each with the 26-URL list. A11Y-2dd7c23bca (select-name) is printed twice. This roughly doubles the in-scope section length.

**Required change:** render each finding once, in the highest-priority journey it maps to; in the other journeys show a one-line reference ("See A11Y-5fa17454d6 under *Read policies and disclosures*"). Journey tags remain on the finding header.

**Acceptance:** each `A11Y-*` ID appears as a full card exactly once in the HTML/PDF.

---

### R02 · Priority/severity badge disagrees with the "Severity Determination" text; rubric mapping is inconsistent

**Evidence:**
- A11Y-9ba2848bbc: badge **P2 HIGH**, text *"Priority P3 (MEDIUM)"*, rubric *"Score: 3 → P2"*.
- A11Y-770facdf36: badge **P2 HIGH**, text *"Priority P3 (MEDIUM)"*, rubric *"Score: 3 → P2"*.
- A11Y-0a79dc4424 and others: *"Score: 3 → P3"*.
So score 3 maps to P2 in some places and P3 in others, and the narrative string is generated from a stale value.

**Required change:**
1. Single function `priorityFromRubric(score, factors)` with a documented table (e.g. 5 → P1, 4 → P2, 3 → P3, ≤ 2 → P4, with an explicit `blocks_task` uplift of one step). Every badge, narrative sentence and summary count must call it; delete any duplicated mapping.
2. The sentence "Priority Px (SEV)" is rendered from the final object, never from a pre-template string.
3. Summary counts (P1–P4, Critical–Low) are computed from the same final objects.

**Acceptance:** schema test asserting `finding.priority === priorityFromRubric(finding.rubric)` and that the narrative contains the same value, for every finding in a saved scan.

---

### R03 · Group ID vs occurrence ID confusion

**Evidence:** Finding header `A11Y-f28e852f69` but every row in its "Shared Defect" table carries `A11Y-267efe419f`; `A11Y-9ba2848bbc` rows carry `A11Y-0bfbd3cb6a`; `A11Y-770facdf36` rows carry `A11Y-3c1a6d1bec`.

**Required change:** two explicit columns — `ROOT-CAUSE ID` (the group) and `OCCURRENCE ID`. The group ID in the header must equal the one in every row. Decide the hashing input for the root cause (rule + normalised selector pattern + normalised fg/bg) and document it.

---

### R04 · Scope counts and reproduction URL do not match the group

**Evidence:** A11Y-770facdf36 header *"affects 13 URLs"*; barrier description *"(affects 4 URLs)"*; reproduction step says `/people/shajikumar-devakar`, which is not among the six listed rows. A11Y-f28e852f69 reproduction uses `/about-us` for a group whose listed rows are all `/people/*`.

**Required change:** the barrier description, "affects N URLs" chip, and reproduction URL must all derive from the merged group's occurrence list; the reproduction URL is the first occurrence (or the in-scope journey page if any). Remove the per-occurrence `affects` string that is being concatenated into the barrier text.

---

### R05 · Nested parent/child elements produce duplicate findings

**Evidence:** A11Y-0a79dc4424 (`.radio-card2 > div`, 12 occurrences) and A11Y-f1a651eae5 (`.radio-card2 > div > span`, 12 occurrences) are the same 12 text nodes reported twice with identical colours (#8d8d8d / #fff / 3.31:1).

**Required change:** when two contrast findings share fg, bg and the second element is a descendant of the first with no independent text, keep only the innermost text-bearing element. Apply the same descendant collapse in `link-in-text-block` and `images-of-text`.

---

### R06 · One root cause reported under two success criteria

**Evidence:** the unlabeled `<select name="serviceSelection">` is reported as A11Y-2dd7c23bca (4.1.2, axe `select-name`) **and** A11Y-9ba2848bbc (3.3.2, custom `form-field-multiple-labels`). Same element, same fix.

**Required change:** merge into one root-cause card listing both SCs (`4.1.2, 3.3.2`) and both source rules; count it once in "unique root-cause issues". General rule: findings on the same element whose recommended fix is identical are merged.

---

### R07 · Coverage matrix contradicts the findings and itself

**Evidence:**
- 1.2.2 → **PASS** while the review queue holds 4 `video-caption` items for 1.2.2.
- 1.2.1/1.2.3/1.2.5 → N/A "no video found" vs 4 videos found (see C05).
- 2.2.2 → PASS vs manual Issue 3 NOT FIXED (see C05).
- 1.3.1 → PASS while `/our-people` has nine `<h1>` and the footer policy row lacks list markup (see H02).
- Footer line *"Auditor Review: 46 Required • 0 Optional • 9 No"* but all 55 rows print **REQUIRED**, including the N/A rows.
- `PAGES` column: 1.4.1 shows **3**, 3.1.2 shows **2**, 1.2.2 shows **4** — these are "pages where a signal fired", not "pages where the check ran", but the column header implies the latter.

**Required change:**
1. Matrix outcome precedence per criterion: any `FAIL` → FAIL; else any `NEEDS_REVIEW` → REVIEW; else any PASS → PASS; else N/A. The review queue and the matrix must be built from the same outcome store.
2. Split `PAGES` into `PAGES CHECKED` and `PAGES FLAGGED`.
3. `MANUAL REVIEW` column: `NO` for N/A rows, `REQUIRED` for REVIEW/FAIL rows, `RECOMMENDED` for PASS rows (automated PASS never removes the auditor's duty).
4. Add a "Manual-register reconciliation" column or table: for each human-register issue, show the automated outcome on the same page/SC and whether the tool agreed (see R10).

---

### R08 · Headline metrics do not reconcile

**Evidence (all from the first two pages):**
- *"AI advisories: 2 generated"* vs *"Suggestions: 74 generated / 74 displayed"*.
- *"Screenshot attempts: 295 attempted / 289 captured / 6 failed; 1725 unavailable"* vs *"Image Pixels: 302 captured / 5 failed"* vs *"503 image items inventoried (302 captured, 5 failed, 196 not attempted)"* → 302 + 5 + 196 = 503 but the 295/289/6 series is a different count with no explanation.
- *"Documents in scope: 3 discovered"* (journey block) vs *"Documents: 4 discovered"* (document section).
- Review queue row *"1.4.3 contextual-contrast — 1000 occurrence(s)"*: a round 1000 is a truncation cap being presented as a count.
- *"381 cache lookups … 0 cache hits"* — the cache has a 0 % hit rate across 381 lookups in one run, i.e. the cache key is never stable (see A01).

**Required change:**
1. Define each metric once in a `metrics` object with a docstring; the header, executive summary, confidence block and appendix read from it. Delete all hand-assembled metric strings.
2. Distinguish `screenshot` (page/element captures) from `image_pixels` (crops of `<img>` for alt-text triage) with explicit labels, or drop one.
3. When a list is truncated, print `≥ 1000 (truncated at cap)`.
4. Add a `metrics_consistency` self-test that runs after export and fails the build when the obvious identities (`attempted = captured + failed + skipped`, `discovered = downloaded + failed`, etc.) do not hold.

---

### R09 · Template leaks, number formatting and repetition

**Evidence:**
- *"Recommended Fix: Manual fix required: Update 'element' to satisfy requirements for Help mechanism placement requires review."* — placeholder `'element'` and a sentence grammatically broken by string concatenation.
- Ratios printed as `3.5072298493787324:1`, `5.009958763838812:1`.
- The scope sentence *"26 attempted; 26 full automated pipelines, 0 partial, 0 failed, 0 historical completeness unknown; 81 URL candidates recorded"* is printed four times verbatim; *"0 historical completeness unknown"* is not meaningful English.
- *"Confidence: n/a (deterministic)"* on every deterministic finding adds nothing — print confidence only for heuristic/AI findings.
- Every finding carries *"Temporary browser preview: … Preview results do not verify a change to the website source. Browser preview only; website source was not changed."* (three disclaimers saying the same thing).

**Required change:** round ratios to 2 dp; one disclaimer per card ("Preview only — source not modified"); scope sentence once in the header, referenced elsewhere; a lint step that fails export if any output contains `'element'`, `undefined`, `null`, `[object Object]`, `NaN` or `{{`.

---

### R10 · Manual baseline register contradicts itself and is not reconciled with the automated results

**Evidence:**
- Section 6: *"This document … does not independently retest the website or validate the reported fixes."*
- Every issue card then contains *"Current code on the page"* and an *"Observation"* that is clearly a live retest (e.g. HTTP 500 body length, exact current markup).
- Issue 1 header says FIXED for the modal but the "Notes" still say *"Similar Issue is available throughout the website"* with no site-wide re-check recorded.
- The register's own findings (Issue 2: `aria-expanded` on a non-focusable `<li>`; Issue 3: autoplay; Issue 4: nine h1 on `/our-people`; Issue 9: policy row) are **not** present as automated findings, and the matrix shows PASS for 2.2.2 and 1.3.1.

**Required change:**
1. Make the retest explicit: fields `baseline_status` (from supplied register), `retest_status` (tool's live check), `retest_method` (`automated` / `requires_manual`). Rewrite the Section 6 note to say the tool *did* run automated retests and which issues still need a human pass.
2. Add a reconciliation table: `Issue # | SC | Register status | Tool outcome on same page | Agreement (✓ / ✗ / n/a)`. A ✗ where the register says NOT FIXED and the tool says PASS is a **heuristic gap** and must be listed in the "Confidence & Limitations" block automatically.
3. The four gaps above become new checks (see H02 and C05).

---

### R11 · Journey mapping misses the grievance pages

**Evidence:** *"Grievance redressal — CRITICAL — 0 finding(s) — No accessibility barriers identified."* Meanwhile `/nwp_regulatory_notice` (which hosts the grievance email `info.transwealth@…`, the escalation matrix and the complaints report) has A11Y-4f0b8ba31d (1.4.1, 23 occurrences) filed as **OUT-OF-SCOPE (APPENDIX)**, and all four grievance PDFs failed to fetch. The headline "no barriers" on the critical journey is wrong.

**Required change:**
1. Journey matching must use page content signals (headings, link text, `mailto:` targets, PDF titles containing *grievance / complaint / escalation / investor charter*), not just URL slug lists. Log which signal matched each page.
2. A journey with ≥ 1 matched page that is `FAILED`/`PARTIAL` or whose documents all failed to fetch must display *"Coverage incomplete"* rather than *"No barriers identified"*.
3. Document-level failures count as journey findings of type `COVERAGE_GAP`.

---

### R12 · Review-queue groups are not merged

**Evidence:** three separate rows for `3.1.2 language-of-parts` on 1 page (1 + 2 + 1 occurrences); four rows for `1.1.1 alt-text-quality`; three for `1.4.3 contextual-contrast` at LOW. Grouping key is evidently per-page or per-batch, not per rule.

**Required change:** group the review queue by `(SC, rule)` with risk = max over members; show page breakdown inside the row.

---

## 3. P2 — Heuristic gaps and false positives

### H01 · 3.2.6 Consistent Help is a false positive on all 26 pages

**Evidence:** The evidence for every page is the same ordered header sequence (`CONTACT US → Contact Us → Email Neo Group → …`); the only difference is the home page additionally having two email addresses in `<main>`. SC 3.2.6 concerns the *relative order* of help mechanisms that are **repeated across pages**; extra, non-repeated content in `main` does not break it. The report nonetheless flags all 26 pages P3 and routes it into four journeys.

**Required change:** restrict the comparison to help mechanisms found inside repeated components (`header`, `footer`, `nav`, elements whose outerHTML hash recurs on ≥ 80 % of pages). Only emit `NEEDS_REVIEW` when the **order** or **presence** of those repeated mechanisms differs between pages. One scan-level item, not 26 occurrences.

---

### H02 · Known structural defects not detected

Add deterministic checks for each gap exposed by the manual register:

| ID | SC | Check to add | Fixture | Expected |
|----|----|--------------|---------|----------|
| H02-a | 1.3.1 / 2.4.6 | More than one `<h1>` (or `[role=heading][aria-level=1]`) in the document → `NEEDS_REVIEW` (FAIL if > 3) | `/our-people` with 9 h1 | REVIEW/FAIL |
| H02-b | 4.1.2 | `aria-expanded` / `aria-haspopup` / `aria-controls` on an element that is not focusable (no `tabindex`, not a native interactive element, no `role=button/link/menuitem`) → `FAIL` | nav `<li aria-expanded>` | FAIL |
| H02-c | 1.3.1 | ≥ 3 sibling `<a>` (or `<a>` wrapped only in `<div>/<p>/<span>`) inside a container that has no `<ul>/<ol>/[role=list]` and no other content → `NEEDS_REVIEW` "list markup likely missing" | footer policy row | REVIEW |
| H02-d | 2.4.4 | Links with identical accessible name and different `href` inside the same landmark → `FAIL` (currently only "discernible text" is checked) | footer *Wealth Management* ×2 | FAIL |
| H02-e | 4.1.2 | `role=menu` container whose children are not `role=menuitem*`, or `role=tabpanel` without `aria-labelledby` pointing to a `role=tab` | nav dropdown | REVIEW |
| H02-f | 1.1.1 | `aria-label` on a carousel-like container (`swiper-container`, `[class*=carousel]`, `[class*=slider]`) absent `aria-roledescription`/`region` name → `NEEDS_REVIEW` | carousel | REVIEW |

---

### H03 · 3.3.1 Error Identification is NOT TESTED despite a form being present

**Evidence:** coverage matrix *"3.3.1 — 0 pages — NOT_EXECUTED"* while `/contact-us` has a form with a required `<select>` and the tool evaluated 3.3.3 on 26 pages.

**Required change:** implement a safe submit test: fill nothing, press submit (or trigger `requestSubmit`) inside a page clone / with `preventDefault` injected; then verify that (a) an error message appears in text, (b) the invalid field gets `aria-invalid=true` or `aria-describedby` pointing to the message, (c) the message is announced (`role=alert` / `aria-live`). Native `required` with browser bubble only → `NEEDS_REVIEW`. Never submit forms that have a `method=post` action to a third-party host without the `--allow-form-submit` flag.

---

### H04 · `form-field-multiple-labels` is misnamed and fires on non-form elements

**Evidence:** rule `form-field-multiple-labels` reports *"Form control has no accessible name"* (different defect). Five occurrences on `/our-people` (`[data-a11y-name-index=64..68]`) — a page with no form. Likely the flip-card `<a>` or `<button>` elements, already covered by the `link-name` findings.

**Required change:** split into `form-field-no-name` and `form-field-multiple-labels`; restrict both to `input, select, textarea, [role=combobox|listbox|textbox|spinbutton|slider|checkbox|radio|switch]`; run after `link-name`/`button-name` and suppress if the element already has a name finding.

---

### H05 · One AI verdict is copied onto an entire group

**Evidence:** `1.1.1 alt-text-quality — 117 occurrences` carries *"AI-suggested: decorative • The image is a gradient background…"*, and `1.4.5 images-of-text — 346 occurrences` carries *"AI-suggested: decorative • The image is a logo…"*. A single sample's verdict is displayed as if it applies to all 117/346 images.

**Required change:** display AI suggestions per occurrence; at group level show a distribution (`decorative 40 • informative 12 • needs_human 65`) and the sample size. Never show a sentence-level rationale on a group row.

---

### H06 · Blank evidence crops

**Evidence:** link-name findings on `/our-people` show empty grey rectangles; alt-text rows say *"No valid image crop: no pixels captured"* for 52 items.

**Required change:** if the target's bounding box has area < 400 px² or the crop is ≥ 95 % a single colour, (a) scroll the element into view and retry once after hover (flip cards), (b) fall back to the nearest ancestor ≥ 100×100 px with a highlight outline, (c) otherwise omit the image and print "no visual evidence (element not rendered)". Record which fallback was used.

---

### H07 · Template clustering does not cluster

**Evidence:** *"Template Clusters: / (1 page) • /about-us (1 page) … /people/av-srikanth (1 page) • /people/bismillah-chowdhary (1 page) …"* — 26 clusters of 1. The eight `/people/*` pages and the policy pages obviously share templates.

**Required change:** cluster by a structural fingerprint (simhash of tag + class skeleton with text removed, plus landmark order), threshold ≥ 0.85 similarity; show `N pages share this template, M sampled`. Then use clusters to (a) de-duplicate shared-component findings (header/footer) into one occurrence with "appears on N pages", and (b) choose the sample.

---

### H08 · Test / junk content on the target should be flagged, not silently reported as A11Y findings

**Evidence:** findings on `/people/security-tester-neo-test`, `/people/mass-assign-test-2`, `/people/xss-test-neo`; URL ledger contains `example.com/nosql-…`, `example.com/mass-assign-…`, `http://169.254.169.254/latest/meta-data/`. These are leftover penetration-test fixtures published in the CMS.

**Required change:** a `content-hygiene` scan-level warning when discovered URLs/slugs match `/(test|xss|nosql|mass-assign|lorem|dummy)/i` or private-IP/metadata hosts; list them under "Tool-side warnings" with the note "likely non-production content — confirm with site owner before counting findings". Keep the findings but tag them `SUSPECTED_TEST_CONTENT` so they can be excluded from counts with one toggle.

---

### H09 · Form inventory undercounts

**Evidence:** 3.3.4 note *"Evaluated 2 forms and 1 inputs"* — the contact form alone has a select plus at least the radio-card city picker (12 cards) and presumably name/email fields.

**Required change:** form inventory must include `[role=radio|checkbox|textbox|combobox]`, custom components with `tabindex` inside `<form>`, and inputs inside shadow roots; print `forms / native inputs / ARIA controls` separately.

---

## 4. P2 — Executive summary and scoring presentation

### S01 · "In-scope" and "out-of-scope" summaries are identical and easy to misread

Both read `8 — P2:4 P3:4 — High:4 Medium:4`. The numbers are correct for this scan, but there is no visual separation and no total. Add a total row, and state the denominators (pages matched to journeys = 5 of 26) next to the in-scope number.

### S02 · "31/55 criteria with automated pass" headline

Keep the disclaimer, but move the number out of the first tile; the first tile should be *open FAIL root causes* (the actionable number). Reorder tiles: Open FAILs → Review tasks → Pages failed/partial → Criteria executed.

### S03 · Per-page summary table missing

Add a table: `Page | Status (OK/PARTIAL/FAILED) | axe violations | heuristic FAILs | review items | journey`. Auditors read this first.

### S04 · Severity rubric: `critical_flow=True` on every page

Contrast findings on `/people/*` biographies are tagged `critical_flow=True`. If every page is critical, the factor carries no information. Derive `critical_flow` from the journey match (page is in a CRITICAL/HIGH journey) and print the journey that justified it.

---

## 5. P3 — AI pipeline

### A01 · Cache never hits (0 / 381)

**Required change:** cache key must be `sha256(model + prompt_version + imageHash + normalisedContext)`, not include scan ID, timestamp, or DOM index. Add a test that two scans of the same fixture yield ≥ 90 % hits on the second run.

### A02 · 338 of 382 requests "blocked before request"; 35 % of runtime for 0 resolutions

**Required change:** (a) log the block reason distribution (budget, missing crop, size, policy) in `performance_profile.json` and in the report's limitations block; (b) do not call the model when there are no pixels (52 items were sent to "needs_human" with confidence 0.00 — those should never reach the queue); (c) make the AI stage opt-in per rule with a wall-clock budget (default 20 % of runtime) and degrade to deterministic outcomes when exceeded; (d) stop printing "Resolution rate 0.0 %" in the executive summary — it is a tool-health metric, move it to the appendix.

### A03 · Advisory counts

`AI advisories: 2` vs `Suggestions: 74` vs `AI TRIAGE Heuristic findings: 2`. Define: *advisory* = per-finding AI verdict shown to auditor; *suggestion* = generated fix snippet; *triage* = false-positive classification. Report all three with these names only.

### A04 · 1 failed inference attempt is not surfaced per finding

Mark the affected finding `AI: error (timeout)` instead of silently falling back to `needs_human`.

---

## 6. P3 — Wording and legal

### W01
*"does not certify IAAP or WCAG conformance"* — IAAP is a professional association, not a conformance standard. Replace with: *"This report is an automated pre-audit. It is not a WCAG 2.2 conformance claim and does not replace an evaluation by a qualified accessibility professional (e.g. IAAP CPACC/WAS certified auditor)."*

### W02
Standardise outcome vocabulary across the whole report to exactly: `PASS`, `FAIL`, `NEEDS_REVIEW`, `NOT_APPLICABLE`, `NOT_TESTED`. Currently also used: `REVIEW`, `INCONCLUSIVE`, `N/A`, `NOT TESTED`, `OPEN`, `DETECTED`.

### W03
"Users Affected: Blind, Mobility, ADHD" — use the consistent taxonomy `screen_reader`, `low_vision`, `motor`, `cognitive`, `deaf_hoh`, `vestibular` in both the manual register import and the automated findings.

### W04
Remove *"Full automated execution does not establish WCAG conformance"* from the header if the legal boundary paragraph already says it; say it once, clearly.

---

## 7. Data-model changes implied above

```jsonc
Finding {
  root_cause_id: "A11Y-…",          // R03
  occurrences: [{ occurrence_id, url, selector, bbox, evidence_ref }],
  sc: ["4.1.2", "3.3.2"],           // R06 – multi-SC
  sources: ["axe:select-name", "heuristic:form-field-no-name"],
  outcome: "FAIL" | "NEEDS_REVIEW",
  background_kind: "SOLID" | "IMAGE" | "GRADIENT" | "UNKNOWN",   // C02
  hit_test: { sampled: 9, blocked: 0 },                            // C02
  rubric: { blocks_task, affects, critical_flow, score },
  priority: priorityFromRubric(rubric),                            // R02
  journeys: ["contact_support", "forms"],                          // R01
  fix: null | { selector, match_count, css|html, claimed_ratio, recheck_ratio }, // C06, C03
  flags: ["SUSPECTED_TEST_CONTENT"]                                // H08
}
PageResult { url, final_url, status_code, body_length, state: "OK"|"PARTIAL"|"FAILED", template_cluster } // C01, H07
```

---

## 8. Regression fixtures to add (`/fixtures/*.html`)

1. `error-500.html` served with status 500 and 33-byte body (C01)
2. `text-over-image.html` white text on dark `background-image`; `text-on-solid.html` white on `#FFFBF2` (C02)
3. `sr-only.html` with `#announcer` clip-rect element (C03)
4. `pdf-links.html` linking to same-host PDF, CDN PDF, DocSend (C04)
5. `autoplay-loop.html` four `<video autoplay muted loop>`; `autoplay-sound.html` (C05)
6. `selector-uniqueness.html` with 20 `span`s and 5 `li`s (C06)
7. `nine-h1.html`, `aria-expanded-on-li.html`, `footer-policy-row.html`, `duplicate-link-names.html` (H02)
8. `contact-form.html` with required select + radio cards, no error messaging (H03, H09)
9. `consistent-help-ok.html` ×3 pages same header order, one with extra email in main → no 3.2.6 finding (H01)
10. `people-template.html` ×8 near-identical pages → 1 cluster (H07)
11. `test-content.html` with `/people/xss-test-neo` link (H08)

A scan of the fixture set must produce a frozen `expected_findings.json`; CI diffs against it.

---

## 9. Completion rating

**Overall: 58 %**

| Area | Weight | Done | Notes |
|------|--------|------|-------|
| Crawl, sampling, URL ledger | 10 % | 70 % | Works; error-page detection (C01), clustering (H07), journey matching (R11) missing |
| axe-core integration | 10 % | 90 % | Solid; results are the most trustworthy part of the report |
| Custom heuristics — structure/ARIA | 15 % | 50 % | Misses defects a human found on the same pages (H02); select rule duplicated (R06) |
| Custom heuristics — contrast/visual | 15 % | 30 % | ~65 % of element FAILs are false positives from wrong-background sampling (C02, C03) |
| Media checks (1.2.x, 1.4.2, 2.2.2) | 5 % | 25 % | Inventory contradicts itself; autoplay loop passes (C05) |
| Forms (3.3.x) | 5 % | 40 % | 3.3.1 not implemented; inventory undercounts (H03, H09) |
| Document (PDF) accessibility | 10 % | 15 % | Pipeline scaffolded but 0/4 fetched (C04); no checks exercised |
| Fix generator | 5 % | 35 % | Produces unsafe selectors and contradictory ratios (C06, C03) |
| AI triage | 5 % | 20 % | Runs, but 0 % cache hits, 0 resolutions, group-level verdict copying (A01–A03, H05) |
| Report rendering & metrics | 15 % | 55 % | Rich layout and good disclaimers; duplicates, mismatched numbers, template leaks (R01–R09) |
| Manual register import / reconciliation | 5 % | 60 % | Import is good; retest claims contradictory; no reconciliation with automated outcomes (R10) |

**Why not higher:** the architecture and breadth are in place (55-criterion matrix, journeys, evidence capture, severity rubric, legal framing), but an auditor using Scan #297 today would act on ~130 contrast FAILs that are not real, miss the autoplay and heading defects that are real, and get no document results on the one page that matters most for a regulated financial site.

**Path to ~85 %:** complete §1 (C01–C06) and R01, R02, R07, R08 — roughly ten changes. Those remove the wrong answers; everything in §3–§6 then improves recall and polish.
