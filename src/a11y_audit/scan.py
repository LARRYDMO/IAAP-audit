"""Resumable end-to-end scan orchestration."""

import contextlib
import hashlib
import json
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any

from .config import AppConfig
from .crawler.browser import chromium_context, load_page
from .crawler.discovery import discover
from .crawler.execution import (
    begin_page_execution,
    mark_execution_stage,
    record_page_execution,
    url_identity,
)
from .crawler.page_state import classify_page_state
from .crawler.worker_pool import BrowserWorkerPool, PageLoadGate, dashboard_workers
from .db import repo
from .db.models import init_db
from .evidence.capture import capture_page
from .remediation.framework_detect import FrameworkDetection, detect_framework
from .remediation.suggest import SuggestionClient, suggest_finding
from .report.builder import build_report

Progress = Callable[[str], None]
LOGGER = logging.getLogger(__name__)


@dataclass
class ScanTimings:
    """Detailed pipeline execution timings in seconds."""

    crawl_seconds: float = 0.0
    browser_init_seconds: float = 0.0
    axe_core_seconds: float = 0.0
    custom_heuristics_seconds: float = 0.0
    evidence_capture_seconds: float = 0.0
    ai_init_seconds: float = 0.0
    ai_inference_seconds: float = 0.0
    aggregation_dedup_seconds: float = 0.0
    recommendation_seconds: float = 0.0
    report_generation_seconds: float = 0.0
    report_html_seconds: float = 0.0
    report_pdf_seconds: float = 0.0
    report_json_seconds: float = 0.0
    database_commit_seconds: float = 0.0
    total_seconds: float = 0.0
    page_navigation_seconds: float = 0.0
    page_audit_wall_seconds: float = 0.0
    page_workers: int = 0
    screenshot_seconds: float = 0.0
    page_durations: list[dict[str, Any]] = field(default_factory=list)
    operation_durations: list[dict[str, Any]] = field(default_factory=list)
    ai_request_telemetry: list[dict[str, Any]] = field(default_factory=list)
    ai_call_count: int = 0
    ai_cache_lookups: int = 0
    ai_cache_hits: int = 0
    ai_cache_misses: int = 0
    ai_requests_sent: int = 0
    ai_successful_responses: int = 0
    ai_total_prompts: int = 0
    ai_timeouts: int = 0
    ai_retries: int = 0
    ai_failures: int = 0
    ai_model_latency_seconds: float = 0.0
    ai_suggestions_generated: int = 0
    ai_suggestions_displayed: int = 0
    ai_block_reasons: dict[str, int] = field(default_factory=dict)
    ai_wall_budget_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Convert timings to rounded dictionary for serialization."""
        return {
            "crawl_seconds": round(self.crawl_seconds, 2),
            "browser_init_seconds": round(self.browser_init_seconds, 2),
            "axe_core_seconds": round(self.axe_core_seconds, 2),
            "custom_heuristics_seconds": round(self.custom_heuristics_seconds, 2),
            "evidence_capture_seconds": round(self.evidence_capture_seconds, 2),
            "ai_init_seconds": round(self.ai_init_seconds, 2),
            "ai_inference_seconds": round(self.ai_inference_seconds, 2),
            "aggregation_dedup_seconds": round(self.aggregation_dedup_seconds, 2),
            "recommendation_seconds": round(self.recommendation_seconds, 2),
            "report_generation_seconds": round(self.report_generation_seconds, 2),
            "report_html_seconds": round(self.report_html_seconds, 2),
            "report_pdf_seconds": round(self.report_pdf_seconds, 2),
            "report_json_seconds": round(self.report_json_seconds, 2),
            "database_commit_seconds": round(self.database_commit_seconds, 2),
            "page_navigation_seconds": round(self.page_navigation_seconds, 2),
            "page_audit_wall_seconds": round(self.page_audit_wall_seconds, 2),
            "page_workers": self.page_workers,
            "screenshot_seconds": round(self.screenshot_seconds, 2),
            "total_seconds": round(self.total_seconds, 2),
            "ai_call_count": self.ai_call_count,
            "ai_cache_lookups": self.ai_cache_lookups,
            "ai_cache_hits": self.ai_cache_hits,
            "ai_cache_misses": self.ai_cache_misses,
            "ai_requests_sent": self.ai_requests_sent,
            "ai_successful_responses": self.ai_successful_responses,
            "ai_total_prompts": self.ai_total_prompts,
            "ai_timeouts": self.ai_timeouts,
            "ai_retries": self.ai_retries,
            "ai_failures": self.ai_failures,
            "ai_model_latency_seconds": round(self.ai_model_latency_seconds, 2),
            "ai_suggestions_generated": self.ai_suggestions_generated,
            "ai_suggestions_displayed": self.ai_suggestions_displayed,
            "ai_block_reasons": self.ai_block_reasons,
            "ai_wall_budget_seconds": self.ai_wall_budget_seconds,
            "page_durations": self.page_durations,
            "operation_durations": self.operation_durations,
            "ai_request_telemetry": self.ai_request_telemetry,
        }


@dataclass
class ScanResult:
    """Result of one scan, including AI telemetry for evaluation callers."""

    scan_id: int
    report_path: Path | None
    ai_stats: Any = None
    timings: dict[str, float] = field(default_factory=dict)
    issue_log_paths: tuple[Path, ...] = ()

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


def _timed_operation(
    operation_timings: ScanTimings | None,
    stage: str,
    name: str,
    operation: Callable[..., Any],
    *args: Any,
    page_url: str = "",
    **kwargs: Any,
) -> Any:
    """Run one stage operation and record its wall duration when profiling is enabled."""
    started = perf_counter()
    try:
        return operation(*args, **kwargs)
    finally:
        if operation_timings is not None:
            operation_timings.operation_durations.append(
                {
                    "stage": stage,
                    "operation": name,
                    "page_url": page_url,
                    "seconds": round(perf_counter() - started, 4),
                }
            )


def _page_requires_page_artifacts(conn: sqlite3.Connection, page_id: int) -> bool:
    """Capture full page artifacts only when an outcome requires follow-up evidence."""
    return (
        conn.execute(
            """
        SELECT 1 FROM check_results
        WHERE page_id = ? AND result IN (
            'FAIL', 'NEEDS_REVIEW', 'INCONCLUSIVE', 'ERROR', 'AI_ERROR'
        )
        LIMIT 1
        """,
            (page_id,),
        ).fetchone()
        is not None
    )


def _extract_page_shape(page: Any, render_quality: str | None = None) -> dict[str, Any]:
    """Collect the small comparison record required by scan-level checks."""
    shape = page.evaluate(
        r"""() => {
          const h1 = document.querySelector('h1');
          const helpRegex = /(contact(\s+for\s+investors)?|help|support|grievance|faq)/i;
          const help = [];
          for (const el of document.querySelectorAll(
            "a[href], button, [role='button'], [role='link']"
          )) {
            const text = (el.innerText || el.getAttribute('aria-label') ||
              el.getAttribute('title') || '').trim();
            const href = (el.getAttribute('href') || '').trim();
            if (!helpRegex.test(text) && !helpRegex.test(href) &&
              !href.startsWith('tel:') && !href.startsWith('mailto:')) continue;
            let section = 'main';
            if (el.closest("header, [role='banner'], nav, [role='navigation']")) {
              section = 'header';
            } else if (el.closest("footer, [role='contentinfo']")) {
              section = 'footer';
            }
            const component = el.closest('header,footer,nav,[role=banner],[role=contentinfo]') ||
              el.parentElement;
            help.push({text: text.slice(0, 100), href, section,
              component_html:(component?.outerHTML || '').replace(
                /\sdata-a11y-[\w-]+=("[^"]*"|'[^']*')/g, '')});
          }
          const content = document.querySelector('main,[role=main]') || document.body;
          const content_signals = [...(content?.querySelectorAll('h1,h2,h3,h4,a[href]') || [])]
            .filter(el => !el.closest('header,footer,nav'))
            .flatMap(el => [{kind:'content_text',value:(el.innerText || '').trim().slice(0,500)},
              {kind:'link_destination',value:el.getAttribute('href') || ''}])
            .filter(signal => signal.value);
          return {
            h1: h1 ? h1.innerText.trim() : '',
            nav: [...document.querySelectorAll('nav a, header a')]
              .map(a => a.innerText.trim()),
            help,
            content_signals,
            header_links:[...document.querySelectorAll('header a[href],nav a[href]')]
              .map(a => a.href),
          };
        }"""
    )
    if (
        not isinstance(shape, dict)
        or not isinstance(shape.get("h1"), str)
        or not isinstance(shape.get("nav"), list)
        or not all(isinstance(item, str) for item in shape["nav"])
        or not isinstance(shape.get("help"), list)
        or not all(isinstance(item, dict) for item in shape["help"])
    ):
        raise ValueError("Page comparison inputs are unavailable or malformed")
    for item in shape['help']:
        component = item.pop('component_html', '')
        if component:
            item['component_hash'] = hashlib.sha256(component.encode()).hexdigest()
    return {
        "url": page.url,
        "title": page.title(),
        "h1": shape["h1"],
        "nav": shape["nav"],
        "help": shape["help"],
        "content_signals": shape.get("content_signals", []),
        "header_links": shape.get("header_links", []),
        "render_quality": render_quality or "OK",
    }


def _store_page_shape(conn: sqlite3.Connection, page_id: int, shape: dict[str, Any]) -> None:
    """Preserve a completed page's comparison inputs for a later resumed scan."""
    repo.add_evidence(
        conn,
        page_id=page_id,
        evidence_type="page_shape",
        content=json.dumps(shape, sort_keys=True),
    )


def _stored_page_shape(conn: sqlite3.Connection, page_id: int) -> dict[str, Any] | None:
    """Return a usable saved shape, or request safe reconstruction for older scans."""
    row = conn.execute(
        "SELECT content FROM evidence WHERE page_id = ? AND evidence_type = 'page_shape' "
        "ORDER BY id DESC LIMIT 1",
        (page_id,),
    ).fetchone()
    if row is None:
        return None
    try:
        shape = json.loads(row["content"])
    except (TypeError, ValueError):
        return None
    if not isinstance(shape, dict):
        return None
    if not isinstance(shape.get("url"), str) or not isinstance(shape.get("title"), str):
        return None
    if not isinstance(shape.get("nav"), list) or not isinstance(shape.get("help"), list):
        return None
    return shape


def _run_deterministic(
    page: Any,
    conn: sqlite3.Connection,
    page_id: int,
    output_dir: str,
    scan_id: int,
    mode: str,
    skip_link_max_focusables: int = 5,
    axe_incomplete_cap: int = 20,
    timings: ScanTimings | None = None,
    redact_evidence: bool = True,
    authorized: set[str] | None = None,
    execution: dict[str, Any] | None = None,
    allowed_document_hosts: list[str] | None = None,
    wcag_level: str = "AA",
    progress: Progress | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Capture evidence and run all deterministic page checks."""
    from .checks.axe_runner import run_axe
    from .checks.behavioral import check_presentation
    from .checks.contrast import check_contextual_contrast
    from .checks.cross_page import check_page_metadata
    from .checks.extended import (
        check_bypass_blocks,
        check_forms_and_input_assistance,
        check_input_and_context,
        check_meaningful_sequence,
        check_media_and_timing,
        check_orientation,
        check_sensory_characteristics,
    )
    from .checks.keyboard import check_keyboard
    from .checks.semantic import (
        check_alt_text_quality,
        check_color_alone,
        check_form_error_helpfulness,
        check_heading_label_quality,
        check_images_of_text,
        check_label_in_name,
        check_line_height,
        check_link_button_clarity,
        check_page_language,
        check_pseudo_headings,
        check_pseudo_lists,
    )
    from .checks.structure import check_document_structure
    from .checks.target_size import check_target_size
    from .checks.wcag22 import (
        check_accessible_authentication,
        check_dragging_movements,
        check_redundant_entry,
    )
    from .crawler.render_quality import (
        apply_render_quality_policy,
        assess_render_quality,
        try_fetch_pdf_bytes,
    )

    def inspected_operation(
        timer: Any, stage: str, name: str, operation: Callable[..., Any],
        *args: Any, **kwargs: Any,
    ) -> Any:
        try:
            value = _timed_operation(timer, stage, name, operation, *args, **kwargs)
        except Exception as exc:
            reason = f'{name} inspection failed: {type(exc).__name__}'
            if execution is not None:
                mark_execution_stage(execution, name, error=reason)
            repo.add_check_result(conn, page_id, f'audit-stage:{name}', 'NOT_TESTED',
                                  detail=json.dumps({'title': reason, 'inspection_error': reason}))
            LOGGER.warning('%s', reason)
            return []
        if execution is not None:
            mark_execution_stage(execution, name)
            for item in value if isinstance(value, list) else []:
                detail = item.get('detail', {}) if isinstance(item, dict) else {}
                if isinstance(detail, dict) and (
                    detail.get('inspection_error') or detail.get('inspection_errors')
                ):
                    mark_execution_stage(execution, name, error='Inspection evidence incomplete')
        return value

    assessment = assess_render_quality(page, timings=timings)
    if execution is not None:
        execution['render_quality'] = assessment.state.value
        mark_execution_stage(execution, 'render_quality')
    repo.update_page_render_quality(
        conn, page_id, assessment.state.value, json.dumps(assessment.reasons)
    )
    inspected_operation(timings, 'custom_heuristic', 'check_document_structure',
                        check_document_structure, page, conn, page_id)

    if assessment.has_embedded_pdf and assessment.embedded_pdf_url:
        try_fetch_pdf_bytes(
            page, assessment.embedded_pdf_url, output_dir, page_id=page_id, authorized=authorized,
        )

    _emit(progress, "axe: checking the rendered page")
    t_axe = perf_counter()
    flagged = inspected_operation(
        timings,
        "axe_core",
        "run_axe",
        run_axe,
        page,
        conn,
        page_id,
        incomplete_cap=axe_incomplete_cap,
        **({"wcag_level": wcag_level} if wcag_level == "AAA" else {}),
        page_url=str(getattr(page, "url", "")),
    )
    if timings is not None:
        timings.axe_core_seconds += perf_counter() - t_axe

    t_h = perf_counter()
    page_url = str(getattr(page, "url", ""))
    inspected_operation(
        timings,
        "custom_heuristic",
        "check_page_metadata",
        check_page_metadata,
        page,
        conn,
        page_id,
        skip_link_max_focusables,
        page_url=page_url,
    )
    if mode == "axe-only":
        capture_page_artifacts = _page_requires_page_artifacts(conn, page_id)
        inspected_operation(
            timings,
            "evidence_capture",
            "conditional_page_and_element_evidence",
            capture_page,
            page,
            output_dir,
            scan_id,
            page_id,
            conn,
            flagged,
            capture_page_artifacts,
            timings,
            redact_evidence,
            page_url=page_url,
        )
        return {}
    if wcag_level == "AAA":
        from .checks.aaa import check_aaa

        inspected_operation(
            timings, "custom_heuristic", "check_aaa", check_aaa,
            page, conn, page_id, page_url=page_url,
        )
    custom_checks = (
        ("check_target_size", check_target_size),
        ("check_keyboard", check_keyboard),
        ("check_contextual_contrast", check_contextual_contrast),
        ("check_presentation", check_presentation),
        ("check_accessible_authentication", check_accessible_authentication),
        ("check_dragging_movements", check_dragging_movements),
        ("check_redundant_entry", check_redundant_entry),
        ("check_media_and_timing", check_media_and_timing),
        ("check_input_and_context", check_input_and_context),
        ("check_orientation", check_orientation),
        ("check_meaningful_sequence", check_meaningful_sequence),
        ("check_sensory_characteristics", check_sensory_characteristics),
        ("check_forms_and_input_assistance", check_forms_and_input_assistance),
        ("check_bypass_blocks", check_bypass_blocks),
    )
    _emit(progress, "checks: testing keyboard interaction, layout and contrast")
    for check_name, check_fn in custom_checks:
        check_options = (
            {"max_focusables": skip_link_max_focusables}
            if check_name == "check_bypass_blocks"
            else {}
        )
        inspected_operation(
            timings,
            "custom_heuristic",
            check_name,
            check_fn,
            page,
            conn,
            page_id,
            page_url=page_url,
            **check_options,
        )

    # Deterministic semantic checks replacing unnecessary AI dependencies
    semantic_checks = (
        ("check_alt_text_quality", check_alt_text_quality),
        ("check_link_button_clarity", check_link_button_clarity),
        ("check_form_error_helpfulness", check_form_error_helpfulness),
        ("check_images_of_text", check_images_of_text),
        ("check_heading_label_quality", check_heading_label_quality),
        ("check_label_in_name", check_label_in_name),
        ("check_page_language", check_page_language),
        ("check_color_alone", check_color_alone),
        ("check_line_height", check_line_height),
        ("check_pseudo_lists", check_pseudo_lists),
        ("check_pseudo_headings", check_pseudo_headings),
    )
    _emit(progress, "checks: evaluating images, labels and page structure")
    for check_name, check_fn in semantic_checks:
        inspected_operation(
            timings,
            "custom_heuristic",
            check_name,
            check_fn,
            page,
            conn,
            page_id,
            page_url=page_url,
        )

    if timings is not None:
        timings.custom_heuristics_seconds += perf_counter() - t_h

    # Enforce render dependency policy so unrendered embedded PDFs never yield false PASS
    apply_render_quality_policy(conn, page_id, assessment)

    # Audit linked and embedded PDF documents
    from .checks.pdf_checker import audit_page_pdf_documents

    # The PDF index is scan-wide. Protect deduplication and host references together.
    _emit(progress, "checks: inspecting linked and embedded documents")
    with getattr(conn, "document_lock", contextlib.nullcontext()):
        inspected_operation(
            timings, 'document_checks', 'audit_page_pdf_documents', audit_page_pdf_documents,
            page,
            conn,
            page_id,
            scan_id,
            output_dir,
            authorized or set(),
            assessment=assessment,
            timings=timings,
            allowed_document_hosts=allowed_document_hosts,
        )

    _emit(progress, "evidence: capturing the page and flagged elements")
    t_ev1 = perf_counter()
    capture_page_artifacts = _page_requires_page_artifacts(conn, page_id)
    inspected_operation(
        timings,
        "evidence_capture",
        "conditional_page_and_element_evidence",
        capture_page,
        page,
        output_dir,
        scan_id,
        page_id,
        conn,
        flagged,
        capture_page_artifacts,
        timings,
        redact_evidence,
        page_url=page_url,
    )
    if timings is not None:
        timings.evidence_capture_seconds += perf_counter() - t_ev1
    if execution is not None:
        mark_execution_stage(execution, 'deterministic_pipeline')

    return {}


def _recommend(
    conn: sqlite3.Connection,
    scan_id: int,
    client: SuggestionClient,
    progress: Progress | None,
    stats: Any = None,
) -> None:
    """Generate deterministic advice, with gated optional model suggestions."""
    calls_before = int(getattr(client, "suggestion_calls", 0))
    rows = conn.execute(
        """
        SELECT f.*, cr.result, cr.detail, p.url, p.id AS page_id
        FROM findings f
        JOIN check_results cr ON cr.id = f.check_result_id
        JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.result = 'FAIL'
        UNION ALL
        SELECT f.*, scr.result, scr.detail, 'Cross-page' AS url, NULL AS page_id
        FROM findings f
        JOIN scan_check_results scr ON scr.id = f.scan_check_result_id
        WHERE scr.scan_id = ? AND scr.result = 'FAIL'
        """,
        (scan_id, scan_id),
    ).fetchall()
    frameworks: dict[int | None, FrameworkDetection] = {}
    for index, row in enumerate(rows, 1):
        source_page = row["page_id"]
        if source_page not in frameworks:
            markup = ""
            if source_page is not None:
                evidence = conn.execute(
                    "SELECT file_path FROM evidence WHERE page_id = ? "
                    "AND evidence_type = 'rendered_html' ORDER BY id LIMIT 1",
                    (source_page,),
                ).fetchone()
                if evidence and evidence["file_path"] and Path(evidence["file_path"]).is_file():
                    markup = Path(evidence["file_path"]).read_text(encoding="utf-8")
            frameworks[source_page] = detect_framework(markup)
        supplied_evidence = [r[0] for r in conn.execute(
            "SELECT id FROM evidence WHERE finding_id=? AND evidence_type NOT IN "
            "('ai_advisory','ai_advisory_review') ORDER BY id", (row['id'],))]
        advice_calls_before = int(getattr(client, 'suggestion_calls', 0))
        effective_client = client
        if hasattr(client, 'rule_enabled') and not client.rule_enabled(row['rule_id']):
            effective_client = _NoAIClient()
        recommendation = suggest_finding({**dict(row), 'evidence_ids': supplied_evidence},
                                         frameworks[source_page], effective_client)
        if recommendation.model_generated:
            from .ai.advisories import record_advisory

            record_advisory(conn, row['id'], kind='remediation_suggestion',
                            suggestion=recommendation.recommendation.model_dump(),
                            evidence_ids=supplied_evidence, model=getattr(client, 'model', None))
        if stats is not None and hasattr(client, "suggestion_calls"):
            page_id = row["page_id"] or 0
            stats.calls_per_page[page_id] = stats.calls_per_page.get(page_id, 0) + (
                int(client.suggestion_calls) - advice_calls_before)

        scoped_sel = row['selector'] or ''
        from .decision.status import RemediationState, VerificationState
        from .remediation.templates import clean_fix_text

        clean_rec = clean_fix_text(recommendation.recommendation.recommended_change)
        clean_cause = clean_fix_text(recommendation.recommendation.root_cause)
        verif_data = {
            "remediation_status": (
                RemediationState.SUGGESTED.value if clean_rec else RemediationState.DETECTED.value
            ),
            "verification_status": VerificationState.UNVERIFIED.value,
            "rule_id": row["rule_id"],
            "selector": scoped_sel,
            "details": (
                "Remediation generated (Suggested). Fix not applied to target website; "
                "verification requires subsequent re-scan after application."
                if clean_rec
                else "Issue detected during scan. Remediation pending."
            ),
        }
        conn.execute(
            "UPDATE findings "
            "SET description = COALESCE(description, ?), recommendation = ?, "
            "remediation_verification = ? "
            "WHERE id = ?",
            (
                clean_cause,
                clean_rec,
                json.dumps(verif_data),
                row["id"],
            ),
        )
        from .decision.lifecycle import get_finding_lifecycle, transition_finding

        if clean_rec and get_finding_lifecycle(row)["remediation_status"] == "NOT_STARTED":
            transition_finding(
                conn,
                row["id"],
                remediation_status="SUGGESTED",
                actor="recommendation-engine",
                reason="Recommendation generated; source implementation has not been verified.",
                commit=False,
            )
        # Keep model calls outside long-running write transactions. Local-only
        # suggestions and their lifecycle observations can commit together.
        if not isinstance(client, _NoAIClient) or index % 50 == 0 or index == len(rows):
            conn.commit()
        _emit(progress, f"recommend {index}/{len(rows)}: {row['public_id'] or row['id']}")

    from .remediation.templates import regenerate_scan_remediations

    try:
        regenerate_scan_remediations(conn=conn, scan_id=scan_id, validate_with_playwright=True)
    except Exception as exc:
        LOGGER.warning("Remediation Playwright validation encountered: %s", exc)

    if stats is not None and not getattr(client, "counts_recommendation_attempts", False):
        stats.llm_calls += int(getattr(client, "suggestion_calls", 0)) - calls_before


@dataclass
class _PageTask:
    """Inputs and page-local outputs, kept in discovery order by the coordinator."""

    index: int
    page_id: int
    url: str
    template_id: str
    execution: dict[str, Any]
    timings: ScanTimings = field(default_factory=ScanTimings)
    shape: dict[str, Any] | None = None
    shape_complete: bool = True
    browser_fingerprint: str | None = None
    messages: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Audit:
    """Settings shared by browser workers within one scan."""

    config: AppConfig
    scan_id: int
    conn: sqlite3.Connection
    authorized: set[str]
    output: Path
    mode: str
    scope_profile: Any
    scope_only: bool
    page_count: int
    single_page_progress: Progress | None
    load_gate: PageLoadGate | None = None


def _inspect_page(context: Any, task: _PageTask, audit: _Audit) -> None:
    """Run all checks on the thread that owns this browser and its live DOM."""
    config, conn, scan_id = audit.config, audit.conn, audit.scan_id
    output, authorized, selected_mode = audit.output, audit.authorized, audit.mode
    scope_profile, is_scope_only = audit.scope_profile, audit.scope_only
    index, page_id, url = task.index, task.page_id, task.url
    template_id, timings, execution = task.template_id, task.timings, task.execution
    progress = task.messages.append
    try:
        with audit.load_gate.loading() if audit.load_gate else contextlib.nullcontext():
            page_started = nav_started = perf_counter()
            page = load_page(
                context, url, config, authorized, timings=timings,
                profile_stage="scan_navigation",
            )
    except Exception as exc:
        execution['status'] = 'error'
        mark_execution_stage(execution, 'navigation', error=type(exc).__name__)
        conn.execute("UPDATE pages SET status='error',render_quality='BLOCKED_ERROR' "
                     'WHERE id=?', (page_id,))
        record_page_execution(conn, scan_id, page_id, execution)
        _emit(progress, f'page {index}/{audit.page_count}: navigation failed '
                        f'({type(exc).__name__})')
        return
    observed_viewport = getattr(page, 'viewport_size', None)
    execution.update(
        loaded=True, final_url=str(page.url),
        accepted_final_url_hash=url_identity(str(page.url)),
        viewport=observed_viewport if isinstance(observed_viewport, dict) else None,
    )
    from .crawler.page_state import rendered_snapshot

    navigation = getattr(page, 'audit_navigation', None)
    if not isinstance(navigation, dict):
        navigation = rendered_snapshot(page)
        observed_status = getattr(page, 'last_response_status', None)
        navigation['http_status'] = (
            observed_status if type(observed_status) is int else None)
        navigation = classify_page_state(
            navigation, config.minimum_rendered_text_characters)
    execution.update(navigation)
    try:
        document_epoch = page.evaluate("() => performance.timeOrigin")
    except Exception as exc:
        document_epoch = None
        mark_execution_stage(execution, 'document_identity', error=type(exc).__name__)
    execution['accepted_document_epoch'] = (
        document_epoch if type(document_epoch) in {int, float} else None)
    browser_version = getattr(getattr(context, 'browser', None), 'version', None)
    if isinstance(browser_version, str):
        from .provenance import browser_provenance

        execution['browser_version'] = browser_version
        task.browser_fingerprint = browser_provenance(
            browser_version, execution['viewport'], config.user_agent)
    mark_execution_stage(execution, 'navigation')
    nav_elapsed = perf_counter() - nav_started
    timings.page_navigation_seconds += nav_elapsed
    resp_status = execution.get('http_status')
    if isinstance(resp_status, int) and resp_status >= 400:
        LOGGER.warning(
            "Page %s returned HTTP error %d, skipping audit", url, resp_status
        )
        conn.execute(
            "UPDATE pages SET status = 'error', render_quality = 'BLOCKED_ERROR' "
            "WHERE id = ?",
            (page_id,),
        )
        execution.update(status='error', render_quality='BLOCKED_ERROR')
        mark_execution_stage(execution, 'navigation', error=f'HTTP {resp_status}')
        record_page_execution(conn, scan_id, page_id, execution)
        page.close()
        return
    record_page_execution(conn, scan_id, page_id, execution)
    try:
        conn.execute(
            "UPDATE pages SET template_id = ? WHERE id = ?",
            (template_id, page_id),
        )

        page_mode = selected_mode
        preliminary_shape: dict[str, Any] = {}
        if is_scope_only:
            with contextlib.suppress(Exception):
                preliminary_shape = _extract_page_shape(page)
        if is_scope_only and not scope_profile.match_page_signals(
            url, page.title(), preliminary_shape.get('content_signals', [])
        ):
            page_mode = "axe-only"
            _emit(
                progress,
                f"page {index}/{audit.page_count}: out-of-scope; running axe-only",
            )
        execution['audit_mode'] = page_mode

        _run_deterministic(
            page,
            conn,
            page_id,
            str(output),
            scan_id,
            page_mode,
            config.skip_link_max_focusables,
            config.axe_incomplete_cap_per_rule,
            timings=timings,
            redact_evidence=getattr(config, "redact_evidence", True),
            authorized=authorized,
            execution=execution,
            allowed_document_hosts=config.allowed_document_hosts,
            wcag_level=config.wcag_level,
            progress=audit.single_page_progress,
        )
        from .evidence.capture import capture_missing_finding_targets

        _emit(audit.single_page_progress, "evidence: capturing additional finding locations")
        _timed_operation(
            timings, "evidence_capture", "missing_targets", capture_missing_finding_targets,
            page, output, scan_id, page_id, conn, stage_timings=timings, page_url=url,
            redact_evidence=getattr(config, "redact_evidence", True),
        )
        from .evidence.inventory import record_page_image_inventory

        _timed_operation(
            timings, "evidence_capture", "image_inventory", record_page_image_inventory,
            page, conn, page_id, scan_id, output, page_url=url,
        )
        mark_execution_stage(execution, 'image_inventory')
        from .evidence.packet import enrich_page_findings_evidence

        _emit(audit.single_page_progress, "evidence: matching screenshots to findings")
        _timed_operation(
            timings, "evidence_capture", "finding_enrichment", enrich_page_findings_evidence,
            page, conn, page_id, stage_timings=timings, page_url=url,
        )
        mark_execution_stage(execution, 'finding_enrichment')
        conn.execute(
            "UPDATE pages SET status = 'completed', crawled_at = datetime('now'), "
            "title = ?, template_id = ? WHERE id = ?",
            (page.title(), template_id, page_id),
        )
        execution['status'] = 'completed'
        record_page_execution(conn, scan_id, page_id, execution)
        try:
            quality_row = conn.execute(
                "SELECT render_quality FROM pages WHERE id = ?", (page_id,)
            ).fetchone()
            shape = _extract_page_shape(page, quality_row["render_quality"])
            _store_page_shape(conn, page_id, shape)
            task.shape = shape
        except Exception as exc:
            task.shape_complete = False
            LOGGER.warning(
                "Comparison inputs unavailable for page %s: %s",
                page_id,
                type(exc).__name__,
            )
            _emit(
                progress,
                f"cross-page: comparison inputs unavailable for page {page_id} "
                f"({type(exc).__name__}); page check results were retained",
            )
    except Exception as exc:
        execution['status'] = 'error'
        mark_execution_stage(execution, 'page_pipeline', error=type(exc).__name__)
        conn.execute("UPDATE pages SET status='error' WHERE id=?", (page_id,))
        # Retain completed deterministic observations on a partial page.
        record_page_execution(conn, scan_id, page_id, execution)
        LOGGER.warning('Page %s inspection incomplete: %s', page_id, type(exc).__name__)
    finally:
        page.close()
        page_elapsed = perf_counter() - page_started
        threshold = config.per_page_budget_seconds
        if threshold is not None and page_elapsed > threshold:
            _emit(
                progress,
                f"page {index}/{audit.page_count}: timing notice "
                f"({page_elapsed:.1f}s, threshold {threshold:.1f}s). "
                "The threshold does not stop checks.",
            )
        timings.page_durations.append(
            {
                "page_url": url,
                "page_id": page_id,
                "navigation_seconds": round(nav_elapsed, 3),
                "total_seconds": round(page_elapsed, 3),
            }
        )



def _collect_page_timings(total: ScanTimings, page: ScanTimings) -> None:
    """Preserve summed worker time separately from elapsed batch time."""
    total.page_navigation_seconds += page.page_navigation_seconds
    total.axe_core_seconds += page.axe_core_seconds
    total.custom_heuristics_seconds += page.custom_heuristics_seconds
    total.evidence_capture_seconds += page.evidence_capture_seconds
    total.screenshot_seconds += page.screenshot_seconds
    total.page_durations.extend(page.page_durations)
    total.operation_durations.extend(page.operation_durations)


def _run_page_batch(
    context: Any, pool: BrowserWorkerPool, audit: _Audit, tasks: list[_PageTask],
) -> None:
    """Commit the whole bounded batch only after every reader and writer has stopped."""
    from concurrent.futures import wait

    conn = audit.conn
    conn.defer_commits = True
    conn.parallel_pages = len(tasks) > 1
    futures = []
    try:
        try:
            for task in tasks[1:]:
                futures.append(pool.submit(_inspect_page, task, audit))
            _inspect_page(context, tasks[0], audit)
        finally:
            wait(futures)
        for future in futures:
            future.result()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.parallel_pages = False
        conn.defer_commits = False
    conn.commit()


def run_scan(
    urls: list[str],
    config: AppConfig,
    *,
    authorized: set[str],
    output_dir: str | Path,
    report_path: str | Path | None = None,
    no_ai: bool | None = None,
    progress: Progress | None = None,
    mode: str | None = None,
    clean: bool = False,
    exclude_test_urls: bool = False,
    scope_file: str | Path | None = None,
    scope_only: bool = False,
    preallocated_scan_id: int | None = None,
) -> ScanResult:
    """Run crawl, deterministic checks, AI, decisions, recommendations, and report."""
    t_scan_start = perf_counter()
    timings = ScanTimings()
    output = Path(output_dir)

    # Determine execution mode: AI is disabled by default unless explicitly requested
    if mode is not None:
        selected_mode = mode
    elif no_ai is not None:
        selected_mode = "deterministic" if no_ai else "full"
    elif config.ai_analysis_enabled:
        selected_mode = "full"
    else:
        selected_mode = "deterministic"

    if selected_mode not in {"axe-only", "deterministic", "full"}:
        raise ValueError(f"Unknown scan mode: {selected_mode}")
    output.mkdir(parents=True, exist_ok=True)
    conn = init_db(config.database_path)
    conn.commit_seconds = 0.0

    target_scope_file = scope_file or getattr(config, "scope_file", None)
    is_scope_only = scope_only or getattr(config, "scope_only", False)
    from .scope import ScopeProfile, apply_scope_to_scan, derive_draft_scope

    if target_scope_file:
        scope_profile = ScopeProfile.load(target_scope_file)
        _emit(
            progress,
            f"scope: loaded profile ({len(scope_profile.journeys)} journey(s))",
        )
    else:
        scope_profile = derive_draft_scope(pages=[{"url": u} for u in urls])
        _emit(
            progress,
            f"scope: derived draft profile with {len(scope_profile.journeys)} journey(s)",
        )

    scan_config = config.model_dump()
    scan_config["execution_mode"] = selected_mode
    scan_config["ai_analysis_enabled"] = selected_mode == "full"
    scan_config["scope"] = scope_profile.to_dict()
    scan_config["scope_only"] = is_scope_only
    from .provenance import compatible_resume, engine_provenance, resume_identity

    scan_config['engine_provenance'] = engine_provenance()
    scan_config['execution_policy_version'] = 1
    requested_urls = json.dumps(urls)
    if preallocated_scan_id is not None:
        # Two dashboard workers may share a URL. Claim only the row advertised
        # to this launcher's progress stream and consume its reservation once.
        scan_id = preallocated_scan_id
        try:
            reservation = conn.execute(
                "SELECT config_json FROM scans WHERE id=? AND urls=? AND status='running'",
                (scan_id, requested_urls),
            ).fetchone()
            stored = json.loads(reservation["config_json"]) if reservation else {}
            if not stored.get("preallocated_api_scan"):
                raise ValueError("This scan no longer has a matching dashboard reservation.")
            scan_config["dashboard_scan"] = True
            scan_config["compliance_profile"] = stored.get("compliance_profile", "global_full")
            scan_config["resume_identity"] = resume_identity(urls, scan_config, output)
            claimed = conn.execute(
                "UPDATE scans SET config_json=? "
                "WHERE id=? AND urls=? AND status='running' AND config_json=?",
                (json.dumps(scan_config), scan_id, requested_urls, reservation["config_json"]),
            )
            if claimed.rowcount != 1:
                raise ValueError("This scan no longer has a matching dashboard reservation.")
            conn.commit()
        except Exception:
            conn.close()
            raise
    else:
        scan_config["resume_identity"] = resume_identity(urls, scan_config, output)
        previous = conn.execute(
            "SELECT id, urls, status, config_json FROM scans ORDER BY id DESC LIMIT 20"
        ).fetchall()
        scan_id = next(
            (
                row["id"]
                for row in previous
                if row["urls"] == requested_urls and row["status"] != "completed"
                and compatible_resume(row["config_json"], scan_config["resume_identity"])
                and not conn.execute(
                    "SELECT 1 FROM pages p JOIN check_results cr ON cr.page_id=p.id "
                    "WHERE p.scan_id=? AND p.status != 'completed' LIMIT 1", (row["id"],)
                ).fetchone()
            ),
            None,
        )
        if scan_id is None:
            scan_id = repo.create_scan(conn, urls, scan_config, str(output))
        else:
            conn.execute(
                "UPDATE scans SET config_json = ? WHERE id = ?",
                (json.dumps(scan_config), scan_id),
            )
            conn.commit()
    try:
        _emit(progress, "crawl: discovering authorized same-domain pages")
        t_crawl = perf_counter()
        page_urls = discover(urls, config, authorized, timings=timings)
        from .crawler.ledger import persist_crawl_ledger

        persist_crawl_ledger(conn, scan_id, getattr(timings, "crawl_ledger", []))
        from .safety import is_test_staging_url

        staging_matches = [u for u in page_urls if is_test_staging_url(u)]
        if staging_matches:
            _emit(
                progress,
                f"[HYGIENE] Flagged {len(staging_matches)} test/staging URL(s): "
                f"{', '.join(staging_matches[:3])}",
            )
            if exclude_test_urls:
                page_urls = [u for u in page_urls if not is_test_staging_url(u)]
                _emit(
                    progress,
                    f"[HYGIENE] Excluded test/staging URLs. Remaining: {len(page_urls)}",
                )

        page_urls = sorted(page_urls)
        timings.crawl_seconds = perf_counter() - t_crawl
        _emit(
            progress, f"crawl: discovered {len(page_urls)} page(s) in {timings.crawl_seconds:.2f}s"
        )
        from .crawler.clustering import (
            cluster_discovered_urls,
            normalize_path_pattern,
        )
        from .decision.manual_register import get_manual_observations

        discovered_content = getattr(timings, 'page_content', {})
        interactive_profiles = getattr(timings, 'page_interactive_profiles', {})
        interactive_counts = {
            u: int((prof or {}).get('interactive_count', 0))
            for u, prof in interactive_profiles.items()
        }
        never_dedupe_urls: set[str] = set()
        # (a) Primary navigation links
        never_dedupe_urls.update(getattr(timings, 'primary_nav_urls', []) or [])
        # (b) Matches any journey
        if discovered_content and scope_profile:
            for u in page_urls:
                c_info = discovered_content.get(u, {})
                if scope_profile.match_page_signals(
                    u, c_info.get('title', ''), c_info.get('content_signals', [])
                ):
                    never_dedupe_urls.add(u)
        # (c) Contains form, video, audio, iframe, or ARIA widget roles
        for u, prof in interactive_profiles.items():
            if (prof or {}).get('has_never_dedupe_widget'):
                never_dedupe_urls.add(u)
        # (d) Returned a non-200 in any previous scan
        try:
            prev_rows = conn.execute(
                "SELECT DISTINCT url FROM pages WHERE scan_id != ? AND status = 'error'",
                (scan_id,),
            ).fetchall()
            for r in prev_rows:
                never_dedupe_urls.add(r['url'])
            prev_execs = conn.execute(
                "SELECT DISTINCT p.url FROM page_executions pe "
                "JOIN pages p ON p.id = pe.page_id "
                "WHERE pe.scan_id != ? AND pe.http_status >= 400",
                (scan_id,),
            ).fetchall()
            for r in prev_execs:
                never_dedupe_urls.add(r['url'])
        except Exception:
            pass
        # (e) Named in the imported manual register (match by normalized path)
        try:
            from urllib.parse import urlparse as _urlparse

            reg_issues = get_manual_observations(conn)
            reg_paths = {
                (
                    _urlparse(str(item.get('url') or item.get('page_url') or ''))
                    .path.rstrip('/')
                    or '/'
                )
                for item in reg_issues
                if item.get('url') or item.get('page_url')
            }
            for u in page_urls:
                u_path = _urlparse(u).path.rstrip('/') or '/'
                if u_path in reg_paths:
                    never_dedupe_urls.add(u)
        except Exception:
            pass

        sampled_urls, clusters_map = cluster_discovered_urls(
            page_urls,
            max_per_cluster=config.max_pages_per_cluster,
            skeletons=getattr(timings, 'page_skeletons', None),
            interactive_counts=interactive_counts,
            never_dedupe_urls=never_dedupe_urls,
            min_per_cluster=2,
        )
        scan_config['discovered_page_content'] = discovered_content
        scan_config['template_sampled_for'] = {
            sampled_u: skipped_list
            for cluster in clusters_map.values()
            for sampled_u, skipped_list in cluster.sampled_for.items()
        }
        conn.execute('UPDATE scans SET config_json=? WHERE id=?',
                     (json.dumps(scan_config), scan_id))

        # Pre-seed template_clusters and crawl_coverage in database
        for _proto_id, cluster in clusters_map.items():
            conn.execute(
                """
                INSERT OR REPLACE INTO template_clusters
                (scan_id, template_id, path_pattern, cluster_size, sampled_count, urls)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    scan_id,
                    cluster.template_id,
                    cluster.path_pattern,
                    cluster.cluster_size,
                    len(cluster.sampled_urls),
                    json.dumps(cluster.all_urls),
                ),
            )

        blocked_map = getattr(timings, "blocked_urls", {})
        discovered_cnt = len(page_urls)
        conn.execute(
            """
            INSERT INTO crawl_coverage
            (
                scan_id, discovered_count, sampled_count,
                skipped_template_count, blocked_count, blocked_urls
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                scan_id,
                discovered_cnt,
                len(sampled_urls),
                len(page_urls) - len(sampled_urls),
                len(blocked_map),
                json.dumps(blocked_map),
            ),
        )
        conn.commit()

        existing = {
            row["url"]: row
            for row in conn.execute("SELECT * FROM pages WHERE scan_id = ?", (scan_id,)).fetchall()
        }

        # Discovery HTTP errors are real sampled-target failures, not invisible omissions.
        for candidate in getattr(timings, 'crawl_ledger', []):
            if (candidate.get('state') != 'FAILED' or not candidate.get('loaded')
                    or type(candidate.get('http_status')) is not int):
                continue
            failed_url = candidate['url']
            if failed_url in existing:
                continue
            pid = repo.create_page(conn, scan_id, failed_url)
            failed_execution = begin_page_execution(
                scan_id, pid, failed_url, mode=selected_mode, required_stages=['navigation'])
            failed_execution.update(candidate.get('navigation_metadata') or {})
            failed_execution.update(loaded=True, http_status=candidate['http_status'],
                                    final_url=failed_url, status='error',
                                    render_quality='BLOCKED_ERROR', page_state='FAILED')
            mark_execution_stage(failed_execution, 'navigation', error=candidate['reason'])
            conn.execute("UPDATE pages SET status='error',render_quality='BLOCKED_ERROR' "
                         "WHERE id=?", (pid,))
            record_page_execution(conn, scan_id, pid, failed_execution)
        conn.commit()

        # Mark skipped pages in pages table with their template_id and known HTTP status
        discovered_statuses: dict[str, int] = dict(getattr(timings, "page_http_statuses", {}) or {})
        for candidate in getattr(timings, "crawl_ledger", []):
            c_url = candidate.get("url")
            c_status = candidate.get("http_status")
            if c_url and isinstance(c_status, int) and c_url not in discovered_statuses:
                discovered_statuses[c_url] = c_status

        sampled_set = set(sampled_urls)
        skipped_page_rows: list[tuple[int, str]] = []
        for u in page_urls:
            if u not in sampled_set and u not in existing:
                pat = normalize_path_pattern(u)
                c_id = f"tmpl_{hashlib.sha256(pat.encode('utf-8')).hexdigest()[:12]}"
                c_id = next((c.template_id for c in clusters_map.values() if u in c.all_urls), c_id)
                pid = repo.create_page(conn, scan_id, u)
                known_status = discovered_statuses.get(u)
                if isinstance(known_status, int) and known_status >= 400:
                    failed_exec = begin_page_execution(
                        scan_id, pid, u, mode=selected_mode, required_stages=["navigation"]
                    )
                    failed_exec.update(
                        loaded=True,
                        http_status=known_status,
                        final_url=u,
                        status="error",
                        render_quality="BLOCKED_ERROR",
                        page_state="FAILED",
                    )
                    mark_execution_stage(failed_exec, "navigation", error=f"HTTP {known_status}")
                    conn.execute(
                        "UPDATE pages SET status='error', render_quality='BLOCKED_ERROR', "
                        "template_id=? WHERE id=?",
                        (c_id, pid),
                    )
                    record_page_execution(conn, scan_id, pid, failed_exec)
                else:
                    conn.execute(
                        "UPDATE pages SET status = 'skipped_template_cluster', template_id = ? "
                        "WHERE id = ?",
                        (c_id, pid),
                    )
                    if isinstance(known_status, int):
                        skipped_exec = begin_page_execution(
                            scan_id, pid, u, mode=selected_mode, required_stages=[]
                        )
                        skipped_exec.update(
                            loaded=True,
                            http_status=known_status,
                            final_url=u,
                            status="skipped_template_cluster",
                            page_state="SKIPPED",
                        )
                        record_page_execution(conn, scan_id, pid, skipped_exec)
                    else:
                        skipped_page_rows.append((pid, u))

        page_shapes: list[dict[str, Any]] = []
        cross_page_shapes_complete = True

        t_b_init = perf_counter()
        with chromium_context(config) as context:
            timings.browser_init_seconds = perf_counter() - t_b_init
            # N1 step 4 / N15: probe HTTP status for any skipped page whose status is still unknown.
            for pid, skipped_url in skipped_page_rows:
                probed_status: int | None = None
                try:
                    from .safety import validate_url as _validate_url

                    _validate_url(skipped_url, authorized)
                    req_ctx = getattr(context, "request", None)
                    if req_ctx is not None:
                        resp = req_ctx.head(skipped_url, timeout=10_000)
                        if resp.status in (405, 501):
                            resp = req_ctx.get(skipped_url, timeout=10_000)
                        probed_status = int(resp.status)
                except Exception:
                    probed_status = None
                skipped_exec = begin_page_execution(
                    scan_id, pid, skipped_url, mode=selected_mode, required_stages=[]
                )
                if isinstance(probed_status, int) and probed_status >= 400:
                    skipped_exec.update(
                        loaded=True,
                        http_status=probed_status,
                        final_url=skipped_url,
                        status="error",
                        render_quality="BLOCKED_ERROR",
                        page_state="FAILED",
                    )
                    mark_execution_stage(skipped_exec, "navigation", error=f"HTTP {probed_status}")
                    conn.execute(
                        "UPDATE pages SET status='error', render_quality='BLOCKED_ERROR' "
                        "WHERE id=?",
                        (pid,),
                    )
                else:
                    skipped_exec.update(
                        loaded=probed_status is not None,
                        http_status=probed_status,
                        final_url=skipped_url,
                        status="skipped_template_cluster",
                        page_state="SKIPPED",
                    )
                record_page_execution(conn, scan_id, pid, skipped_exec)
            conn.commit()
            for completed_row in existing.values():
                if completed_row["status"] != "completed":
                    continue
                shape = _stored_page_shape(conn, completed_row["id"])
                if shape is None:
                    resumed_page = None
                    try:
                        resumed_page = load_page(
                            context,
                            completed_row["url"],
                            config,
                            authorized,
                            timings=timings,
                            profile_stage="resume_shape_navigation",
                        )
                        response_status = getattr(resumed_page, "last_response_status", 200)
                        if isinstance(response_status, int) and response_status >= 400:
                            raise ValueError("Completed page could not be reconstructed")
                        shape = _extract_page_shape(resumed_page, completed_row["render_quality"])
                        _store_page_shape(conn, completed_row["id"], shape)
                    except Exception as exc:
                        cross_page_shapes_complete = False
                        LOGGER.warning(
                            "Could not restore comparison shape for page %s: %s",
                            completed_row["id"],
                            type(exc).__name__,
                        )
                    finally:
                        if resumed_page is not None:
                            resumed_page.close()
                if shape is not None:
                    page_shapes.append(shape)
            # One context per browser thread. SQLite's serialized mode is required for
            # sharing the scan transaction. Keep a serial fallback for other builds.
            pending = []
            for index, url in enumerate(sampled_urls, 1):
                row = existing.get(url)
                if row and row["status"] == "completed":
                    _emit(progress, f"page {index}/{len(sampled_urls)}: skipped completed {url}")
                else:
                    pending.append((index, url))
            workers = min(config.max_concurrent_pages, len(pending))
            if sqlite3.threadsafety != 3 or config.total_budget_seconds is not None:
                workers = min(workers, 1)
            elif preallocated_scan_id is not None and (
                "max_concurrent_pages" not in config.model_fields_set
            ):
                workers = dashboard_workers(len(pending))
            pool_config = config
            load_gate = None
            if workers > config.max_concurrent_pages:
                # Schedule local work freely. The gate inside _inspect_page owns
                # both the original navigation limit and the inter-page delay.
                load_gate = PageLoadGate(config)
                pool_config = config.model_copy(update={
                    "max_concurrent_pages": workers, "page_delay_seconds": 0.0,
                })
            timings.page_workers = workers
            template_ids = {
                u: cluster.template_id
                for cluster in clusters_map.values()
                for u in cluster.all_urls
            }
            audit = _Audit(
                config, scan_id, conn, authorized, output, selected_mode,
                scope_profile, is_scope_only, len(sampled_urls), progress if workers == 1 else None,
                load_gate,
            )
            audit_started = perf_counter()
            if workers:
                _emit(progress, f"audit: checking {len(pending)} page(s)")
            with BrowserWorkerPool(
                pool_config, context_factory=chromium_context, max_workers=max(0, workers - 1),
            ) as pool:
                for offset in range(0, len(pending), max(workers, 1)):
                    if config.total_budget_seconds is not None:
                        pool.wait_for_turn()
                    if (
                        config.total_budget_seconds is not None
                        and perf_counter() - t_scan_start >= config.total_budget_seconds
                    ):
                        _emit(
                            progress,
                            f"budget: total budget of {config.total_budget_seconds:.1f}s reached; "
                            "remaining pages skipped",
                        )
                        break
                    tasks = []
                    conn.defer_commits = True
                    for index, url in pending[offset:offset + workers]:
                        row = existing.get(url)
                        page_id = row["id"] if row else repo.create_page(conn, scan_id, url)
                        page_in_journey = bool(scope_profile.match_page(url))
                        configured_page_mode = (
                            'axe-only' if is_scope_only and not page_in_journey else selected_mode
                        )
                        execution = begin_page_execution(
                            scan_id, page_id, url, mode=configured_page_mode,
                            required_stages=[
                                'deterministic_pipeline', 'image_inventory', 'finding_enrichment'],
                            journey_membership='MATCHED' if page_in_journey else 'OUTSIDE',
                        )
                        record_page_execution(conn, scan_id, page_id, execution)
                        tasks.append(_PageTask(index, page_id, url, template_ids[url], execution))
                    conn.defer_commits = False
                    conn.commit()
                    if config.total_budget_seconds is None:
                        pool.wait_for_turn()
                    label = f"page {tasks[0].index}/{len(sampled_urls)}: evidence and checks"
                    _emit(progress, label)
                    _run_page_batch(context, pool, audit, tasks)
                    for task in tasks:
                        _collect_page_timings(timings, task.timings)
                        for message in task.messages:
                            _emit(progress, message)
                        if task.shape is not None:
                            page_shapes.append(task.shape)
                        if not task.shape_complete:
                            cross_page_shapes_complete = False
                        provenance = scan_config["engine_provenance"]
                        if (task.browser_fingerprint and
                                provenance.get("browser_fingerprint") != task.browser_fingerprint):
                            provenance["browser_fingerprint"] = task.browser_fingerprint
                            conn.execute("UPDATE scans SET config_json=? WHERE id=?",
                                         (json.dumps(scan_config), scan_id))
                            conn.commit()
                    _emit(
                        progress,
                        f"page {tasks[-1].index}/{len(sampled_urls)}: "
                        f"processed {offset + len(tasks)}/{len(pending)} scheduled page(s)",
                    )
            timings.page_audit_wall_seconds = perf_counter() - audit_started

            from .checks.pdf_checker import (
                audit_discovered_pdf_documents,
                group_pdf_findings,
                summarize_third_party_pdf_skips,
            )

            _emit(
                progress,
                "documents: auditing linked and embedded PDF documents across all discovered pages",
            )
            if is_scope_only:
                pdf_target_urls = [u for u in page_urls if scope_profile.match_page_signals(
                    u, discovered_content.get(u, {}).get('title', ''),
                    discovered_content.get(u, {}).get('content_signals', []))]
            else:
                pdf_target_urls = page_urls
            audit_discovered_pdf_documents(
                context,
                pdf_target_urls,
                scan_id,
                conn,
                output_dir,
                authorized or set(),
                timings=timings,
                allowed_document_hosts=config.allowed_document_hosts,
            )
        group_pdf_findings(conn, scan_id)
        for skip_line in summarize_third_party_pdf_skips(conn, scan_id):
            _emit(progress, skip_line)
        from .crawler.scan_warnings import record_scan_warnings

        record_scan_warnings(conn, scan_id, page_shapes, getattr(timings, 'crawl_ledger', []))
        from .checks.cross_page import check_cross_page

        if cross_page_shapes_complete:
            repo.replace_scan_check_results(conn, scan_id)
            check_cross_page(page_shapes, conn, scan_id)
        else:
            _emit(
                progress,
                "cross-page: retained previous results because one or more page comparison "
                "inputs were unavailable; comparisons were not refreshed",
            )
        _emit(progress, "browser: released before AI pass")
        ai_stats = None
        client: SuggestionClient = _NoAIClient()
        if selected_mode == "full":
            _emit(progress, "ai: contextual triage and validation")
            t_ai_init = perf_counter()
            from .ai.call_wrapper import AICallWrapper, ai_phase_budget
            from .ai.ollama_client import OllamaClient
            from .ai.tool_bug import (
                interpret_keyboard_trace,
                looks_like_tool_bug,
                retest_keyboard,
            )
            from .ai.triage import batch_triage_packets, route_triaged_findings
            from .evidence.packet import finding_to_evidence_packet

            deterministic_elapsed = max(0.0, perf_counter() - t_scan_start)
            timings.ai_wall_budget_seconds = ai_phase_budget(
                config, deterministic_elapsed, inspected_pages=len(sampled_urls)
            )
            deadlines = [value for value in (
                perf_counter() + timings.ai_wall_budget_seconds
                if timings.ai_wall_budget_seconds is not None else None,
                t_scan_start + config.total_budget_seconds
                if config.total_budget_seconds is not None else None,
            ) if value is not None]
            ollama_client = OllamaClient(config)
            ai_caller = AICallWrapper(
                config,
                conn=conn,
                scan_id=scan_id,
                client=ollama_client,
                timeout_seconds=config.ollama_timeout_seconds,
                deadline=min(deadlines) if deadlines else None,
            )
            client = ai_caller
            timings.ai_init_seconds = perf_counter() - t_ai_init

            t_ai_inf = perf_counter()

            # 1. Keyboard tool-bug check across pages
            kb_rows = conn.execute(
                """
                SELECT f.id, f.public_id, f.rule_id, f.selector, f.title, p.url, p.id as page_id
                FROM findings f
                JOIN check_results cr ON cr.id = f.check_result_id
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ? AND f.rule_id IN ('keyboard-reachable', 'keyboard-trap')
                """,
                (scan_id,),
            ).fetchall()
            kb_findings = [dict(r) for r in kb_rows]
            if (ai_caller.rule_enabled("keyboard-tool-bug") and
                    looks_like_tool_bug(kb_findings, total_pages=len(page_urls))):
                _emit(
                    progress,
                    "[KEYBOARD] Identical barrier across pages; verifying with Tab trace...",
                )
                first_kb = kb_findings[0]
                trace: list[str] = []
                try:
                    with chromium_context(config) as retest_ctx:
                        r_page = load_page(retest_ctx, first_kb["url"], config, authorized)
                        try:
                            trace = retest_keyboard(
                                r_page, first_kb.get("selector", ""), max_tabs=60
                            )
                        finally:
                            r_page.close()
                except Exception as exc:
                    trace = [f"Trace capture error: {exc}"]
                kb_assessment = interpret_keyboard_trace(
                    ai_caller, first_kb.get("title") or first_kb["rule_id"], trace
                )
                if kb_assessment.likely_tool_artifact or kb_assessment.claim_supported == "no":
                    _emit(
                        progress,
                        f"[KEYBOARD] Advisory re-test assessment: {kb_assessment.explanation}",
                    )
                    for k_item in kb_findings:
                        conn.execute(
                            """
                            UPDATE findings
                            SET triage_verdict = 'needs_human',
                                triage_confidence = NULL,
                                triage_reason = ?
                            WHERE id = ?
                            """,
                            (f"Keyboard advisory: {kb_assessment.explanation}", k_item["id"]),
                        )
                    conn.commit()

            # 2. Contextual heuristic findings triage (deterministic checks like reflow,
            # resize-text, target-size, page-language, keyboard-trap are excluded from AI triage)
            heur_rows = conn.execute(
                """
                SELECT f.*, cr.detail, p.url as page_url, p.id as page_id
                FROM findings f
                JOIN check_results cr ON cr.id = f.check_result_id
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ? AND cr.result = 'FAIL' AND f.rule_id IN (
                    'color-alone', 'alt-text-quality', 'link-button-clarity',
                    'heading-label-quality', 'images-of-text', 'form-error-helpfulness',
                    'pause-stop-hide'
                )
                AND f.finding_status IN ('OPEN', 'NEEDS_REVIEW')
                """,
                (scan_id,),
            ).fetchall()
            candidate_findings = [
                dict(r) for r in heur_rows if r["status"] != "LIKELY_FALSE_POSITIVE"
                and ai_caller.rule_enabled(r["rule_id"])
            ]

            row_before = conn.execute(
                """
                SELECT COUNT(*) FROM findings f
                JOIN check_results cr ON cr.id = f.check_result_id
                JOIN pages p ON p.id = cr.page_id
                WHERE p.scan_id = ? AND cr.result = 'FAIL'
                AND f.status NOT IN ('LIKELY_FALSE_POSITIVE', 'AI_ERROR')
                """,
                (scan_id,),
            ).fetchone()
            open_before = int(row_before[0]) if row_before else len(candidate_findings)

            if candidate_findings:
                _emit(progress, f"ai: triaging {len(candidate_findings)} heuristic finding(s)")
                from .evidence.image import is_sufficient_image_crop

                packets = []
                for item in candidate_findings:
                    packet = finding_to_evidence_packet(item)
                    image_dependent = "image" in packet.rule or "alt" in packet.rule
                    if image_dependent and not is_sufficient_image_crop(packet.screenshot_crop_b64):
                        ai_caller.record_block("missing_pixels", task_name="triage_finding")
                        detail = json.loads(item.get("detail") or "{}")
                        detail.update(ai_status="BLOCKED", ai_error=None,
                                      ai_block_reason="missing_pixels")
                        conn.execute("UPDATE check_results SET detail=? WHERE id=?",
                                     (json.dumps(detail), item["check_result_id"]))
                        continue
                    packets.append(packet)
                # Keep local model execution sequential to avoid concurrent VRAM pressure.
                triage_results = batch_triage_packets(ai_caller, packets, max_concurrency=1)
                active_findings, likely_fps, _ai_errors_count = route_triaged_findings(
                    candidate_findings,
                    triage_results,
                    confidence_threshold=config.confidence_threshold or 0.85,
                )

                for fp in likely_fps:
                    conn.execute(
                        """
                        UPDATE findings
                        SET triage_verdict = ?,
                            triage_confidence = ?, triage_reason = ?,
                            source = COALESCE(?, source), model_name = ?
                        WHERE id = ?
                        """,
                        (
                            fp.get("triage_verdict"),
                            fp.get("triage_confidence"),
                            fp.get("triage_reason"),
                            fp.get("triage_source"),
                            fp.get("triage_model"),
                            fp["id"],
                        ),
                    )

                for act in active_findings:
                    conn.execute(
                        """
                        UPDATE findings
                        SET triage_verdict = ?, triage_confidence = ?, triage_reason = ?,
                            source = COALESCE(?, source), model_name = ?
                        WHERE id = ?
                        """,
                        (
                            act.get("triage_verdict"),
                            act.get("triage_confidence"),
                            act.get("triage_reason"),
                            act.get("triage_source"),
                            act.get("triage_model"),
                            act["id"],
                        ),
                    )

                for item in candidate_findings:
                    f_id = str(item.get("public_id") or item.get("id"))
                    t = triage_results.get(f_id)
                    if t:
                        detail = json.loads(item.get("detail") or "{}")
                        detail.update(ai_status=t.ai_status, ai_error=t.ai_error)
                        conn.execute("UPDATE check_results SET detail=? WHERE id=?",
                                     (json.dumps(detail), item["check_result_id"]))
                    if t and t.source != 'code-rule' and t.ai_status in {"COMPLETED", "CACHED"}:
                        from .ai.advisories import record_advisory

                        supplied_ids = [r[0] for r in conn.execute(
                            "SELECT id FROM evidence WHERE finding_id=? AND evidence_type NOT IN "
                            "('ai_advisory','ai_advisory_review') ORDER BY id", (item['id'],))]
                        record_advisory(conn, item['id'], kind='triage', suggestion=t.model_dump(),
                                        evidence_ids=supplied_ids,
                                        model=t.model_name)
                    if t and (
                        "ai_error" in (t.reason or "")
                        or "ai_error" in (t.missing_evidence or "")
                        or (t.verdict != "needs_human" and t.confidence == 0.0)
                    ):
                        conn.execute(
                            "UPDATE findings SET triage_verdict = 'needs_human', "
                            "triage_confidence = NULL, triage_reason = ? "
                            "WHERE id = ?",
                            (t.reason, item["id"]),
                        )
                ai_caller.persist_recorded_calls(conn, scan_id)
                conn.commit()

                row_after = conn.execute(
                    """
                    SELECT COUNT(*) FROM findings f
                    JOIN check_results cr ON cr.id = f.check_result_id
                    JOIN pages p ON p.id = cr.page_id
                    WHERE p.scan_id = ? AND cr.result = 'FAIL'
                    AND f.status NOT IN ('LIKELY_FALSE_POSITIVE', 'AI_ERROR')
                    """,
                    (scan_id,),
                ).fetchone()
                open_after = int(row_after[0]) if row_after else len(active_findings)

                fp_count = len(likely_fps)
                conf_count = sum(1 for t in triage_results.values() if t.verdict == "confirmed")
                human_count = sum(1 for t in triage_results.values() if t.verdict == "needs_human")

                _emit(
                    progress,
                    f"[AI TRIAGE] Heuristic findings: {len(candidate_findings)} | "
                    f"Suggested false positives awaiting review: {fp_count} | "
                    f"Suggested confirmations: {conf_count} | "
                    f"Escalated: {human_count} | Open issues: {open_before} -> {open_after}",
                )

            from .ai.decorative import classify_review_queue_images

            _emit(progress, "ai: classifying manual review images with vision model")
            v_stats = classify_review_queue_images(conn, scan_id, ai_caller)
            queued_cnt = v_stats.get("queued_images", 0)
            uniq_cnt = v_stats.get("unique_visuals", 0)
            auto_cnt = v_stats.get("auto_decorative", 0)
            vis_cnt = v_stats.get("vision_classified", 0)
            hum_cnt = v_stats.get("needs_human", 0)
            budget_cnt = v_stats.get("budget_reached", 0)
            _emit(
                progress,
                f"[AI REVIEW] {queued_cnt} queued images deduplicated to {uniq_cnt} unique visuals "
                f"({vis_cnt} vision-classified, {auto_cnt} auto-decorative, "
                f"{budget_cnt} budget_reached, {hum_cnt} needs human review)",
            )

            ai_caller.persist_recorded_calls(conn, scan_id)
            timings.ai_inference_seconds = perf_counter() - t_ai_inf
            timings.ai_block_reasons = dict(ai_caller.blocked_reason_distribution)
            timings.ai_call_count = getattr(ai_caller, "calls_made", 0)
            timings.ai_cache_hits = getattr(ai_caller, "cache_hits", 0)
            timings.ai_cache_misses = getattr(ai_caller, "cache_misses", 0)
            timings.ai_cache_lookups = getattr(ai_caller, "cache_lookups", 0) or (
                timings.ai_cache_hits + timings.ai_cache_misses
            )
            timings.ai_total_prompts = timings.ai_cache_lookups
            timings.ai_requests_sent = (
                getattr(ai_caller, "requests_sent_to_provider", 0) or timings.ai_call_count
            )
            timings.ai_successful_responses = getattr(ai_caller, "successful_responses", 0)
            timings.ai_timeouts = getattr(ai_caller, "timeout_count", 0)
            timings.ai_retries = getattr(ai_caller, "total_retries", 0)
            timings.ai_failures = getattr(ai_caller, "total_failures", 0)
            timings.ai_model_latency_seconds = getattr(ai_caller, "total_inference_seconds", 0.0)
            timings.ai_suggestions_generated = int(v_stats.get("suggestions_generated", 0))
            timings.ai_suggestions_displayed = int(v_stats.get("suggestions_displayed", 0))
            timings.ai_request_telemetry = [
                {
                    "task_name": call.get("task_name"),
                    "model": call.get("model"),
                    "prompt_version": call.get("prompt_version"),
                    "latency_seconds": round(float(call.get("latency") or 0.0), 3),
                    "cache_hit": bool(call.get("cache_hit")),
                    "retried": bool(call.get("retried")),
                }
                for call in ai_caller.recorded_calls
            ]
            _emit(
                progress,
                f"ai: {timings.ai_cache_lookups} lookup(s) ({timings.ai_cache_hits} hit(s), "
                f"{timings.ai_cache_misses} miss(es)), {timings.ai_call_count} attempt(s) "
                f"in {timings.ai_inference_seconds:.2f}s "
                f"(summed latency: {timings.ai_model_latency_seconds:.1f}s)",
            )
            ai_stats = getattr(ai_caller, "stats", None)
        else:
            timings.ai_init_seconds = 0.0
            timings.ai_inference_seconds = 0.0
            timings.ai_call_count = 0
            from .ai.decorative import classify_review_queue_images

            classify_review_queue_images(conn, scan_id, None)
            _emit(progress, "ai: skipped (deterministic mode active)")

        t_agg = perf_counter()
        _emit(progress, "scope: mapping findings and components to user journeys")
        apply_scope_to_scan(conn, scan_id, scope_profile)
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
        rec_elapsed = 0.0
        if selected_mode != "axe-only":
            _emit(progress, "recommend: generating finding recommendations")
            t_rec = perf_counter()
            _recommend(conn, scan_id, client, progress, ai_stats)
            rec_elapsed = perf_counter() - t_rec
            timings.recommendation_seconds = rec_elapsed
            if ai_stats is not None:
                ai_stats = ai_caller.stats
                ai_stats.recommendation_elapsed_seconds = getattr(
                    client, "suggestion_elapsed_seconds", 0.0
                )
                timings.ai_call_count = int(ai_stats.llm_calls)
                timings.ai_inference_seconds += client.suggestion_elapsed_seconds
                timings.ai_requests_sent = ai_caller.requests_sent_to_provider
                timings.ai_successful_responses = ai_caller.successful_responses
                timings.ai_timeouts = ai_caller.timeout_count
                timings.ai_retries = ai_caller.total_retries
                timings.ai_failures = ai_caller.total_failures
                timings.ai_model_latency_seconds = ai_caller.total_inference_seconds
                timings.ai_cache_lookups = ai_caller.cache_lookups
                timings.ai_cache_hits = ai_caller.cache_hits
                timings.ai_cache_misses = ai_caller.cache_misses
                timings.ai_total_prompts = ai_caller.total_prompts
                timings.ai_block_reasons = dict(ai_caller.blocked_reason_distribution)
                timings.ai_request_telemetry = [
                    {
                        "task_name": call.get("task_name"),
                        "model": call.get("model"),
                        "prompt_version": call.get("prompt_version"),
                        "latency_seconds": round(float(call.get("latency") or 0.0), 3),
                        "cache_hit": bool(call.get("cache_hit")),
                        "retried": bool(call.get("retried")),
                        "final_state": call.get("final_state", "COMPLETED"),
                        "request_sent": bool(call.get("request_sent")),
                    }
                    for call in ai_caller.recorded_calls
                ]
                ai_caller.persist_recorded_calls(conn, scan_id)
        if hasattr(client, "unload") and selected_mode == "full":
            client.unload()
        timings.aggregation_dedup_seconds = max(0.0, perf_counter() - t_agg - rec_elapsed)

        timings.total_seconds = perf_counter() - t_scan_start
        conn.execute(
            "UPDATE scans SET runtime_seconds = ? WHERE id = ?",
            (timings.total_seconds, scan_id),
        )
        conn.commit()

        from .decision.verification import recheck_prior_scan_findings

        v_summary = recheck_prior_scan_findings(conn, scan_id)
        if v_summary["rechecked"] > 0:
            _emit(
                progress,
                f"verification: rechecked {v_summary['rechecked']} prior finding(s) "
                f"({v_summary['passed']} passed, {v_summary['failed']} failed, "
                f"{v_summary['inconclusive']} inconclusive)",
            )

        from .crawler.finalize import finalize_crawl_ledger
        from .report.issue_log import export_scan_issue_log

        finalize_crawl_ledger(conn, scan_id, page_urls, getattr(timings, "crawl_ledger", []))

        issue_log_paths = export_scan_issue_log(conn, scan_id, output / "logs" / f"scan_{scan_id}")
        _emit(progress, f"issues: written {issue_log_paths[0]} and {issue_log_paths[1]}")

        report_file = Path(report_path) if report_path else None

        if report_file:
            _emit(progress, "report: rendering PDF")
            apply_scope_to_scan(conn, scan_id, scope_profile)
            timings.database_commit_seconds = conn.commit_seconds
            t_rep = perf_counter()
            build_report(
                conn,
                scan_id,
                report_file,
                timings=timings.to_dict(),
                timing_sink=timings,
                scope_profile=scope_profile,
                finalizing_scan=True,
            )
            timings.report_generation_seconds = perf_counter() - t_rep
            _emit(
                progress,
                f"report: written {report_file} in {timings.report_generation_seconds:.2f}s",
            )
        if clean and scan_output.exists():
            import shutil

            _emit(progress, "cleanup: removing intermediate page artifacts")
            shutil.rmtree(scan_output, ignore_errors=True)
        timings.total_seconds = perf_counter() - t_scan_start
        timings.database_commit_seconds = conn.commit_seconds
        conn.execute(
            "UPDATE scans SET status = 'completed', runtime_seconds = ? WHERE id = ?",
            (timings.total_seconds, scan_id),
        )
        conn.commit()
        timings.total_seconds = perf_counter() - t_scan_start
        timings.database_commit_seconds = conn.commit_seconds
        profile_path = (
            report_file.with_name("performance_profile.json")
            if report_file
            else scan_output / "performance_profile.json"
        )
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        from .url_utils import sanitize_text

        profile_text = sanitize_text(json.dumps(timings.to_dict(), indent=2))
        profile_path.write_text(profile_text, encoding="utf-8")
        _emit(
            progress,
            f"timings: total={timings.total_seconds:.2f}s "
            f"(crawl={timings.crawl_seconds:.2f}s, axe={timings.axe_core_seconds:.2f}s, "
            f"heuristics={timings.custom_heuristics_seconds:.2f}s, "
            f"ai={timings.ai_inference_seconds:.2f}s/{timings.ai_call_count} call(s), "
            f"report={timings.report_generation_seconds:.2f}s)",
        )
        return ScanResult(
            scan_id,
            report_file,
            ai_stats,
            timings=timings.to_dict(),
            issue_log_paths=issue_log_paths,
        )
    except Exception:
        if getattr(conn, "defer_commits", False):
            conn.defer_commits = False
            conn.rollback()
        with contextlib.suppress(Exception):
            from .crawler.finalize import finalize_crawl_ledger

            finalize_crawl_ledger(
                conn,
                scan_id,
                locals().get("page_urls", urls),
                getattr(timings, "crawl_ledger", []),
                failed=True,
            )
        conn.execute("UPDATE scans SET status = 'failed' WHERE id = ?", (scan_id,))
        conn.commit()
        raise
    finally:
        conn.close()
