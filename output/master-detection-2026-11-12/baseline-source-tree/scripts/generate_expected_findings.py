"""Compile the 142 GDS benchmark test cases into expected_findings.json with full metadata."""

from __future__ import annotations

import json
from pathlib import Path

from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parent.parent
SOURCE_PAGE_413 = ROOT_DIR / "fresh_scan_output" / "53" / "page-413.html"
SOURCE_PAGE_412 = ROOT_DIR / "fresh_scan_output" / "53" / "page-412.html"

DESTINATIONS = [
    ROOT_DIR / "expected_findings.json",
    ROOT_DIR / "eval" / "benchmark" / "expected_findings.json",
    ROOT_DIR / "eval" / "expected_findings.json",
]

BASE_URL = "https://alphagov.github.io/accessibility-tool-audit/"

# Detailed mapping:
# slug: (criterion, level, wcag_AA, best_practice_only, rules, source_note, unsure_reason)
METADATA = {
    # --- Content ---
    "content-content-identified-by-location": (
        "1.3.3",
        "A",
        True,
        False,
        ["content-identified-by-location"],
        (
            "Derived from slug/text ('artist on right'): relies solely on "
            "directional spatial position (WCAG 1.3.3 Sensory Characteristics)."
        ),
        None,
    ),
    "content-plain-language-is-not-used": (
        "3.1.5",
        "Best Practice",
        False,
        True,
        ["plain-language"],
        (
            "Derived from slug/text: reading level / plain English guidelines; "
            "WCAG 3.1.5 is AAA, best-practice only for A/AA audit."
        ),
        "WCAG 3.1.5 Reading Level is AAA; best practice for government/public services.",
    ),
    "content-content-is-not-in-correct-reading-order-in-source-code": (
        "1.3.2",
        "A",
        True,
        False,
        ["reading-order", "meaningful-sequence"],
        (
            "Derived from slug/text ('3-Step Skin Care' reordered by CSS float): "
            "reading order does not match DOM order (WCAG 1.3.2)."
        ),
        None,
    ),
    (
        "content-content-is-not-organised-into-well-defined-groups-or-chunks-us"
        "ing-headings,-lists,-and-other-visual-mechanisms"
    ): (
        "1.3.1",
        "A",
        True,
        False,
        ["content-structure", "headings-and-structure"],
        (
            "Derived from slug/text: unchunked text wall lacking headings/lists "
            "(WCAG 1.3.1 Info and Relationships)."
        ),
        None,
    ),
    "content-first-instance-of-abbreviation-not-expanded": (
        "3.1.4",
        "Best Practice",
        False,
        True,
        ["abbreviation-expanded"],
        (
            "Derived from slug/text ('GDS is part of...'): abbreviation without "
            "expansion is WCAG 3.1.4 (AAA), best-practice only for A/AA."
        ),
        "WCAG 3.1.4 Abbreviations is Level AAA; best practice for general A/AA conformance.",
    ),
    # --- Page Layout ---
    "page-layout-wide-page-forces-users-to-scroll-horizontally": (
        "1.4.10",
        "AA",
        True,
        False,
        ["scroll-horizontal", "reflow", "scrollable-region-focusable"],
        (
            "Derived from slug/text (fixed width 1400px): forces 2D scrolling; "
            "WCAG 1.4.10 Reflow (AA) / 1.4.4 Resize."
        ),
        None,
    ),
    # --- Colour and Contrast ---
    "colour-and-contrast-colour-alone-is-used-to-convey-content": (
        "1.4.1",
        "A",
        True,
        False,
        ["color-alone"],
        (
            "Derived from slug/text ('green mushrooms OK, red kill you' via color "
            "styling): WCAG 1.4.1 Use of Color (A)."
        ),
        None,
    ),
    (
        "colour-and-contrast-small-text-does-not-have-a-contrast-ratio-of-at-le"
        "ast-45-1-so-does-not-meet-aa"
    ): (
        "1.4.3",
        "AA",
        True,
        False,
        ["color-contrast"],
        "Derived from slug/text (gray on white < 4.5:1): WCAG 1.4.3 Contrast (Minimum) (AA).",
        None,
    ),
    (
        "colour-and-contrast-large-text-does-not-have-a-contrast-ratio-of-at-le"
        "ast-31-so-does-not-meet-aa"
    ): (
        "1.4.3",
        "AA",
        True,
        False,
        ["color-contrast"],
        "Derived from slug/text (large text < 3:1): WCAG 1.4.3 Contrast (Minimum) (AA).",
        None,
    ),
    (
        "colour-and-contrast-small-text-does-not-have-a-contrast-ratio-of-at-le"
        "ast-71-so-does-not-meet-aaa"
    ): (
        "1.4.6",
        "AAA",
        False,
        True,
        ["color-contrast-enhanced"],
        (
            "Derived from slug/text: tests 7:1 threshold which is WCAG 1.4.6 "
            "Contrast (Enhanced) Level AAA, not required for AA."
        ),
        None,
    ),
    (
        "colour-and-contrast-large-text-does-not-have-a-contrast-ratio-of-at-le"
        "ast-45-1-so-does-not-meet-aaa"
    ): (
        "1.4.6",
        "AAA",
        False,
        True,
        ["color-contrast-enhanced"],
        (
            "Derived from slug/text: tests 4.5:1 large text which is WCAG 1.4.6 "
            "Level AAA, not required for AA."
        ),
        None,
    ),
    "colour-and-contrast-focus-not-visible": (
        "2.4.7",
        "AA",
        True,
        False,
        ["focus-visible"],
        (
            "Derived from slug/text (outline:none on focus): keyboard focus "
            "indicator invisible (WCAG 2.4.7 Focus Visible AA)."
        ),
        None,
    ),
    # --- Typography ---
    "typography-inadequate-line-height-used": (
        "1.4.12",
        "AA",
        True,
        False,
        ["line-height", "text-spacing"],
        (
            "Derived from slug/text (line-height:0.8em): text overlapping and "
            "spacing failure (WCAG 1.4.12 Text Spacing AA)."
        ),
        None,
    ),
    "typography-all-caps-text-found": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["all-caps-text"],
        (
            "Derived from slug/text: entire paragraphs in ALL CAPS reduces "
            "readability; usability best practice."
        ),
        "No explicit WCAG A/AA failure for ALL CAPS, but recognized legibility best practice.",
    ),
    "typography-blink-element-found": (
        "2.2.2",
        "A",
        True,
        False,
        ["blink"],
        (
            "Derived from slug/text (<blink> tag): continuous blinking without "
            "user pause control (WCAG 2.2.2 Pause, Stop, Hide A)."
        ),
        None,
    ),
    "typography-italics-used-on-long-sections-of-text": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["italics-long-text"],
        (
            "Derived from slug/text (paragraphs of <em>): extended italics impair "
            "reading fluency; best practice."
        ),
        "Stylistic/typography best practice; not a direct WCAG A/AA violation.",
    ),
    "typography-marquee-element-found": (
        "2.2.2",
        "A",
        True,
        False,
        ["marquee"],
        (
            "Derived from slug/text (<marquee> tag): auto-scrolling content "
            "without pause mechanism (WCAG 2.2.2 Pause, Stop, Hide A)."
        ),
        None,
    ),
    "typography-long-lines-of-text": (
        "1.4.8",
        "Best Practice",
        False,
        True,
        ["long-lines-of-text"],
        (
            "Derived from slug/text: line length exceeding 80 characters is WCAG "
            "1.4.8 Visual Presentation (AAA); best practice."
        ),
        "WCAG 1.4.8 Visual Presentation is Level AAA.",
    ),
    "typography-very-small-text-found": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["very-small-text"],
        "Derived from slug/text (font-size: 8px): readability best practice.",
        (
            "WCAG requires text to resize without assistive tech (1.4.4), but "
            "fixed tiny text is advisory best practice."
        ),
    ),
    "typography-justified-text-found": (
        "1.4.8",
        "Best Practice",
        False,
        True,
        ["justified-text"],
        (
            "Derived from slug/text (text-align: justify): uneven spacing creates "
            "rivers; WCAG 1.4.8 (AAA), best practice."
        ),
        "WCAG 1.4.8 is Level AAA; best practice for readability.",
    ),
    # --- Language of content ---
    "language-of-content-text-language-changed-without-required-change-in-direction": (
        "1.3.2",
        "Best Practice",
        False,
        True,
        ["text-direction"],
        (
            "Derived from slug/text: Hebrew text inserted into LTR page without "
            "dir='rtl' attribute; bi-directional text best practice."
        ),
        (
            "Directionality aids comprehension (1.3.2 Meaningful Sequence / HTML "
            "bdo), but often audited as advisory best practice."
        ),
    ),
    "language-of-content-html-element-has-an-empty-lang-attribute": (
        "3.1.1",
        "A",
        True,
        False,
        ["html-has-lang", "valid-lang"],
        (
            "Derived from slug/text (<html lang=''>): empty primary language "
            "attribute (WCAG 3.1.1 Language of Page A)."
        ),
        None,
    ),
    "language-of-content-lang-attribute-not-used-to-identify-change-of-language": (
        "3.1.2",
        "AA",
        True,
        False,
        ["lang-parts", "change-of-language"],
        (
            "Derived from slug/text (French sentence with no lang='fr'): WCAG "
            "3.1.2 Language of Parts (AA)."
        ),
        None,
    ),
    "language-of-content-text-language-is-in-the-wrong-direction": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["text-direction"],
        (
            "Derived from slug/text (dir='rtl' placed on English text): incorrect "
            "reading flow; advisory best practice."
        ),
        "HTML dir attribute misuse; best practice for internationalization.",
    ),
    "language-of-content-html-element-has-an-invalid-value-in-the-lang-attribute": (
        "3.1.1",
        "A",
        True,
        False,
        ["valid-lang"],
        (
            "Derived from slug/text (<html lang='foo'>): invalid BCP-47 language "
            "subtag (WCAG 3.1.1 Language of Page A)."
        ),
        None,
    ),
    (
        "language-of-content-lang-attribute-used-to-identify-change-of-language"
        "-but-with-invalid-value"
    ): (
        "3.1.2",
        "AA",
        True,
        False,
        ["valid-lang"],
        (
            "Derived from slug/text (span lang='foo'): invalid BCP-47 language "
            "subtag on part (WCAG 3.1.2 Language of Parts AA)."
        ),
        None,
    ),
    "language-of-content-html-element-is-missing-a-lang-attribute": (
        "3.1.1",
        "A",
        True,
        False,
        ["html-has-lang"],
        (
            "Derived from slug/text (<html> with no lang): missing default "
            "document language (WCAG 3.1.1 Language of Page A)."
        ),
        None,
    ),
    "language-of-content-html-element-has-lang-attribute-set-to-wrong-language": (
        "3.1.1",
        "A",
        True,
        False,
        ["html-lang-valid", "valid-lang"],
        (
            "Derived from slug/text (English page with lang='de'): wrong language "
            "code for page (WCAG 3.1.1 Language of Page A)."
        ),
        None,
    ),
    (
        "language-of-content-lang-attribute-used-to-identify-change-of-language"
        "-but-with-wrong-language"
    ): (
        "3.1.2",
        "AA",
        True,
        False,
        ["valid-lang"],
        (
            "Derived from slug/text (French phrase tagged lang='es'): wrong "
            "language code for passage (WCAG 3.1.2 Language of Parts AA)."
        ),
        None,
    ),
    # --- Page Title ---
    "page-title-inappropriate-page-title": (
        "2.4.2",
        "A",
        True,
        False,
        ["document-title"],
        (
            "Derived from slug/text (<title>Untitled Document</title>): "
            "uninformative title (WCAG 2.4.2 Page Titled A)."
        ),
        None,
    ),
    "page-title-empty-page-title": (
        "2.4.2",
        "A",
        True,
        False,
        ["document-title"],
        "Derived from slug/text (<title></title>): empty title tag (WCAG 2.4.2 Page Titled A).",
        None,
    ),
    "page-title-missing-page-title": (
        "2.4.2",
        "A",
        True,
        False,
        ["document-title"],
        (
            "Derived from slug/text (no <title> element in head): missing page "
            "title (WCAG 2.4.2 Page Titled A)."
        ),
        None,
    ),
    # --- Headings ---
    "headings-empty-heading": (
        "1.3.1",
        "A",
        True,
        False,
        ["empty-heading", "heading-label-quality"],
        (
            "Derived from slug/text (<h2></h2>): heading with no text content "
            "violates 1.3.1 Info and Relationships (A) / 2.4.6."
        ),
        None,
    ),
    "headings-missing-h1": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["page-has-heading-one"],
        (
            "Derived from slug/text: page has h2/h3 but no h1; widely audited best "
            "practice (WCAG 1.3.1 advisory)."
        ),
        (
            "WCAG does not strictly mandate <h1> presence if structure is clear, "
            "but standard best practice requires <h1>."
        ),
    ),
    "headings-text-formatting-used-instead-of-an-actual-heading": (
        "1.3.1",
        "A",
        True,
        False,
        ["p-as-heading", "heading-order"],
        (
            "Derived from slug/text (<p><b>Heading</b></p>): pseudo-heading "
            "formatted visually without semantic tag (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "headings-headings-not-structured-in-a-hierarchical-manner": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["heading-order"],
        (
            "Derived from slug/text (h1 followed by h4, skipping h2/h3): heading "
            "order gap; best practice under WCAG advisory techniques."
        ),
        (
            "Skipping heading levels is commonly flagged by linters as best "
            "practice, but WCAG 2.x doesn't make skipping a hard A/AA failure."
        ),
    ),
    # --- Lists ---
    "lists-li-element-with-no-parent": (
        "1.3.1",
        "A",
        True,
        False,
        ["listitem"],
        (
            "Derived from slug/text (orphan <li> outside <ul>/<ol>): invalid list "
            "structure breaks AT (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "lists-list-not-marked-up-as-a-list": (
        "1.3.1",
        "A",
        True,
        False,
        ["list"],
        (
            "Derived from slug/text (bullet characters in <p> tags): simulated "
            "visual list without semantic markup (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "lists-dt-or-dd-elements-that-are-not-contained-within-a-dl-element": (
        "1.3.1",
        "A",
        True,
        False,
        ["definition-list"],
        (
            "Derived from slug/text (<dt>/<dd> outside <dl>): invalid definition "
            "list markup (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "lists-improperly-nested-lists": (
        "1.3.1",
        "A",
        True,
        False,
        ["list", "listitem"],
        (
            "Derived from slug/text (<ul> directly inside <ul> without enclosing "
            "<li>): broken list nesting (WCAG 1.3.1 A)."
        ),
        None,
    ),
    # --- Tables ---
    "tables-table-with-column-headers-and-double-row-headers": (
        "1.3.1",
        "A",
        True,
        False,
        ["th-has-data-cells", "table-headers"],
        (
            "Derived from slug/text: multi-level headers require explicit "
            "association (id/headers or scope) (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "tables-table-has-no-scope-attributes": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["scope-attr-valid"],
        (
            "Derived from slug/text (<th> without scope): simple tables with <th> "
            "pass WCAG 1.3.1, scope attribute is best practice."
        ),
        (
            "Simple data tables with <th> do not strictly fail WCAG 1.3.1 without "
            "scope attributes, though scope is best practice."
        ),
    ),
    "tables-table-nested-within-table-header": (
        "1.3.1",
        "A",
        True,
        False,
        ["table-header-nested"],
        (
            "Derived from slug/text (<table> inside <th>): invalid table semantics "
            "disrupts AT reading (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "tables-table-nested-within-table": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["nested-tables"],
        (
            "Derived from slug/text: nested data tables confuse screen reader "
            "navigation; strongly discouraged best practice."
        ),
        (
            "Nested tables are valid HTML and can pass WCAG if properly marked up, "
            "but are an accessibility antipattern."
        ),
    ),
    "tables-table-has-no-table-headings": (
        "1.3.1",
        "A",
        True,
        False,
        ["table-header", "th-has-data-cells"],
        (
            "Derived from slug/text (table with only <td> and no <th>): data table "
            "missing header cells (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "tables-table-with-inconsistent-numbers-of-columns-in-rows": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["table-columns-consistent"],
        (
            "Derived from slug/text: mismatched row cell counts break table grid; "
            "structural HTML best practice."
        ),
        "Malformed table layout; often audited as a table best-practice violation.",
    ),
    "tables-table-that-only-has-th-elements-in-it": (
        "1.3.1",
        "A",
        True,
        False,
        ["th-has-data-cells"],
        (
            "Derived from slug/text (table with all <th> and zero <td> data "
            "cells): invalid relationship markup (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "tables-table-is-missing-a-caption": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["table-caption"],
        (
            "Derived from slug/text: table without <caption>; best practice for "
            "data table identification (WCAG advisory G102)."
        ),
        (
            "Captions are an advisory technique for 1.3.1, not a strict "
            "requirement if context makes purpose clear."
        ),
    ),
    "tables-table-used-for-layout": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["layout-table"],
        (
            "Derived from slug/text: table layout using CSS; WCAG 1.3.1 allows "
            "layout tables if they have no th/caption and use role='presentation'."
        ),
        (
            "Layout tables are allowed under WCAG 1.3.1 if semantic headers are "
            "omitted, but considered legacy best practice antipattern."
        ),
    ),
    "tables-table-has-an-empty-table-header": (
        "1.3.1",
        "A",
        True,
        False,
        ["empty-table-header"],
        (
            "Derived from slug/text (<th></th> with no content): header fails to "
            "identify column purpose (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "tables-table-with-some-empty-cells": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["table-empty-cells"],
        (
            "Derived from slug/text: empty data cells in table; best practice to "
            "provide explicit placeholder like 'N/A'."
        ),
        "Empty cells are not an automatic WCAG A/AA violation, but clarify data tables.",
    ),
    # --- Images ---
    "images-image-has-alt-and-title-that-are-different": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["image-alt-title-mismatch"],
        (
            "Derived from slug/text: conflicting alt and title can cause dual "
            "announcement in some AT; best practice."
        ),
        "Dual alt/title mismatch is an AT conflict best practice rather than an absolute failure.",
    ),
    "images-image-with-presentation-role-has-non-empty-alt": (
        "1.1.1",
        "A",
        True,
        False,
        ["presentation-role-conflict"],
        (
            "Derived from slug/text (role='presentation' with alt='A cat'): "
            "conflicting semantics (WCAG 1.1.1 A / 4.1.2)."
        ),
        None,
    ),
    "images-image-with-no-alt-attribute": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt"],
        (
            "Derived from slug/text (<img> with no alt attribute): screen reader "
            "reads src filename (WCAG 1.1.1 Non-text Content A)."
        ),
        None,
    ),
    "images-background-image-that-conveys-information-does-not-have-a-text-alternative": (
        "1.1.1",
        "A",
        True,
        False,
        ["background-image-text-alternative"],
        (
            "Derived from slug/text (CSS background image conveys informative "
            "diagram without text fallback): WCAG 1.1.1 A."
        ),
        None,
    ),
    "images-image-has-empty-alt-and-non-empty-title": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["image-alt-title"],
        (
            "Derived from slug/text (alt='' title='Photo'): tooltip title on "
            "decorative image creates mixed signals; best practice."
        ),
        (
            "Title on decorative alt='' element; best practice to avoid spurious "
            "tooltips on decorative items."
        ),
    ),
    "images-a-distraction-is-present-an-animated-gif": (
        "2.2.2",
        "A",
        True,
        False,
        ["pause-stop-hide", "animated-gif"],
        (
            "Derived from slug/text (looping animated gif): animating distraction "
            "without pause control violates WCAG 2.2.2 (A)."
        ),
        "WCAG 2.2.2 applies if animation lasts > 5 seconds.",
    ),
    "images-image-that-conveys-information-has-an-empty-alt-attribute": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "alt-text-quality"],
        (
            "Derived from slug/text (informative chart with alt=''): hidden from "
            "screen readers (WCAG 1.1.1 A)."
        ),
        None,
    ),
    "images-image-that-conveys-information-has-inappropriate-alt-text": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "alt-text-quality"],
        (
            "Derived from slug/text (dog image with alt='cat'): inaccurate text "
            "alternative violates WCAG 1.1.1 (A)."
        ),
        None,
    ),
    "images-image-alt-attribute-contains-image-file-name": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "alt-text-quality"],
        (
            "Derived from slug/text (alt='photo123.jpg'): uninformative file name "
            "alternative violates WCAG 1.1.1 (A)."
        ),
        None,
    ),
    "images-image-with-partial-text-alternative": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "alt-text-quality"],
        (
            "Derived from slug/text: alt text omits critical info present in image "
            "(WCAG 1.1.1 Non-text Content A)."
        ),
        None,
    ),
    # --- Multimedia ---
    "multimedia-embedded-video-file-is-missing-text-alternative": (
        "1.2.1",
        "A",
        True,
        False,
        ["video-caption", "media-alternative"],
        (
            "Derived from slug/text (<video> without captions/transcript): WCAG "
            "1.2.1 Audio-only / Video-only (A) / 1.2.2."
        ),
        None,
    ),
    "multimedia-flashing-content-doesnt-have-warning": (
        "2.3.1",
        "A",
        True,
        False,
        ["flashing-content"],
        (
            "Derived from slug/text: flashing content without warning. Under WCAG "
            "2.3.1, content must not flash > 3/s regardless of warning."
        ),
        (
            "WCAG 2.3.1 does not allow warnings to excuse flashing > 3 times/sec; "
            "GDS test focuses on warning presence."
        ),
    ),
    "multimedia-embedded-audio-file-is-missing-text-alternative": (
        "1.2.1",
        "A",
        True,
        False,
        ["audio-caption", "media-alternative"],
        (
            "Derived from slug/text (<audio> without text transcript): WCAG 1.2.1 "
            "Audio-only (Prerecorded) (A)."
        ),
        None,
    ),
    # --- Links ---
    "links-image-link-with-no-alternative-text": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "link-name"],
        (
            "Derived from slug/text (<a><img></a> where img has no alt): link name "
            "cannot be computed (WCAG 1.1.1 A / 2.4.4 / 4.1.2)."
        ),
        None,
    ),
    "links-link-to-javascript-invalid-hypertext-reference": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-href"],
        (
            "Derived from slug/text (<a href='javascript:void(0)'>): pseudo-link "
            "used instead of <button>; best practice."
        ),
        (
            "Using href='javascript:...' is a markup/semantic best practice "
            "antipattern (should be <button>)."
        ),
    ),
    "links-uninformative-link-text": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name", "link-purpose"],
        (
            "Derived from slug/text ('click here'): link purpose cannot be "
            "determined from text alone (WCAG 2.4.4 Link Purpose A)."
        ),
        None,
    ),
    "links-link-launches-new-window-with-no-warning": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-new-window"],
        (
            "Derived from slug/text (target='_blank' without warning): best "
            "practice advisory (WCAG 3.2.5 AAA technique G201)."
        ),
        (
            "Opening new windows without warning is an advisory/best-practice "
            "technique (G201 under 3.2.5 AAA), not a strict A/AA failure."
        ),
    ),
    "links-links-not-separated-by-printable-characters": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-separation"],
        (
            "Derived from slug/text: consecutive links separated only by "
            "whitespace; legacy WCAG 1.0 checkpoint 10.5, best practice."
        ),
        "WCAG 1.0 legacy checkpoint 10.5; not an error under WCAG 2.x A/AA.",
    ),
    "links-link-text-with-identical-title": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-title-identical"],
        (
            "Derived from slug/text (<a href='...' title='Home'>Home</a>): "
            "redundant title attribute; best practice to remove."
        ),
        (
            "Redundant title attributes cause repetitive speech announcements in "
            "some AT; best practice."
        ),
    ),
    "links-links-to-a-sound-file-no-transcript": (
        "1.2.1",
        "A",
        True,
        False,
        ["media-alternative"],
        (
            "Derived from slug/text (direct link to MP3 without transcript): WCAG "
            "1.2.1 Audio-only (A)."
        ),
        None,
    ),
    "links-identifying-links-by-colour-alone": (
        "1.4.1",
        "A",
        True,
        False,
        ["color-alone"],
        (
            "Derived from slug/text: body link has no underline and depends on "
            "color alone (WCAG 1.4.1 Use of Color A)."
        ),
        None,
    ),
    "links-link-to-pdf-does-not-include-information-on-file-format-and-file-size": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-pdf-indicator"],
        (
            "Derived from slug/text: PDF link missing '(PDF, 1.2MB)' suffix; best "
            "practice for user expectation."
        ),
        "Best practice guidance on public sector websites; not a strict WCAG A/AA criterion.",
    ),
    "links-link-to-,-invalid-hypertext-reference": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-href"],
        (
            "Derived from slug/text (<a href='#'>): placeholder fragment link; "
            "best practice to use button element."
        ),
        (
            "href='#' without an accessible role/name is bad practice; if it "
            "functions as a button, it breaks semantic conventions."
        ),
    ),
    "links-blank-link-text": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name"],
        (
            "Derived from slug/text (<a></a> empty): link with no accessible name "
            "(WCAG 2.4.4 A / 4.1.2 A)."
        ),
        None,
    ),
    "links-links-with-the-same-text-go-to-different-pages": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name", "link-purpose"],
        (
            "Derived from slug/text (two 'Read more' links going to different "
            "URLs): ambiguous link text (WCAG 2.4.4 Link Purpose A)."
        ),
        None,
    ),
    "links-link-text-does-not-make-sense-out-of-context": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name", "link-purpose"],
        (
            "Derived from slug/text ('more info'): purpose unclear out of context "
            "(WCAG 2.4.4 Link Purpose A)."
        ),
        None,
    ),
    "links-adjacent-links-going-to-the-same-destination": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-adjacent-duplicate"],
        (
            "Derived from slug/text (image link and text link side-by-side to same "
            "URL): redundant tab stop (WCAG advisory H2; best practice)."
        ),
        "Advisory technique H2; best practice to combine adjacent duplicate links.",
    ),
    "links-link-contains-only-a-full-stop": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name"],
        (
            "Derived from slug/text (<a href='...'>.</a>): uninformative link text "
            "fails WCAG 2.4.4 Link Purpose (A)."
        ),
        None,
    ),
    "links-image-link-alt-text-repeats-text-in-the-link": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["link-alt-redundant"],
        (
            "Derived from slug/text (<a><img alt='Logo'>Logo</a>): redundant name "
            "announcement in AT; best practice."
        ),
        "Redundant alternative text inside link; best practice to leave decorative img alt=''.",
    ),
    "links-link-not-clearly-identifiable-and-distinguishable-from-surrounding-text": (
        "1.4.1",
        "A",
        True,
        False,
        ["color-alone", "link-distinguishable"],
        (
            "Derived from slug/text: inline link lacks underline and 3:1 contrast "
            "against surrounding text (WCAG 1.4.1 Use of Color A)."
        ),
        None,
    ),
    "links-link-to-a-multimedia-file-no-transcript": (
        "1.2.1",
        "A",
        True,
        False,
        ["media-alternative"],
        (
            "Derived from slug/text: direct link to video file without transcript "
            "(WCAG 1.2.1 / 1.2.2 A)."
        ),
        None,
    ),
    "links-non-specific-link-text": (
        "2.4.4",
        "A",
        True,
        False,
        ["link-name", "link-purpose"],
        (
            "Derived from slug/text ('download'): non-descriptive link text fails "
            "WCAG 2.4.4 Link Purpose (A)."
        ),
        None,
    ),
    "links-link-to-an-image-no-text-alternative": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt", "link-name"],
        (
            "Derived from slug/text (<a href='image.png'>image.png</a>): link to "
            "image lacks descriptive text (WCAG 1.1.1 / 2.4.4 A)."
        ),
        None,
    ),
    # --- Buttons ---
    "buttons-image-button-has-no-alt-attribute": (
        "1.1.1",
        "A",
        True,
        False,
        ["input-image-alt", "button-name"],
        (
            "Derived from slug/text (<input type='image'> with no alt): button has "
            "no accessible name (WCAG 1.1.1 A / 4.1.2 A)."
        ),
        None,
    ),
    "buttons-empty-button": (
        "4.1.2",
        "A",
        True,
        False,
        ["button-name"],
        (
            "Derived from slug/text (<button></button>): empty button without "
            "accessible name (WCAG 4.1.2 Name, Role, Value A)."
        ),
        None,
    ),
    "buttons-uninformative-alt-attribute-value-on-image-button": (
        "1.1.1",
        "A",
        True,
        False,
        ["input-image-alt", "button-name"],
        (
            "Derived from slug/text (<input type='image' alt='btn'>): "
            "uninformative alt attribute (WCAG 1.1.1 A / 4.1.2 A)."
        ),
        None,
    ),
    "buttons-empty-alt-attribute-on-image-button": (
        "1.1.1",
        "A",
        True,
        False,
        ["input-image-alt", "button-name"],
        (
            "Derived from slug/text (<input type='image' alt=''>): empty alt makes "
            "button nameless to AT (WCAG 1.1.1 A / 4.1.2 A)."
        ),
        None,
    ),
    # --- Forms ---
    "forms-errors-identified-by-colour-only": (
        "1.4.1",
        "A",
        True,
        False,
        ["color-alone", "error-color-alone"],
        (
            "Derived from slug/text: invalid input highlighted with red border "
            "only; no text or icon (WCAG 1.4.1 Use of Color A)."
        ),
        None,
    ),
    "forms-labels-missing-when-they-would-look-clumsy-for-some-form-controls": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text: missing visible label on form input (WCAG "
            "1.3.1 Info and Relationships A / 3.3.2 / 4.1.2)."
        ),
        None,
    ),
    "forms-error-messages-no-suggestion-for-corrections-given-e.g.-required-format": (
        "3.3.3",
        "AA",
        True,
        False,
        ["error-suggestion"],
        (
            "Derived from slug/text: error message states 'invalid' without "
            "specifying expected format (WCAG 3.3.3 Error Suggestion AA)."
        ),
        "WCAG 3.3.3 Error Suggestion applies if format is known.",
    ),
    "forms-left-aligned-form-labels-with-too-much-white-space": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["form-label-layout"],
        (
            "Derived from slug/text: visual separation between label and field "
            "impairs cognitive tracking; layout best practice."
        ),
        (
            "Visual distance between label and input is a layout/usability issue "
            "rather than a strict WCAG A/AA failure."
        ),
    ),
    "forms-group-of-radio-buttons-not-enclosed-in-a-fieldset": (
        "1.3.1",
        "A",
        True,
        False,
        ["fieldset"],
        (
            "Derived from slug/text: related radio buttons lack <fieldset><legend> "
            "grouping (WCAG 1.3.1 Info and Relationships A)."
        ),
        None,
    ),
    "forms-form-element-has-no-label": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text (<input> with no <label> or aria-label): "
            "missing accessible name (WCAG 1.3.1 A / 4.1.2 A)."
        ),
        None,
    ),
    "forms-fieldset-without-a-legend": (
        "1.3.1",
        "A",
        True,
        False,
        ["legend"],
        (
            "Derived from slug/text (<fieldset> without <legend>): group container "
            "lacks header (WCAG 1.3.1 Info and Relationships A)."
        ),
        None,
    ),
    "forms-empty-legend": (
        "1.3.1",
        "A",
        True,
        False,
        ["legend"],
        (
            "Derived from slug/text (<legend></legend>): empty group title fails "
            "to label control set (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "forms-label-element-with-for-attribute-but-not-matching-id=-attribute-of-form-control": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text (label for='foo' and input id='bar'): broken "
            "programmatic label association (WCAG 1.3.1 A)."
        ),
        None,
    ),
    "forms-group-of-check-boxes-not-enclosed-in-a-fieldset": (
        "1.3.1",
        "A",
        True,
        False,
        ["fieldset"],
        (
            "Derived from slug/text: related checkboxes lack <fieldset><legend> "
            "grouping (WCAG 1.3.1 Info and Relationships A)."
        ),
        None,
    ),
    "forms-empty-label-found": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text (<label for='x'></label>): empty label element "
            "fails to name input (WCAG 1.3.1 A / 4.1.2 A)."
        ),
        None,
    ),
    "forms-two-unique-labels-but-identical-for=-attributes": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text: multiple conflicting labels pointing to "
            "single input (WCAG 1.3.1 Info and Relationships A)."
        ),
        None,
    ),
    "forms-errors-identified-with-a-poor-colour-contrast": (
        "1.4.3",
        "AA",
        True,
        False,
        ["color-contrast"],
        (
            "Derived from slug/text: red error text has contrast ratio below 4.5:1 "
            "against background (WCAG 1.4.3 Contrast AA)."
        ),
        None,
    ),
    "forms-non-unique-field-label-found": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["duplicate-label"],
        (
            "Derived from slug/text: identical label text 'Name' for first and "
            "last name creates ambiguity; best practice (2.4.6 advisory)."
        ),
        "Ambiguous repeated visible labels; best practice to make unique.",
    ),
    "forms-missing-labels-in-checkboxes": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text (<input type='checkbox'> without label): "
            "missing accessible name (WCAG 1.3.1 A / 4.1.2 A)."
        ),
        None,
    ),
    "forms-field-hint-not-associated-with-input": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["aria-describedby"],
        (
            "Derived from slug/text: hint text positioned near input but not "
            "linked via aria-describedby; best practice."
        ),
        (
            "Programmatic association via aria-describedby is recommended best "
            "practice for instructions."
        ),
    ),
    "forms-placeholder-no-label": (
        "1.3.1",
        "A",
        True,
        False,
        ["label"],
        (
            "Derived from slug/text (placeholder attribute used instead of label): "
            "placeholder disappears on input (WCAG 1.3.1 A / 3.3.2 A)."
        ),
        None,
    ),
    "forms-errors-are-not-identified": (
        "3.3.1",
        "A",
        True,
        False,
        ["error-identification"],
        (
            "Derived from slug/text: form submission fails without identifying "
            "which field errored (WCAG 3.3.1 Error Identification A)."
        ),
        None,
    ),
    "forms-form-control-that-changes-context-without-warning": (
        "3.2.2",
        "A",
        True,
        False,
        ["on-input-context-change"],
        (
            "Derived from slug/text (selecting dropdown automatically submits "
            "page): unexpected context change (WCAG 3.2.2 On Input A)."
        ),
        None,
    ),
    # --- Navigation ---
    "navigation-inadequately-sized-clickable-targets-found": (
        "2.5.8",
        "AA",
        True,
        False,
        ["target-size"],
        (
            "Derived from slug/text (tiny 10x10px links): fails WCAG 2.2 2.5.8 "
            "Target Size (Minimum) (AA)."
        ),
        "WCAG 2.1 had AAA 2.5.5; in WCAG 2.2, 2.5.8 is Level AA (minimum 24x24px).",
    ),
    # --- Keyboard Access ---
    "keyboard-access-alert-shows-for-a-short-time": (
        "2.2.1",
        "A",
        True,
        False,
        ["timing-adjustable"],
        (
            "Derived from slug/text: temporary alert vanishes before user can "
            "read/act (WCAG 2.2.1 Timing Adjustable A)."
        ),
        None,
    ),
    "keyboard-access-lightbox-close-button-doesnt-receive-focus": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        "Derived from slug/text: close button excluded from tab sequence (WCAG 2.1.1 Keyboard A).",
        None,
    ),
    "keyboard-access-focus-order-in-wrong-order": (
        "2.4.3",
        "A",
        True,
        False,
        ["focus-order"],
        (
            "Derived from slug/text: tabindex values jump randomly across page "
            "(WCAG 2.4.3 Focus Order A)."
        ),
        None,
    ),
    "keyboard-access-tabindex-greater-than-0": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["tabindex"],
        (
            "Derived from slug/text: positive tabindex disrupts natural DOM tab "
            "navigation; best practice to avoid (WCAG 2.4.3 advisory)."
        ),
        (
            "Positive tabindex is an antipattern flagged by all major linters, but "
            "technically passes 2.4.3 if order is meaningful."
        ),
    ),
    "keyboard-access-keyboard-focus-is-not-indicated-visually": (
        "2.4.7",
        "AA",
        True,
        False,
        ["focus-visible"],
        (
            "Derived from slug/text: interactive control focus indicator "
            "suppressed (WCAG 2.4.7 Focus Visible AA)."
        ),
        None,
    ),
    "keyboard-access-keyboard-focus-assigned-to-a-non-focusable-element-using-tabindex0": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["tabindex-non-interactive"],
        (
            "Derived from slug/text (<span tabindex='0'>): static text made "
            "focusable without interactive role; best practice."
        ),
        (
            "tabindex=0 on non-interactive static text is a usability antipattern; "
            "does not break 2.1.1 directly."
        ),
    ),
    "keyboard-access-concertina-items-dont-get-keyboard-focus": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        (
            "Derived from slug/text: accordion triggers cannot be focused via "
            "keyboard (WCAG 2.1.1 Keyboard A)."
        ),
        None,
    ),
    "keyboard-access-keyboard-trap": (
        "2.1.2",
        "A",
        True,
        False,
        ["keyboard-trap"],
        (
            "Derived from slug/text (focus locked inside input): user cannot Tab "
            "away from control (WCAG 2.1.2 No Keyboard Trap A)."
        ),
        None,
    ),
    "keyboard-access-dropdown-navigation-only-level-items-receive-focus": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        "Derived from slug/text: submenu items unreachable via keyboard (WCAG 2.1.1 Keyboard A).",
        None,
    ),
    "keyboard-access-dropdown-navigation-only-the-top-level-items-receive-focus": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        "Derived from slug/text: submenu flyouts unreachable via keyboard (WCAG 2.1.1 Keyboard A).",
        None,
    ),
    "keyboard-access-lightbox-esc-key-doesnt-close-the-lightbox": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        (
            "Derived from slug/text: modal dialog lacks Escape key dismiss "
            "mechanism (WCAG 2.1.1 Keyboard A)."
        ),
        None,
    ),
    "keyboard-access-link-with-a-rolebutton-does-not-work-with-space-bar": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable", "button-keyboard"],
        (
            "Derived from slug/text (role='button' lacks Space key handler "
            "expected of buttons): WCAG 2.1.1 Keyboard A / 4.1.2."
        ),
        None,
    ),
    "keyboard-access-tooltips-dont-receive-keyboard-focus": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        (
            "Derived from slug/text: tooltip triggered on mouseover cannot be "
            "shown via keyboard (WCAG 2.1.1 Keyboard A / 1.4.13 AA)."
        ),
        None,
    ),
    "keyboard-access-accesskey-attribute-used": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["accesskeys"],
        (
            "Derived from slug/text: accesskey shortcuts collide with assistive "
            "tech screen reader hotkeys; best practice to avoid."
        ),
        (
            "In WCAG 2.0 technique G101 recommended accesskey, but modern "
            "consensus considers it an accessibility barrier."
        ),
    ),
    "keyboard-access-lightbox-focus-is-not-moved-immediately-to-lightbox": (
        "2.4.3",
        "A",
        True,
        False,
        ["focus-order"],
        (
            "Derived from slug/text: opening modal leaves keyboard focus behind in "
            "background (WCAG 2.4.3 Focus Order A)."
        ),
        None,
    ),
    "keyboard-access-lightbox-focus-is-not-retained-within-the-lightbox": (
        "2.1.2",
        "A",
        True,
        False,
        ["keyboard-trap", "focus-retention"],
        (
            "Derived from slug/text: keyboard focus leaks out of modal into inert "
            "background page (WCAG 2.4.3 / 2.1.2 A)."
        ),
        None,
    ),
    "keyboard-access-fake-button-is-not-keyboard-accessible": (
        "2.1.1",
        "A",
        True,
        False,
        ["keyboard-reachable"],
        (
            "Derived from slug/text (<div onclick='...'> without tabindex or "
            "keydown handler): inaccessible fake button (WCAG 2.1.1 A)."
        ),
        None,
    ),
    # --- Frames ---
    "frames-iframe-is-missing-a-title-attribute": (
        "2.4.1",
        "A",
        True,
        False,
        ["frame-title"],
        (
            "Derived from slug/text (<iframe> with no title): screen reader cannot "
            "identify frame purpose (WCAG 2.4.1 / 4.1.2 A)."
        ),
        None,
    ),
    "frames-iframe-title-attribute-does-not-describe-the-content-or-purpose-of-the-iframe": (
        "2.4.1",
        "A",
        True,
        False,
        ["frame-title"],
        (
            "Derived from slug/text (iframe title='Untitled'): uninformative frame "
            "title (WCAG 2.4.1 / 4.1.2 A)."
        ),
        None,
    ),
    # --- CSS ---
    "css-content-is-not-readable-and-functional-when-text-is-increased": (
        "1.4.4",
        "AA",
        True,
        False,
        ["resize-text"],
        (
            "Derived from slug/text: text clips/truncates when zoom is increased "
            "to 200% (WCAG 1.4.4 Resize Text AA)."
        ),
        None,
    ),
    "css-non-decorative-content-inserted-using-css": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["css-content"],
        (
            "Derived from slug/text (informative text inserted via "
            "::before/::after): not reliably voiced by older AT; best practice."
        ),
        (
            "CSS generated content is spoken by modern screen readers, but "
            "inserting informative text via CSS is best practice antipattern."
        ),
    ),
    (
        "css-visibilityhidden-used-to-visually-hide-content-when-it-should-be-a"
        "vailable-to-screenreader"
    ): (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["hidden-content"],
        (
            "Derived from slug/text: visibility:hidden removes element from AT "
            "tree; best practice is .sr-only / clip-path."
        ),
        "Misunderstanding of CSS hiding techniques; best practice is accessible offscreen hiding.",
    ),
    "css-displaynone-used-to-visually-hide-content-when-it-should-be-available-to-screenreader": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["hidden-content"],
        (
            "Derived from slug/text: display:none hides from AT; best practice is "
            "clip-path / sr-only class."
        ),
        "Misunderstanding of CSS hiding techniques; best practice is accessible offscreen hiding.",
    ),
    "css-page-zoom-boxes-that-dont-expand-with-the-text": (
        "1.4.4",
        "AA",
        True,
        False,
        ["resize-text", "reflow"],
        (
            "Derived from slug/text (fixed height box with overflow:hidden): text "
            "truncates on 200% zoom (WCAG 1.4.4 AA / 1.4.10 AA)."
        ),
        None,
    ),
    # --- HTML ---
    "html-duplicate-id": (
        "4.1.2",
        "A",
        True,
        False,
        ["duplicate-id"],
        (
            "Derived from slug/text (multiple elements sharing same id='btn'): "
            "breaks label/aria targeting (WCAG 4.1.2 Name, Role, Value A)."
        ),
        None,
    ),
    "html-article-element-used-to-mark-up-an-element-thats-not-an-article-blog-post-etc.": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["semantic-markup"],
        (
            "Derived from slug/text (<article> used for navigation/sidebar): HTML5 "
            "semantic misuse; best practice."
        ),
        (
            "Misuse of <article> tag is an HTML5 semantic best practice issue; "
            "does not directly fail WCAG A/AA."
        ),
    ),
    "html-empty-paragraph": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["empty-paragraph"],
        (
            "Derived from slug/text (<p></p>): empty paragraph used for spacing "
            "creates empty announcements in some AT; best practice."
        ),
        (
            "Empty paragraphs used for spacing is a layout antipattern; best "
            "practice to use CSS margins."
        ),
    ),
    "html-deprecated-center-element": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["deprecated-element"],
        (
            "Derived from slug/text (<center> tag): obsolete HTML presentation "
            "element; HTML best practice."
        ),
        "Deprecated HTML4 presentation tags are not strict WCAG A/AA failures in modern browsers.",
    ),
    "html-invalid-aria-role-names": (
        "4.1.2",
        "A",
        True,
        False,
        ["aria-roles"],
        (
            "Derived from slug/text (role='foobar'): invalid ARIA role "
            "unrecognized by assistive tech (WCAG 4.1.2 Name, Role, Value A)."
        ),
        None,
    ),
    "html-object-not-embedded-accessibly-wmode-parameter-not-set-to-window": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["object-embed"],
        (
            "Derived from slug/text (<object> wmode parameter): legacy Flash embed "
            "parameter; obsolete best practice."
        ),
        "Legacy Flash embedding technique; best practice.",
    ),
    "html-spacer-image-found": (
        "1.1.1",
        "A",
        True,
        False,
        ["image-alt"],
        (
            "Derived from slug/text (<img src='spacer.gif' width='10'> without "
            "alt=''): spacer image voiced by AT (WCAG 1.1.1 A)."
        ),
        None,
    ),
    "html-inline-style-adds-colour": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["inline-style"],
        (
            "Derived from slug/text (style='color:red'): inline styling rather "
            "than CSS classes; maintainability best practice."
        ),
        "Inline styles are valid HTML; separation of concerns best practice.",
    ),
    "html-start-and-close-tags-dont-match": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["valid-markup"],
        (
            "Derived from slug/text (unclosed/mismatched tags): WCAG 4.1.1 Parsing "
            "(A) was marked obsolete/removed in WCAG 2.2; best practice."
        ),
        (
            "WCAG 4.1.1 Parsing was Level A in WCAG 2.0/2.1 when GDS audit was "
            "run, but removed in WCAG 2.2. Marked best_practice_only under WCAG "
            "2.2."
        ),
    ),
    "html-pre-element-without-code-element-inside-it": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["pre-without-code"],
        (
            "Derived from slug/text (<pre> without <code>): semantic markup "
            "recommendation for code blocks; best practice."
        ),
        "Using <pre> without <code> is valid HTML, but standard convention for code snippets.",
    ),
    "html-deprecated-font-element": (
        "Best Practice",
        "Best Practice",
        False,
        True,
        ["deprecated-element"],
        (
            "Derived from slug/text (<font color='blue'>): obsolete HTML "
            "presentation element; best practice."
        ),
        "Deprecated HTML presentation element; best practice.",
    ),
}


