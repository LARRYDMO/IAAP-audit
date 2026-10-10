"""Resumable end-to-end scan orchestration."""

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .ai.analyzers import AIAnalyzers, AnalysisStats
from .ai.ollama_client import OllamaClient
from .config import AppConfig
from .crawler.browser import chromium_context, load_page
from .crawler.discovery import discover
from .db import repo
from .db.models import init_db
from .decision.engine import DecisionEngine, DecisionInput
from .evidence.capture import capture_page
from .remediation.framework_detect import detect_framework
from .remediation.suggest import SuggestionClient, suggest_finding
from .report.builder import build_report

Progress = Callable[[str], None]


@dataclass
class ScanResult:
    """Result of one scan, including AI telemetry for evaluation callers."""

    scan_id: int
    report_path: Path | None
    ai_stats: Any = None

    def __iter__(self):
        """Preserve compatibility with callers unpacking ``(scan_id, report)``."""
        yield self.scan_id
        yield self.report_path


class _NoAIClient:
    """Client double used to force safe recommendation fallbacks."""

    def suggest(self, system_prompt: str, user_prompt: str) -> None:
        """Disable model remediation without changing recommendation output."""
        return None


def _emit(progress: Progress | None, message: str) -> None:
    """Send one user-visible progress message."""
    if progress:
        progress(message)


def _page_candidates(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
) -> dict[str, list[dict[str, Any]]]:
    """Build compact contextual candidates linked to stored page evidence."""
    refs = tuple(
        f"evidence:{row['id']}"
        for row in conn.execute(
            "SELECT id FROM evidence WHERE page_id = ? ORDER BY id", (page_id,)
        ).fetchall()
    )
    if not refs:
        return {
            "alt": [],
            "links": [],
            "errors": [],
            "images_text": [],
            "headings": [],
            "labels": [],
            "language": [],
            "color": [],
        }
    return page.evaluate(
        """(refs) => {
          const compact = (element) => ({
            tag: element.tagName.toLowerCase(),
            selector: element.id ? `#${CSS.escape(element.id)}` : element.tagName.toLowerCase(),
            element_html: element.outerHTML.slice(0, 1000),
            parent_context: element.parentElement
              ? element.parentElement.outerHTML.slice(0, 1600) : "",
            a11y_tree_entry: JSON.stringify({
              role: element.getAttribute("role") || element.tagName.toLowerCase(),
              name: element.getAttribute("aria-label") || element.innerText || element.alt || ""
            }),
            deterministic_results: "Deterministic checks did not decide semantic quality.",
            evidence_refs: refs
          });
          return {
            alt: [...document.querySelectorAll("img")].map((element) => ({
              ...compact(element), alt: element.getAttribute("alt") || ""
            })),
            images_text: [...document.querySelectorAll("img")].filter((element) =>
              element.alt || element.getAttribute("aria-label")).map((element) => ({
                ...compact(element), alt: element.getAttribute("alt") || "", vision: true
            })),
            headings: [...document.querySelectorAll("h1,h2,h3,h4,h5,h6")].map((element) => ({
              ...compact(element), text: (element.innerText || "").trim()
            })),
            labels: [...document.querySelectorAll("label")].map((element) => ({
              ...compact(element), text: (element.innerText || "").trim()
            })),
            language: [{
              ...compact(document.documentElement),
              lang: document.documentElement.getAttribute("lang") || ""
            }],
            color: [...document.querySelectorAll("body *")].filter((element) =>
              getComputedStyle(element).color !==
              getComputedStyle(element.parentElement || element).color
            ).slice(0, 30).map((element) => ({
              ...compact(element), text: (element.innerText || "").trim()
            })),
            links: [...document.querySelectorAll("a[href],button")].map((element) => ({
              ...compact(element),
              text: (element.innerText || element.getAttribute("aria-label") || "").trim()
            })),
            errors: [...document.querySelectorAll(
              "[aria-invalid='true'], [role='alert']"
            )].map((element) => ({
              ...compact(element), is_error_message: true
            }))
          };
        }""",
        list(refs),
    )


