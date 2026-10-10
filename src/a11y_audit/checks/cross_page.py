"""Cross-page consistency checks."""

from collections.abc import Iterable
from typing import Any

from ._common import persist_result
from .rules import (
    CONSISTENT_HELP,
    CONSISTENT_IDENTIFICATION,
    CONSISTENT_NAVIGATION,
    PAGE_TITLE,
    SKIP_LINK,
    UNIQUE_PAGE_TITLE,
)


def check_cross_page(
    pages: Iterable[dict[str, Any]],
    conn: Any = None,
    scan_id: int | None = None,
) -> list[dict[str, Any]]:
    """Compare navigation, help placement, titles, and skip links across pages."""
    items = list(pages)
    if not items:
        return []
    nav_signatures = {tuple(page.get("nav", ())) for page in items}
    help_signatures = {tuple(page.get("help", ())) for page in items}
    titles = [str(page.get("title", "")).strip() for page in items]
    results = []
    for rule_id, criterion, failed, title in (
        (CONSISTENT_NAVIGATION, "3.2.3", len(nav_signatures) > 1, "Navigation is inconsistent"),
        (
            CONSISTENT_IDENTIFICATION,
            "3.2.4",
            len(nav_signatures) > 1,
            "Repeated controls are inconsistent",
        ),
        (CONSISTENT_HELP, "3.2.6", len(help_signatures) > 1, "Help placement is inconsistent"),
        (PAGE_TITLE, "2.4.2", any(not title for title in titles), "A page has no title"),
        (
            UNIQUE_PAGE_TITLE,
            "2.4.2",
            len(set(titles)) != len(titles),
            "Page titles are not unique",
        ),
        (
            SKIP_LINK,
            "2.4.1",
            any(not page.get("skip_link") for page in items),
            "A page has no skip link",
        ),
    ):
        results.append(
            persist_result(
                conn,
                None,
                rule_id=rule_id,
                criterion=criterion,
                result="FAIL" if failed else "PASS",
                detail={"title": title if failed else f"{title} passed"},
            )
        )
    return results