def build_expected_findings() -> dict[str, dict]:
    """Parse benchmark HTML and build the findings dataset."""
    with open(SOURCE_PAGE_413, encoding="utf-8") as f:
        soup = BeautifulSoup(f, "html.parser")

    # Also parse results.html to get original axe outcomes
    axe_outcomes: dict[str, str] = {}
    if SOURCE_PAGE_412.exists():
        with open(SOURCE_PAGE_412, encoding="utf-8") as f:
            results_soup = BeautifulSoup(f, "html.parser")
        for tr in results_soup.find("tbody").find_all("tr"):
            th = tr.find("th")
            if th and th.find("a"):
                href = th.find("a").get("href", "")
                slug = href.split("#")[-1]
                tds = tr.find_all("td")
                if len(tds) >= 5:
                    axe_outcomes[slug] = tds[4].text.strip()

    findings: dict[str, dict] = {}
    current_cat = None

    for el in soup.find("main").find_all(["h2", "h3"]):
        if el.name == "h2" and el.parent.name == "main":
            current_cat = el.text.strip()
        elif el.name == "h3":
            a = el.find("a")
            if a and a.get("href") and a.get("href").startswith("tests/"):
                test_page = a.get("href")
                title = a.text.strip()
                slug = el.get("id") or test_page.replace("tests/", "").replace(".html", "")

                desc_parts = []
                curr = el.next_sibling
                while curr and getattr(curr, "name", None) not in ["h2", "h3"]:
                    if hasattr(curr, "text"):
                        t = curr.text.strip()
                        if t:
                            desc_parts.append(t)
                    curr = curr.next_sibling
                description = " ".join(desc_parts)[:500]

                mapping = METADATA.get(slug)
                if not mapping:
                    raise KeyError(f"No metadata mapping defined for slug: {slug}")

                (
                    wcag_criterion,
                    wcag_level,
                    wcag_AA,
                    best_practice_only,
                    expected_rules,
                    source,
                    unsure_reason,
                ) = mapping

                entry = {
                    "url": f"{BASE_URL}{test_page}",
                    "test_page": test_page,
                    "slug": slug,
                    "title": title,
                    "category": current_cat or "Unknown",
                    "description": description,
                    "wcag_criterion": wcag_criterion,
                    "wcag_level": wcag_level,
                    "wcag_AA": wcag_AA,
                    "best_practice_only": best_practice_only,
                    "is_wcag_a_aa": wcag_AA,
                    "is_best_practice": best_practice_only,
                    "expected_rules": expected_rules,
                    "source": source,
                    "unsure_reason": unsure_reason,
                    "axe_expected_outcome": axe_outcomes.get(slug, "Unknown"),
                }
                findings[test_page] = entry

    return findings


def main() -> None:
    findings = build_expected_findings()
    print(f"Built {len(findings)} expected finding entries.")

    for dest in DESTINATIONS:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(findings, f, indent=2)
        print(f"Wrote to {dest}")


if __name__ == "__main__":
    main()
