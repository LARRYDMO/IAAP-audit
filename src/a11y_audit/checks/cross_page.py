"""Page-scoped and scan-scoped navigation checks."""

from collections.abc import Iterable
from typing import Any

from ._common import persist_result, persist_scan_result
from .rules import (
    CONSISTENT_HELP,
    CONSISTENT_IDENTIFICATION,
    CONSISTENT_NAVIGATION,
    PAGE_TITLE,
    SKIP_LINK,
    UNIQUE_PAGE_TITLE,
)

LANDMARK_ROLES = {
    "banner",
    "complementary",
    "contentinfo",
    "main",
    "navigation",
    "region",
}

SKIP_LINK_INSPECTION = r"""(limit = 5) => {
  limit = Number.isInteger(limit) && limit >= 0 ? limit : 5;
  const excludedRegions = 'nav,header,[role="navigation"],[role="banner"]';
  const headingSelector = 'h1,h2,h3,h4,h5,h6,[role="heading"][aria-level]';
  const rendered = (element) => {
    if (!element || element.closest('[hidden],[inert],[aria-hidden="true"]')) return false;
    const style = getComputedStyle(element);
    return style.display !== 'none' && !['hidden', 'collapse'].includes(style.visibility)
      && element.getClientRects().length > 0;
  };
  const tabbable = (element) => rendered(element) && element.tabIndex >= 0
    && !element.matches(':disabled');
  const controls = [...document.querySelectorAll(
    'a[href],button,input:not([type="hidden"]),select,textarea,[tabindex]'
  )];
  const tabOrder = controls.filter(tabbable).sort((left, right) => {
    const leftOrder = left.tabIndex > 0 ? left.tabIndex : Infinity;
    const rightOrder = right.tabIndex > 0 ? right.tabIndex : Infinity;
    return leftOrder === rightOrder ? 0 : leftOrder - rightOrder;
  });
  const contentTarget = (element) => rendered(element)
    && !element.closest(excludedRegions)
    && (element.matches('main,[role="main"],' + headingSelector)
      || /^(main|content)(?:$|[-_])/i.test(element.id));
  const hasMain = [...document.querySelectorAll('main,[role="main"]')].some(rendered);
  const hasNav = [...document.querySelectorAll('nav,[role="navigation"]')].some(rendered);
  const hasHeader = [...document.querySelectorAll('header,[role="banner"]')].some(rendered);
  const hasH1 = [...document.querySelectorAll('h1,[role="heading"][aria-level="1"]')]
    .some(rendered);
  const alternative = [...document.querySelectorAll('main,[role="main"],' + headingSelector)]
    .some(contentTarget);
  const base = {hasMain, hasNav, hasHeader, hasH1, interactiveCount: tabOrder.length};
  const output = (state, reason, candidate = null, verified = false) => ({
    ...base, state, skipLinkState: state, reason, hasSkipLink: verified,
    skipLinkHtml: candidate ? candidate.outerHTML.slice(0, 400) : '',
    skipLinkSelector: candidate
      ? (candidate.id ? '#' + CSS.escape(candidate.id)
        : 'a[href="' + CSS.escape(candidate.getAttribute('href')) + '"]') : ''
  });
  let broken = null;
  for (const link of document.querySelectorAll('a[href^="#"]')) {
    const href = link.getAttribute('href');
    let targetId;
    try { targetId = decodeURIComponent(href.slice(1)); }
    catch { targetId = href.slice(1); }
    const target = document.getElementById(targetId);
    const text = [link.textContent, link.getAttribute('aria-label'), link.getAttribute('title')]
      .filter(Boolean).join(' ');
    const intended = /\b(skip|bypass)\b|\b(main|primary)\s+content\b/i.test(text);
    const mainDestination = target && target.matches('main,[role="main"]');
    if (!intended && !mainDestination && !/^(main|content)(?:$|[-_])/i.test(targetId)) continue;
    const tabIndex = tabOrder.indexOf(link);
    const preceding = tabOrder.filter(control =>
      control.compareDocumentPosition(link) & Node.DOCUMENT_POSITION_FOLLOWING
    ).length;
    if ((tabIndex >= 0 ? tabIndex : preceding) >= limit) continue;
    let reason = '';
    let uncertain = false;
    if (!target) reason = 'Skip-link target does not exist.';
    else if (!contentTarget(target)) {
      reason = 'Skip-link target is not visible main content or a content heading.';
      uncertain = true;
    } else if (!tabbable(link)) reason = 'Skip link is not keyboard focusable.';
    else {
      const previous = document.activeElement;
      link.focus();
      const focused = document.activeElement === link && rendered(link);
      if (previous && typeof previous.focus === 'function') previous.focus();
      if (document.activeElement === link && previous !== link) link.blur();
      if (focused) return output(
        'PASS', 'An early keyboard-focusable skip link points to visible main content.', link, true
      );
      reason = 'Skip link could not receive keyboard focus.';
    }
    if (!broken) broken = {link, reason, uncertain};
  }
  if (!hasNav && !hasHeader && tabOrder.length <= 3) {
    return output('PASS', 'No navigation or header blocks requiring bypass were observed.');
  }
  if (broken) return output(
    alternative || broken.uncertain ? 'INCONCLUSIVE' : 'FAIL',
    broken.reason + (alternative ? ' Alternative main or heading evidence needs review.' : ''),
    broken.link
  );
  return output('INCONCLUSIVE', alternative
    ? 'Main or heading evidence exists, but no early working skip link was verified.'
    : 'No early working skip link or clear content bypass was verified.');
}"""


