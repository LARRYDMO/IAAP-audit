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


def check_skip_link(
    page: Any,
    conn: Any = None,
    page_id: int | None = None,
    max_focusables: int = 5,
) -> list[dict[str, Any]]:
    """Check an early focusable skip link and its same-document target."""
    result = page.evaluate(
        """(limit) => {
          const selector = 'a[href^="#"]';
          const links = [...document.querySelectorAll(selector)];
          const focusable = links.filter((link) => {
            const index = [...document.querySelectorAll(
              'a[href],button,input,select,textarea,[tabindex]:not([tabindex="-1"])'
            )].indexOf(link);
            return index >= 0 && index < limit;
          });
          const candidate = focusable[0];
          if (!candidate) {
            const main = document.querySelector(
              'main, [role="main"], [role="banner"], [role="navigation"], ' +
              '[role="complementary"], [role="contentinfo"], h1,h2,h3,h4,h5,h6'
            );
            return {
              state: main ? "PASS" : "INCONCLUSIVE",
              reason: main ? "No skip link, but main content landmarks and headings exist."
                : "No early skip link or clear main content target was found."
            };
          }
          const targetId = candidate.getAttribute("href").slice(1);
          const target = document.getElementById(targetId);
          const targetRole = target && (
            target.tagName.toLowerCase() === "main" ||
            ["H1","H2","H3","H4","H5","H6"].includes(target.tagName) ||
            ["main","banner","navigation","complementary","contentinfo","region"]
              .includes(target.getAttribute("role"))
          );
          if (!target) return {state: "FAIL", reason: "Skip-link target does not exist."};
          if (!targetRole) {
            return {
              state: "INCONCLUSIVE",
              reason: "Target exists but is not a clear landmark or heading."
            };
          }
          candidate.focus();
          return {
            state: document.activeElement === candidate ? "PASS" : "FAIL",
            reason: document.activeElement === candidate
              ? "Early skip link focuses successfully." : "Skip link is not focusable."
          };
        }""",
        max_focusables,
    )
    return [
        persist_result(
            conn,
            page_id,
            rule_id=SKIP_LINK,
            criterion="2.4.1",
            result=result["state"],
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

    # 3.2.6 Consistent Help: if help mechanism is offered on multiple pages,
    # it must appear in the same relative order (header/main/footer).
    pages_with_help = []
    help_by_url: dict[str, Any] = {}
    for page in items:
        raw_help = page.get("help") or []
        help_list = raw_help if isinstance(raw_help, list) else []
        p_url = str(page.get("url") or "")
        help_by_url[p_url] = help_list
        if help_list:
            sections = tuple(h.get("section", "other") for h in help_list if isinstance(h, dict))
            pages_with_help.append((p_url, help_list, sections))

    help_inconsistent = False
    if len(pages_with_help) >= 2:
        section_patterns = {p[2] for p in pages_with_help}
        help_inconsistent = len(section_patterns) > 1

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