def _run_deterministic(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    output_dir: str,
    scan_id: int,
    mode: str,
) -> dict[str, list[dict[str, Any]]]:
    """Capture evidence and run all deterministic page checks."""
    from .checks.axe_runner import run_axe
    from .checks.behavioral import check_presentation
    from .checks.contrast import check_contextual_contrast
    from .checks.keyboard import check_keyboard
    from .checks.target_size import check_target_size

    capture_page(page, output_dir, scan_id, page_id, conn)
    flagged = run_axe(page, conn, page_id)
    if mode == "axe-only":
        capture_page(page, output_dir, scan_id, page_id, conn, flagged, False)
        return _page_candidates(page, conn, page_id)
    check_target_size(page, conn, page_id)
    check_keyboard(page, conn, page_id)
    check_contextual_contrast(page, conn, page_id)
    check_presentation(page, conn, page_id)
    capture_page(page, output_dir, scan_id, page_id, conn, flagged, False)
    return _page_candidates(page, conn, page_id)


def _recommend(
    conn: sqlite3.Connection,
    scan_id: int,
    client: SuggestionClient,
    progress: Progress | None,
    stats: AnalysisStats | None = None,
) -> None:
    """Generate and persist one recommendation for every failed finding."""
    calls_before = int(getattr(client, "suggestion_calls", 0))
    rows = conn.execute(
        """
        SELECT f.*, cr.result, cr.detail, p.url, p.id AS page_id
        FROM findings f
        JOIN check_results cr ON cr.id = f.check_result_id
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.result = 'FAIL'
        """,
        (scan_id,),
    ).fetchall()
    for index, row in enumerate(rows, 1):
        markup = ""
        evidence = conn.execute(
            "SELECT file_path FROM evidence WHERE page_id = ? AND evidence_type = 'rendered_html' "
            "ORDER BY id LIMIT 1",
            (row["page_id"],),
        ).fetchone()
        if evidence and evidence["file_path"] and Path(evidence["file_path"]).exists():
            markup = Path(evidence["file_path"]).read_text(encoding="utf-8")
        recommendation = suggest_finding(dict(row), detect_framework(markup), client)
        if stats is not None and hasattr(client, "suggestion_calls"):
            page_id = row["page_id"]
            stats.calls_per_page[page_id] = stats.calls_per_page.get(page_id, 0) + 1
        conn.execute(
            "UPDATE findings SET description = COALESCE(description, ?), recommendation = ? "
            "WHERE id = ?",
            (
                recommendation.recommendation.root_cause,
                recommendation.recommendation.recommended_change,
                row["id"],
            ),
        )
        conn.commit()
        _emit(progress, f"recommend {index}/{len(rows)}: {row['public_id'] or row['id']}")
    if stats is not None:
        stats.llm_calls += int(getattr(client, "suggestion_calls", 0)) - calls_before