def check_skip_link(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
    max_focusables: int = 5,
) -> list[dict[str, Any]]:
    """Check an early focusable skip link and its same-document target."""
    result = page.evaluate(SKIP_LINK_INSPECTION, max_focusables)
    return [
        persist_result(
            conn,
            page_id,
            rule_id=SKIP_LINK,
            criterion="2.4.1",
            result=result["state"],
            selector=result.get("skipLinkSelector", ""),
            dom_snippet=result.get("skipLinkHtml"),
            detail={"title": "Skip link", "description": result["reason"]},
        )
    ]


def check_page_metadata(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
    max_focusables: int = 5,
) -> list[dict[str, Any]]:
    """Run page-title and page-scoped skip-link checks."""
    title = str(page.title() or "").strip()
    results = [
        persist_result(
            conn,
            page_id,
            rule_id=PAGE_TITLE,
            criterion="2.4.2",
            result="PASS" if title else "FAIL",
            detail={"title": "Page title" if title else "Page has no title"},
        )
    ]
    results.extend(check_skip_link(page, conn, page_id, max_focusables))
    return results


def check_cross_page(
    pages: Iterable[dict[str, Any]],
    conn: Any = None,
    scan_id: int | None = None,
) -> list[dict[str, Any]]:
    """Compare scan-level consistency rules across inspected comparable pages."""
    all_items = list(pages)
    # Filter for comparable pages that have an inspectable shell DOM (excluding blank pages)
    items = [
        p
        for p in all_items
        if str(p.get("render_quality") or "OK").upper()
        not in {"BLANK", "BLANK_CANVAS_ONLY"}
    ]
    if len(items) < 2:
        if conn is None or scan_id is None:
            return []
        reason = (
            f"Cross-page evaluation requires at least 2 inspected comparable pages; "
            f"{len(items)} page(s) inspected."
        )
        return [
            persist_scan_result(
                conn,
                scan_id,
                rule_id=rule_id,
                criterion=criterion,
                result="NOT_TESTED",
                detail={
                    "title": (
                        f"Criterion {criterion} not tested: "
                        "requires multiple comparable pages"
                    ),
                    "description": reason,
                    "comparable_pages_count": len(items),
                },
            )
            for rule_id, criterion in (
                (CONSISTENT_NAVIGATION, "3.2.3"),
                (CONSISTENT_IDENTIFICATION, "3.2.4"),
                (CONSISTENT_HELP, "3.2.6"),
                (UNIQUE_PAGE_TITLE, "2.4.2"),
            )
        ]
    nav_signatures = {tuple(page.get("nav", ())) for page in items}
    titles = [str(page.get("title", "")).strip() for page in items]
    titles_by_url = {page.get("url", ""): str(page.get("title", "")).strip() for page in items}
    from collections import Counter

    title_counts = Counter(titles)
    dup_titles = {t for t, count in title_counts.items() if count > 1 and t}
    has_dup_titles = bool(dup_titles)

    # Compare help inside repeated components only. An extra main-content email
    # does not change the relative order of repeated header/footer help mechanisms.
    from collections import Counter
    from math import ceil

    component_counts: Counter[str] = Counter()
    for page in items:
        component_counts.update({str(h.get("component_hash")) for h in page.get("help", [])
                                 if isinstance(h, dict) and h.get("component_hash")})
    repeated_components = {key for key, count in component_counts.items()
                           if count >= ceil(len(items) * .8)}

    def help_key(help_item: dict[str, Any]) -> str:
        return str(help_item.get("help_key") or help_item.get("href") or
                   help_item.get("text") or "").strip().casefold()

    help_by_url: dict[str, Any] = {}
    key_counts: Counter[str] = Counter()
    for page in items:
        repeated = [h for h in page.get("help", []) if isinstance(h, dict) and (
            h.get("section") in {"header", "footer", "nav", "navigation", "banner", "contentinfo"}
            or str(h.get("component_hash") or "") in repeated_components)]
        help_by_url[str(page.get("url") or "")] = repeated
        key_counts.update({help_key(h) for h in repeated if help_key(h)})
    repeated_keys = {key for key, count in key_counts.items() if count >= 2}
    pages_with_help = []
    patterns = set()
    for page in items:
        url = str(page.get("url") or "")
        help_list = [h for h in help_by_url[url] if help_key(h) in repeated_keys]
        help_by_url[url] = help_list
        sequence = tuple((h.get("section", "other"), help_key(h)) for h in help_list)
        patterns.add(sequence)
        if help_list:
            pages_with_help.append((url, help_list, sequence))
    help_inconsistent = bool(repeated_keys) and len(patterns) > 1

    results = []

    # 1. 3.2.3 Consistent Navigation (Heuristic -> NEEDS_REVIEW, not FAIL)
    nav_failed = len(nav_signatures) > 1
    nav_title = "Navigation order requires review" if nav_failed else "Navigation is consistent"
    results.append(
        persist_scan_result(
            conn,
            scan_id,
            rule_id=CONSISTENT_NAVIGATION,
            criterion="3.2.3",
            result="NEEDS_REVIEW" if nav_failed else "PASS",
            detail={
                "title": nav_title,
                "signature": "Consistent navigation across pages",
                "affected_pages": [page.get("url", "") for page in items],
                "page_items": [
                    {"url": u, "navigation": str(page.get("nav", ()))}
                    for u, page in [(p.get("url", ""), p) for p in items]
                ],
            },
        )
    )

    # 2. 3.2.4 Consistent Identification (Heuristic -> NEEDS_REVIEW, not FAIL)
    ident_title = (
        "Repeated controls require review" if nav_failed else "Repeated controls are consistent"
    )
    results.append(
        persist_scan_result(
            conn,
            scan_id,
            rule_id=CONSISTENT_IDENTIFICATION,
            criterion="3.2.4",
            result="NEEDS_REVIEW" if nav_failed else "PASS",
            detail={
                "title": ident_title,
                "signature": "Consistent identification across pages",
                "affected_pages": [page.get("url", "") for page in items],
                "page_items": [
                    {"url": u, "controls": str(page.get("nav", ()))}
                    for u, page in [(p.get("url", ""), p) for p in items]
                ],
            },
        )
    )

    # 3. 3.2.6 Consistent Help (Heuristic -> NEEDS_REVIEW with observed positions, not FAIL)
    if len(pages_with_help) < 2:
        help_result = "PASS" if pages_with_help else "NOT_APPLICABLE"
        help_desc = "Help mechanism present on at most one page (consistent order not applicable)."
    elif help_inconsistent:
        help_result = "NEEDS_REVIEW"
        help_desc = (
            "Help mechanisms detected across pages with differing landmark placements or orders."
        )
    else:
        help_result = "PASS"
        help_desc = "Help mechanisms appear in consistent relative order across sampled pages."

    help_title = (
        "Help mechanism placement requires review"
        if help_inconsistent
        else "Help placement is consistent"
    )
    help_affected = (
        [p[0] for p in pages_with_help] if pages_with_help else [p.get("url", "") for p in items]
    )
    results.append(
        persist_scan_result(
            conn,
            scan_id,
            rule_id=CONSISTENT_HELP,
            criterion="3.2.6",
            result=help_result,
            detail={
                "title": help_title,
                "description": help_desc,
                "signature": "Consistent help across pages",
                "affected_pages": help_affected,
                "page_items": [
                    {
                        "url": u,
                        "help_link_location": ", ".join(
                            f"{h.get('section', 'other')}: {h.get('text', '')}"
                            for h in (help_by_url.get(u) or [])
                            if isinstance(h, dict)
                        )
                        or "None",
                    }
                    for u in [p.get("url", "") for p in items]
                ],
            },
        )
    )

    # 4. 2.4.2 Unique Page Title (Heuristic -> NEEDS_REVIEW with list of pages, not FAIL)
    import urllib.parse

    dup_pages = [
        page.get("url", "") for page in items if str(page.get("title", "")).strip() in dup_titles
    ]
    title_res_title = (
        "Duplicate page titles detected across distinct pages"
        if has_dup_titles
        else "Page titles are unique"
    )

    title_proposals: list[dict[str, str]] = []
    table_str = ""
    if has_dup_titles:
        site_names: list[str] = []
        for it in items:
            u = it.get("url", "")
            parsed = urllib.parse.urlparse(u)
            if parsed.netloc:
                parts = [
                    p.capitalize()
                    for p in parsed.netloc.split(":")[0].split(".")
                    if p.lower() not in {"www", "com", "org", "net", "io", "in"}
                ]
                if parts:
                    site_names.append(" ".join(parts))
        site_name = site_names[0] if site_names else "Site"

        for it in items:
            u = it.get("url", "")
            curr_t = str(it.get("title", "")).strip()
            if curr_t not in dup_titles:
                continue
            h1 = str(it.get("h1") or "").strip()
            parsed = urllib.parse.urlparse(u)
            q = urllib.parse.parse_qs(parsed.query)
            cand = ""
            if h1:
                cand = h1
            elif "title" in q:
                cand = urllib.parse.unquote(q["title"][0]).strip()
            elif parsed.path and parsed.path != "/":
                slug = (
                    parsed.path.strip("/")
                    .split("/")[-1]
                    .replace(".html", "")
                    .replace(".php", "")
                )
                cand = " ".join(
                    p.capitalize() for p in slug.replace("-", " ").replace("_", " ").split()
                )
            else:
                cand = "Home"

            proposed = f"{cand} – {site_name}"
            title_proposals.append(
                {
                    "url": u,
                    "current_title": curr_t,
                    "proposed_title": proposed,
                }
            )

        table_rows = [
            "Proposed unique page titles:\n",
            "| Page URL | Current Title | Proposed Title |",
            "| :--- | :--- | :--- |",
        ]
        for prop in title_proposals:
            table_rows.append(
                f"| `{prop['url']}` | {prop['current_title']} | **{prop['proposed_title']}** |"
            )
        table_str = "\n".join(table_rows)

    title_res_desc = (
        f"Duplicate title(s) {sorted(dup_titles)} detected on {len(dup_pages)} pages. "
        "Auditor should verify if each title sufficiently describes topic or purpose.\n\n"
        f"{table_str}"
        if has_dup_titles
        else "Page titles are unique across distinct pages."
    )
    results.append(
        persist_scan_result(
            conn,
            scan_id,
            rule_id=UNIQUE_PAGE_TITLE,
            criterion="2.4.2",
            result="NEEDS_REVIEW" if has_dup_titles else "PASS",
            detail={
                "title": title_res_title,
                "description": title_res_desc,
                "signature": "Page titles unique across pages",
                "affected_pages": (
                    dup_pages if has_dup_titles else [page.get("url", "") for page in items]
                ),
                "page_items": [{"url": u, "title": t} for u, t in titles_by_url.items()],
                "duplicate_title_proposals": title_proposals,
            },
        )
    )

    return results
