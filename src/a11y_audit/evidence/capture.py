"""Evidence capture for rendered pages and flagged elements."""

import hashlib
import json
import logging
import sqlite3
from pathlib import Path
from typing import Any

from ..db import repo

LOGGER = logging.getLogger(__name__)


def _write_artifact(path: Path, data: bytes) -> str:
    """Write an immutable artifact and return its SHA-256 digest."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _record_file(
    conn: sqlite3.Connection,
    page_id: int,
    evidence_type: str,
    path: Path,
    content: str | None = None,
    finding_id: int | None = None,
) -> int:
    """Record an artifact path and digest in the evidence table."""
    return repo.add_evidence(
        conn,
        evidence_type=evidence_type,
        finding_id=finding_id,
        page_id=page_id,
        content=content,
        file_path=str(path),
        sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )


def _accessibility_tree(page: Any) -> dict[str, Any]:
    """Capture the browser accessibility tree using the Chromium CDP session."""
    session = page.context.new_cdp_session(page)
    try:
        return session.send("Accessibility.getFullAXTree")
    finally:
        session.detach()


def capture_page(
    page: Any,
    output_dir: str | Path,
    scan_id: int | str,
    page_id: int,
    conn: sqlite3.Connection,
    flagged_elements: list[dict[str, Any]] | None = None,
    include_page_artifacts: bool = True,
) -> dict[str, Path]:
    """Capture page-level and flagged-element evidence and persist its metadata."""
    root = Path(output_dir) / str(scan_id)
    html_path = root / f"page-{page_id}.html"
    screenshot_path = root / f"page-{page_id}.png"
    tree_path = root / f"page-{page_id}.accessibility.json"

    if include_page_artifacts:
        html = page.content().encode("utf-8")
        _write_artifact(html_path, html)
        _record_file(conn, page_id, "rendered_html", html_path)

        _write_artifact(screenshot_path, page.screenshot(full_page=True))
        _record_file(conn, page_id, "full_page_screenshot", screenshot_path)

        tree_bytes = json.dumps(_accessibility_tree(page), indent=2, sort_keys=True).encode("utf-8")
        _write_artifact(tree_path, tree_bytes)
        _record_file(conn, page_id, "accessibility_tree", tree_path)

    for index, element in enumerate(flagged_elements or []):
        selector = str(element.get("selector") or element.get("target") or "")
        snippet = str(element.get("html") or "")
        prefix = root / f"page-{page_id}-element-{index}"
        finding_id = element.get("finding_id")
        snippet_path = prefix.with_suffix(".html")
        screenshot_element_path = prefix.with_suffix(".png")
        _write_artifact(snippet_path, snippet.encode("utf-8"))
        _record_file(
            conn,
            page_id,
            "element_snippet",
            snippet_path,
            content=selector,
            finding_id=finding_id,
        )
        if selector:
            locator = page.locator(selector).first
            try:
                if locator.is_visible(timeout=1000):
                    _write_artifact(screenshot_element_path, locator.screenshot(timeout=5000))
                    _record_file(
                        conn,
                        page_id,
                        "element_screenshot",
                        screenshot_element_path,
                        content=selector,
                        finding_id=finding_id,
                    )
                else:
                    LOGGER.warning(
                        "Skipping hidden element screenshot page_id=%s selector=%s",
                        page_id,
                        selector,
                    )
            except Exception as exc:  # Playwright errors vary by browser/version.
                LOGGER.warning(
                    "Skipping element screenshot page_id=%s selector=%s error=%s",
                    page_id,
                    selector,
                    exc,
                )
    return {
        "html": html_path,
        "screenshot": screenshot_path,
        "accessibility_tree": tree_path,
    }