def run_scan(
    urls: list[str],
    config: AppConfig,
    *,
    authorized: set[str],
    output_dir: str | Path,
    report_path: str | Path | None = None,
    no_ai: bool = False,
    progress: Progress | None = None,
    mode: str | None = None,
) -> ScanResult:
    """Run crawl, deterministic checks, AI, decisions, recommendations, and report."""
    output = Path(output_dir)
    selected_mode = mode or ("deterministic" if no_ai else "full")
    if selected_mode not in {"axe-only", "deterministic", "full"}:
        raise ValueError(f"Unknown scan mode: {selected_mode}")
    output.mkdir(parents=True, exist_ok=True)
    conn = init_db(config.database_path)
    requested_urls = json.dumps(urls)
    previous = conn.execute("SELECT id, urls FROM scans ORDER BY id DESC LIMIT 20").fetchall()
    scan_id = next(
        (row["id"] for row in previous if row["urls"] == requested_urls),
        None,
    )
    if scan_id is None:
        scan_id = repo.create_scan(conn, urls, config.model_dump(), str(output))
    try:
        _emit(progress, "crawl: discovering authorized same-domain pages")
        page_urls = discover(urls, config, authorized)
        _emit(progress, f"crawl: discovered {len(page_urls)} page(s)")
        existing = {
            row["url"]: row
            for row in conn.execute("SELECT * FROM pages WHERE scan_id = ?", (scan_id,)).fetchall()
        }
        candidates: dict[int, dict[str, list[dict[str, Any]]]] = {}
        page_shapes: list[dict[str, Any]] = []
        with chromium_context(config) as context:
            for index, url in enumerate(page_urls, 1):
                row = existing.get(url)
                if row and row["status"] == "completed":
                    _emit(progress, f"page {index}/{len(page_urls)}: skipped completed {url}")
                    continue
                page_id = row["id"] if row else repo.create_page(conn, scan_id, url)
                _emit(progress, f"page {index}/{len(page_urls)}: evidence and checks")
                page = load_page(context, url, config, authorized)
                try:
                    body_shape = page.evaluate(
                        "() => document.body ? document.body.innerText"
                        ".replace(/\\s+/g, ' ').slice(0, 2000) : ''"
                    )
                    template_id = hashlib.sha256(str(body_shape).encode()).hexdigest()[:16]
                    candidates[page_id] = _run_deterministic(
                        page, conn, page_id, str(output), scan_id, selected_mode
                    )
                    conn.execute(
                        "UPDATE pages SET status = 'completed', crawled_at = datetime('now'), "
                        "title = ?, template_id = ? WHERE id = ?",
                        (page.title(), template_id, page_id),
                    )
                    conn.commit()
                    page_shapes.append(
                        {
                            "url": page.url,
                            "title": page.title(),
                            "nav": page.evaluate(
                                "() => [...document.querySelectorAll('nav a, header a')]"
                                ".map(a => a.innerText.trim())"
                            ),
                            "help": page.evaluate(
                                "() => [...document.querySelectorAll('a,button')]"
                                ".filter(e => /help|contact|support/i.test(e.innerText || ''))"
                                ".map(e => e.innerText.trim())"
                            ),
                            "skip_link": page.evaluate(
                                "() => Boolean(document.querySelector('a[href^=\"#\"]'))"
                            ),
                        }
                    )
                finally:
                    page.close()
        if page_shapes:
            from .checks._common import persist_result
            from .checks.cross_page import check_cross_page

            cross_page_results = check_cross_page(page_shapes)
            first_page_id = next(iter(candidates), None)
            for result in cross_page_results:
                persist_result(
                    conn,
                    first_page_id,
                    rule_id=result["rule_id"],
                    result=result["result"],
                    criterion=result["criterion"],
                    detail=result["detail"],
                )
        _emit(progress, "browser: released before AI pass")
        ai_stats = None
        client: SuggestionClient = _NoAIClient()
        if selected_mode == "full" and candidates:
            _emit(progress, "ai: contextual analysis")
            client = OllamaClient(config)
            analyzer = AIAnalyzers(
                client,
                conn,
                evaluation_mode=config.evaluation_mode,
                confidence_threshold=config.confidence_threshold,
            )
            engine = DecisionEngine(conn, confidence_threshold=config.confidence_threshold)
            for page_id, groups in candidates.items():
                decisions = analyzer.analyze_page(
                    page_id,
                    alt_elements=groups["alt"],
                    link_button_elements=groups["links"],
                    form_error_elements=groups["errors"],
                    image_text_elements=groups["images_text"],
                    heading_elements=groups["headings"],
                    label_elements=groups["labels"],
                    language_elements=groups["language"],
                    color_elements=groups["color"],
                )
                for decisions_for_rule in decisions.values():
                    for decision in decisions_for_rule:
                        engine.evaluate(
                            page_id,
                            DecisionInput(
                                rule_id=f"ai-{decision.criterion}",
                                criterion=decision.criterion,
                                applicable=True,
                                ai_decision=decision,
                                title="Contextual accessibility review",
                                description=decision.reason,
                                recommendation=decision.remediation.description,
                            ),
                        )
            _emit(progress, f"ai: {analyzer.stats.llm_calls} model call(s)")
            ai_stats = analyzer.stats
        else:
            _emit(progress, "ai: skipped")
        from .coverage.checklist import build_checklist, export_checklist_csv
        from .coverage.matrix import build_matrix, export_matrix_csv

        matrix = build_matrix(conn, scan_id)
        checklist = build_checklist(
            matrix,
            [
                dict(row)
                for row in conn.execute(
                    "SELECT url FROM pages WHERE scan_id = ?", (scan_id,)
                ).fetchall()
            ],
        )
        scan_output = output / str(scan_id)
        scan_output.mkdir(parents=True, exist_ok=True)
        export_matrix_csv(matrix, scan_output / "coverage_matrix.csv")
        export_checklist_csv(checklist, scan_output / "manual_review_checklist.csv")
        if selected_mode != "axe-only":
            _emit(progress, "recommend: generating finding recommendations")
            _recommend(conn, scan_id, client, progress, ai_stats)
            if ai_stats is not None:
                ai_stats.recommendation_elapsed_seconds = getattr(
                    client, "suggestion_elapsed_seconds", 0.0
                )
        report_file = Path(report_path) if report_path else None
        if report_file:
            _emit(progress, "report: rendering PDF")
            build_report(conn, scan_id, report_file)
            _emit(progress, f"report: written {report_file}")
        conn.execute("UPDATE scans SET status = 'completed' WHERE id = ?", (scan_id,))
        conn.commit()
        return ScanResult(scan_id, report_file, ai_stats)
    finally:
        conn.close()
