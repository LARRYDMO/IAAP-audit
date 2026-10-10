"""Accessible HTML, PDF, and optional DOCX report generation."""

import html
import re
import sqlite3
from collections import Counter
from collections.abc import Mapping
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..coverage.checklist import build_checklist
from ..coverage.matrix import build_matrix, matrix_counts
from ..decision.engine import DecisionEngine

_BANNED_WORDS = re.compile(r"\b(?:compliant|certified)\b", re.IGNORECASE)
_PRINCIPLES = {
    "1": "Perceivable",
    "2": "Operable",
    "3": "Understandable",
    "4": "Robust",
}


def _safe_text(value: Any) -> str:
    """Convert report data to wording that does not make prohibited claims."""
    text = "" if value is None else str(value)
    return _BANNED_WORDS.sub(
        lambda match: (
            "meeting requirements"
            if match.group(0).lower() == "compliant"
            else "officially reviewed"
        ),
        text,
    )


def _row_dict(row: sqlite3.Row | Mapping[str, Any]) -> dict[str, Any]:
    """Make SQLite rows and ordinary mappings template-friendly."""
    return {key: _safe_text(value) for key, value in dict(row).items()}


def _template_environment() -> Environment:
    """Create the report template environment."""
    template_dir = Path(__file__).with_name("templates")
    return Environment(
        loader=FileSystemLoader(template_dir),
        autoescape=select_autoescape(["html", "xml"]),
    )


def _finding_data(
    conn: sqlite3.Connection,
    scan_id: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Load findings and inconclusive checks with their page/evidence context."""
    findings: list[dict[str, Any]] = []
    rows = conn.execute(
        """
        SELECT f.*, cr.result, cr.confidence, cr.detail, p.url
        FROM findings f
        JOIN check_results cr ON cr.id = f.check_result_id
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.result = 'FAIL'
        ORDER BY CASE f.severity
          WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2
          WHEN 'MEDIUM' THEN 3 WHEN 'LOW' THEN 4 ELSE 5 END,
          f.public_id
        """,
        (scan_id,),
    ).fetchall()
    for row in rows:
        item = _row_dict(row)
        item["evidence"] = [
            _row_dict(evidence)
            for evidence in conn.execute(
                """
                SELECT e.* FROM evidence e
                WHERE e.finding_id = ? OR (e.page_id = (
                    SELECT page_id FROM check_results WHERE id = ?
                ) AND e.finding_id IS NULL)
                ORDER BY e.id
                """,
                (row["id"], row["check_result_id"]),
            ).fetchall()
        ]
        findings.append(item)

    inconclusive = [
        _row_dict(row)
        for row in conn.execute(
            """
            SELECT cr.*, p.url
            FROM check_results cr JOIN pages p ON p.id = cr.page_id
            WHERE p.scan_id = ? AND cr.result = 'INCONCLUSIVE'
            ORDER BY cr.rule_id
            """,
            (scan_id,),
        ).fetchall()
    ]
    return findings, inconclusive


def _summary(findings: list[dict[str, Any]], inconclusive: list[dict[str, Any]]) -> dict[str, Any]:
    """Build severity and WCAG-principle chart data."""
    severity = Counter(item.get("severity") or "UNSPECIFIED" for item in findings)
    principles = Counter(
        _PRINCIPLES.get(str(item.get("wcag_criterion", "")).split(".", 1)[0], "Other")
        for item in findings
    )
    return {
        "finding_count": len(findings),
        "inconclusive_count": len(inconclusive),
        "severity": sorted(severity.items()),
        "principles": sorted(principles.items()),
    }


def _report_context(
    conn: sqlite3.Connection,
    scan_id: int,
    findings: list[dict[str, Any]],
    inconclusive: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble the complete report context."""
    scan = conn.execute("SELECT * FROM scans WHERE id = ?", (scan_id,)).fetchone()
    if scan is None:
        raise ValueError(f"Scan {scan_id} was not found.")
    pages = [
        _row_dict(row)
        for row in conn.execute(
            "SELECT * FROM pages WHERE scan_id = ? ORDER BY id", (scan_id,)
        ).fetchall()
    ]
    metrics = DecisionEngine(conn).metrics(scan_id)
    matrix = build_matrix(conn, scan_id)
    checklist = build_checklist(matrix, pages)
    return {
        "scan": _row_dict(scan),
        "pages": pages,
        "findings": findings,
        "inconclusive": inconclusive,
        "summary": _summary(findings, inconclusive),
        "metrics": metrics,
        "coverage_matrix": matrix,
        "coverage_counts": matrix_counts(matrix),
        "manual_checklist": checklist,
        "generated_by": "a11y-audit automated pre-audit findings",
    }


def render_report_html(conn: sqlite3.Connection, scan_id: int) -> str:
    """Render a complete report as accessible HTML without writing files."""
    findings, inconclusive = _finding_data(conn, scan_id)
    template = _template_environment().get_template("report.html")
    rendered = template.render(**_report_context(conn, scan_id, findings, inconclusive))
    if _BANNED_WORDS.search(re.sub(r"<[^>]+>", " ", html.unescape(rendered))):
        raise ValueError("Report contains prohibited compliance wording.")
    return rendered


def export_pdf(html_content: str, output_path: str | Path) -> Path:
    """Export report HTML to a PDF using the installed Playwright Chromium."""
    from playwright.sync_api import sync_playwright

    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        page.set_content(html_content, wait_until="networkidle")
        page.pdf(
            path=str(path),
            format="A4",
            print_background=True,
            margin={"top": "16mm", "right": "14mm", "bottom": "16mm", "left": "14mm"},
        )
        browser.close()
    return path


def export_docx(html_content: str, output_path: str | Path) -> Path:
    """Export a simple DOCX version when python-docx is installed."""
    try:
        from docx import Document
    except ImportError as exc:
        raise RuntimeError("DOCX export requires the optional python-docx package.") from exc
    document = Document()

    class _TextExtractor(HTMLParser):
        """Extract report prose without adding a DOCX parsing dependency."""

        def __init__(self) -> None:
            super().__init__()
            self.current: str | None = None
            self.parts: list[tuple[str, str]] = []

        def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
            if tag in {"h1", "h2", "h3", "p", "li"}:
                self.current = tag

        def handle_data(self, data: str) -> None:
            if self.current:
                if self.parts and self.parts[-1][0] == self.current:
                    self.parts[-1] = (self.current, f"{self.parts[-1][1]}{data}")
                else:
                    self.parts.append((self.current, data))

        def handle_endtag(self, tag: str) -> None:
            if tag == self.current:
                self.current = None

    extractor = _TextExtractor()
    extractor.feed(html_content)
    for tag, text in extractor.parts:
        text = " ".join(text.split())
        if tag in {"h1", "h2", "h3"}:
            document.add_heading(text, level=int(tag[1]))
        elif text:
            document.add_paragraph(text)
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    document.save(path)
    return path


def build_report(
    conn: sqlite3.Connection,
    scan_id: int,
    output_pdf: str | Path,
    *,
    output_docx: str | Path | None = None,
) -> str:
    """Render and export a report; return the rendered HTML."""
    rendered = render_report_html(conn, scan_id)
    export_pdf(rendered, output_pdf)
    if output_docx is not None:
        export_docx(rendered, output_docx)
    return rendered
