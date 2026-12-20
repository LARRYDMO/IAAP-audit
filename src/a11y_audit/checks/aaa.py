"""Conservative rendered AAA probes, enabled only in the explicit AAA profile.

These checks never activate controls or submit data. Measurements describe the
observed state; essential-purpose exceptions and semantic judgments remain review
items instead of being promoted to unsupported failures or full-criterion passes.
"""

import re
import sqlite3
from typing import Any

from ._common import persist_result
from .accessible_name import evaluate_with_names, name_evidence
from .rules import LINK_PURPOSE_ONLY, TARGET_SIZE_ENHANCED
from .visual import VISUAL_HELPERS_JS

_GENERIC_NAME = re.compile(
    r"^(?:click(?:\s+here)?|here|read\s+more|learn\s+more|more(?:\s+(?:info|details))?|"
    r"link|details|view|open|go|continue|download)$", re.I,
)

AAA_TARGETS_SCRIPT = "() => {\n" + VISUAL_HELPERS_JS + r"""
  return [...document.querySelectorAll(
    'a[href],button,input:not([type=hidden]),select,textarea,[role=button],' +
    '[role=link],[role=checkbox],[role=radio],[role=switch],[role=slider]'
  )].filter(el => !isVisuallyHidden(el) && !el.disabled &&
      el.getAttribute('aria-disabled') !== 'true' && !el.closest('[inert]'))
    .map(el => {
      const rect = el.getBoundingClientRect();
      const nameInfo = a11yName(el);
      const identity = stableTargetSelector(el);
      // Recognize only an actual link embedded in prose. A standalone short
      // link inside a paragraph or list is not automatically an inline exception.
      const block = el.closest('p,li,dd,dt,blockquote');
      const surrounding = block ? [...block.childNodes].some(node =>
        node !== el && !el.contains(node) &&
        (node.nodeType === Node.TEXT_NODE ||
         (node.nodeType === Node.ELEMENT_NODE && !node.contains(el) &&
          !node.matches('a,button,input,select,textarea'))) &&
        /\S/.test(node.textContent || '')) : false;
      return {
        selector: identity.selector, selector_match_count: identity.match_count,
        tag: el.localName, html: cleanObservedHTML(el),
        width: rect.width, height: rect.height,
        inline_exception: el.matches('a[href]') && surrounding,
        href: el.matches('a[href]') ? el.href : '',
        is_link: el.matches('a[href],[role=link]'),
        nameInfo, accessibleName: nameInfo.name,
        visibleText: (el.innerText || '').replace(/\s+/g, ' ').trim()
      };
    });
}"""


def check_aaa(
    page: Any,
    conn: sqlite3.Connection | None = None,
    page_id: int | None = None,
) -> list[dict[str, Any]]:
    """Measure 44px targets and flag generic link-only purposes for verification."""
    targets = evaluate_with_names(page, AAA_TARGETS_SCRIPT)
    results: list[dict[str, Any]] = []
    for target in targets:
        width, height = target["width"], target["height"]
        meets_size = width >= 44 and height >= 44
        inline = bool(target.get("inline_exception"))
        # Only identical, non-fragment link destinations with a descriptive and
        # matching accessible name support an observed equivalent-target signal.
        # It remains a review signal: app handlers can change link behavior.
        equivalent_candidates = [
            other["selector"] for other in targets
            if other is not target and target.get("href")
            and other.get("href") == target["href"]
            and other.get("accessibleName") == target.get("accessibleName")
            and bool(target.get("accessibleName"))
            and other["width"] >= 44 and other["height"] >= 44
        ]
        outcome = "PASS" if meets_size else "NOT_APPLICABLE" if inline else "NEEDS_REVIEW"
        detail = {
            "title": "Pointer target size (enhanced, 44 by 44 CSS pixels)",
            "selector": target["selector"],
            "expected_condition": (
                "Pointer target is at least 44 by 44 CSS pixels or has a valid AAA exception."
            ),
            "observed_condition": f"Measured target is {width:g} by {height:g} CSS pixels.",
            "html": target["html"], "selector_match_count": target["selector_match_count"],
            "target_measurements": {
                "width": width, "height": height, "required_width": 44,
                "required_height": 44, "inline_exception": inline,
                "possible_equivalent_targets": equivalent_candidates,
            },
            "validation_scope": "observed_top_document_targets",
            "recommendation": (
                "Increase the actual clickable area to at least 44px in both dimensions. "
                "Verify equivalent-target, inline, unmodified user-agent "
                "and essential-presentation exceptions. "
                "Spacing alone is not an exception to 2.5.5."
            ),
            "manual_review_reason": (
                "Undersized measurement alone cannot establish that all AAA exceptions are absent."
                if outcome == "NEEDS_REVIEW" else
                "Dynamic states and uninspected frames remain outside this measurement."
            ),
        }
        results.append(persist_result(
            conn, page_id, rule_id=TARGET_SIZE_ENHANCED, result=outcome,
            criterion="2.5.5", selector=target["selector"], detail=detail,
        ))
        if target.get("is_link") and (
            not target.get("accessibleName")
            or _GENERIC_NAME.fullmatch(target["accessibleName"].strip())
        ):
            results.append(persist_result(
                conn, page_id, rule_id=LINK_PURPOSE_ONLY, result="NEEDS_REVIEW",
                criterion="2.4.9", selector=target["selector"], detail={
                    "title": "Link purpose needs a descriptive link-only name",
                    "selector": target["selector"],
                    "expected_condition": (
                        "A mechanism exposes the purpose from the link text alone."
                    ),
                    "observed_condition": (
                        f"Observed accessible name: {target.get('accessibleName') or '(empty)'}."
                    ),
                    "html": target["html"], "selector_match_count": target["selector_match_count"],
                    "recommendation": (
                        "Use a specific destination or action in the accessible link name. "
                        "Verify any mechanism supplying a descriptive link-only version "
                        "and the generally-ambiguous exception."
                    ),
                    "validation_scope": "observed_link_name_heuristic",
                    **name_evidence(target),
                },
            ))
    if not targets:
        results.append(persist_result(
            conn, page_id, rule_id=TARGET_SIZE_ENHANCED, result="NOT_APPLICABLE",
            criterion="2.5.5", detail={
                "title": "No visible enabled pointer targets found in the inspected top document",
                "validation_scope": "observed_top_document_targets",
                "manual_review_reason": (
                    "Other states, custom event targets and frames "
                    "are not covered by this inventory."
                ),
            },
        ))
    return results
