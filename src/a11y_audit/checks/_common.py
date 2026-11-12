"""Shared result and evidence persistence for deterministic checks with root-cause deduplication."""

import contextlib
import json
import re
import sqlite3
from datetime import datetime
from typing import Any

from ..db import repo
from ..decision.fingerprint import (
    cluster_key,
    component_fingerprint,
    finding_fingerprint,
    normalize_selector,
)
from ..decision.occurrences import (
    attach_occurrence_evidence,
    observed_occurrence_summary,
    record_finding_occurrences,
)
from ..decision.status import normalize_status

RESULT_STATES = {"PASS", "FAIL", "NOT_APPLICABLE", "INCONCLUSIVE", "NEEDS_REVIEW", "NOT_TESTED"}


def _unique_sanitized_urls(urls: list[str]) -> list[str]:
    """Return report-facing page URLs once each, preserving their observed order."""
    from ..url_utils import sanitize_url

    return list(
        dict.fromkeys(
            clean for url in urls if (clean := sanitize_url(url)) and clean != "Cross-page"
        )
    )


def truncate_html_at_tag_boundary(html: str, max_length: int = 400) -> str:
    """Truncate HTML snippet strictly at a tag boundary and append '…'.

    Never truncates inside a tag (e.g. `<div class="fo...`).
    """
    if not html or len(html) <= max_length:
        return html

    cut_region = html[:max_length]
    last_gt = cut_region.rfind(">")
    last_lt = cut_region.rfind("<")

    if last_lt > last_gt:
        # We are inside an unclosed tag! Cut right before the tag or find its closing '>'
        if last_gt > 0:
            return html[: last_gt + 1] + "…"
        first_gt = html.find(">", max_length)
        if first_gt != -1:
            return html[: first_gt + 1] + "…"
        return html[:last_lt] + "…"

    if last_gt != -1:
        return html[: last_gt + 1] + "…"

    return cut_region + "…"


def _get_page_context(conn: sqlite3.Connection, page_id: int) -> tuple[int | None, str, str]:
    """Retrieve scan_id, url, and template_id for a page."""
    row = conn.execute(
        "SELECT scan_id, url, template_id FROM pages WHERE id = ?", (page_id,)
    ).fetchone()
    if row:
        return row["scan_id"], row["url"] or "", row["template_id"] or ""
    return None, "", ""


def _next_finding_number(conn: sqlite3.Connection, year: int) -> int:
    """Return next public sequence number for finding ID."""
    row = conn.execute(
        "SELECT COUNT(*) AS count FROM findings WHERE public_id LIKE ?",
        (f"A11Y-{year:04d}-%",),
    ).fetchone()
    return int(row["count"]) + 1 if row else 1


def register_finding(
    conn: sqlite3.Connection,
    *,
    scan_id: int | None,
    page_id: int | None,
    check_result_id: int | None,
    scan_check_result_id: int | None = None,
    rule_id: str,
    selector: str,
    title: str,
    detail: dict[str, Any],
    criterion: str | None = None,
    rule_engine: str = "custom-heuristic",
    component_id: str | None = None,
    template_id: str | None = None,
    dom_snippet: str | None = None,
    page_url: str = "",
    status: str = "OPEN",
    affected_urls: list[str] | None = None,
) -> int:
    """Register or group a failure finding, preserving occurrences and per-page evidence."""
    group_id = component_id or template_id or ""
    tag_candidate = detail.get("tag") or selector.split(":", 1)[0].split("#", 1)[0].split(".", 1)[0]
    comp_fp = component_fingerprint(
        tag=str(tag_candidate or "element"),
        classes=str(detail.get("classes") or ""),
        ancestors=detail.get("ancestor_chain", group_id),
    )
    if rule_id in {"alt-text-quality", "image-alt"} or criterion == "1.1.1":
        observed_alt = str(detail.get("alt") or "")
        if not observed_alt and dom_snippet:
            alt_m = re.search(r'alt=["\']([^"\']*)["\']', dom_snippet)
            if alt_m:
                observed_alt = alt_m.group(1)
        c_key = cluster_key(
            criterion or "1.1.1",
            comp_fp,
            f"alt-cluster::{selector}::alt={observed_alt}",
        )
    else:
        norm_s = normalize_selector(selector)
        c_key = cluster_key(
            criterion or "",
            comp_fp,
            f"{rule_id}::{norm_s}::{title}",
        )
    fingerprint = finding_fingerprint(
        rule_id=rule_id,
        selector=selector,
        template_or_component_id=group_id,
        state="|".join(
            (
                str(detail.get("state") or ""),
                str(detail.get("root_cause_mechanism") or title),
                status,
            )
        ),
    )
    c_key = cluster_key(
        criterion or "",
        comp_fp,
        f"{c_key}::{detail.get('root_cause_mechanism') or title}::{status}",
    )

    # Search for an existing finding with the same cluster key or fingerprint in this scan
    existing = None
    if scan_id is not None:
        existing = conn.execute(
            """
            SELECT f.id, f.public_id, f.occurrence_count, f.affected_urls, f.severity
            FROM findings f
            LEFT JOIN check_results cr ON f.check_result_id = cr.id
            LEFT JOIN pages p ON cr.page_id = p.id
            LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
            WHERE (p.scan_id = ? OR scr.scan_id = ?) AND (f.cluster_key = ? OR f.fingerprint = ?)
            LIMIT 1
            """,
            (scan_id, scan_id, c_key, fingerprint),
        ).fetchone()

    cluster_row = None
    if scan_id is not None and template_id:
        with contextlib.suppress(Exception):
            cluster_row = conn.execute(
                "SELECT cluster_size, urls FROM template_clusters "
                "WHERE scan_id = ? AND template_id = ?",
                (scan_id, template_id),
            ).fetchone()

    cluster_size = int(cluster_row["cluster_size"]) if cluster_row else 1
    cluster_urls: list[str] = []
    if cluster_row and cluster_row["urls"]:
        try:
            cluster_urls = json.loads(cluster_row["urls"])
        except Exception:
            cluster_urls = []

    if existing:
        finding_id = existing["id"]
        record_finding_occurrences(
            conn,
            finding_id,
            check_result_id=check_result_id,
            scan_check_result_id=scan_check_result_id,
            page_id=page_id,
            page_url=page_url,
            selector=selector,
            html=dom_snippet or detail.get("html") or "",
            detail=detail,
            affected_urls=affected_urls,
        )
        new_count, observed_urls = observed_occurrence_summary(conn, finding_id)

        # Update affected URLs list
        from ..url_utils import sanitize_url

        clean_page_url = sanitize_url(page_url)
        urls: list[str] = []
        if existing["affected_urls"]:
            try:
                urls = [sanitize_url(u) for u in json.loads(existing["affected_urls"])]
            except Exception:
                urls = [sanitize_url(existing["affected_urls"])]
        if clean_page_url and clean_page_url not in urls:
            urls.append(clean_page_url)
        for cu in cluster_urls:
            scu = sanitize_url(cu)
            if scu and scu not in urls:
                urls.append(scu)
        if affected_urls is not None:
            urls = _unique_sanitized_urls([*urls, *affected_urls])
        # Template siblings are coverage estimates, not observed defect locations.
        urls = observed_urls

        from ..decision.severity_rubric import evaluate_rule_rubric

        # Recalculate priority based on occurrences and rule type
        rubric_prio, rubric_sev, _ = evaluate_rule_rubric(
            rule_id,
            page_count=max(1, len(urls)),
        )
        priority = rubric_prio
        severity = rubric_sev

        clean_urls = [u for u in urls if u and u != "Cross-page"]
        affects_str = f"affects {len(clean_urls)} URLs" if len(clean_urls) > 1 else ""
        if affects_str:
            conn.execute(
                "UPDATE findings SET occurrence_count = ?, affected_urls = ?, "
                "priority = ?, severity = ?, "
                "description = CASE WHEN description IS NULL OR description = '' THEN ? "
                "WHEN description LIKE '%affects %' THEN description "
                "ELSE description || ' (' || ? || ')' END "
                "WHERE id = ?",
                (
                    new_count,
                    json.dumps(urls),
                    priority,
                    severity,
                    affects_str,
                    affects_str,
                    finding_id,
                ),
            )
        else:
            conn.execute(
                "UPDATE findings SET occurrence_count = ?, affected_urls = ?, "
                "priority = ?, severity = ? WHERE id = ?",
                (new_count, json.dumps(urls), priority, severity, finding_id),
            )
        conn.commit()
        return finding_id

    # New finding
    initial_count = max(cluster_size, int(detail.get("occurrence_count") or 1))
    from ..url_utils import sanitize_url

    clean_url = sanitize_url(page_url or detail.get("url") or "")
    urls = [sanitize_url(u) for u in cluster_urls if u]
    if clean_url and clean_url not in urls:
        urls.append(clean_url)
    if affected_urls is not None:
        urls = _unique_sanitized_urls(affected_urls)
        initial_count = max(1, len(urls))

    from ..decision.severity_rubric import evaluate_rule_rubric

    rubric_prio, rubric_sev, rubric_factors = evaluate_rule_rubric(
        rule_id,
        proposal=detail.get("severity_proposal") or detail,
        page_count=initial_count,
    )
    priority = rubric_prio
    severity = rubric_sev
    raw_impact = detail.get("impact") or severity.lower()

    from ..decision.fingerprint import generate_stable_finding_id
    from ..url_utils import sanitize_html_snippet, sanitize_text

    public_id = generate_stable_finding_id(
        rule_id=rule_id,
        selector=selector,
        url=clean_url,
        criterion=criterion,
    )
    year = datetime.now().year
    seq = _next_finding_number(conn, year)
    occurrence_id = f"OCC-{seq:06d}"

    expected = sanitize_text(detail.get("expected_condition"))
    observed = sanitize_text(detail.get("observed_condition"))
    repro = sanitize_text(detail.get("reproduction_steps"))
    clean_dom = sanitize_html_snippet(dom_snippet or detail.get("html"))

    from ..decision.quality_gate import regenerate_finding_quality, validate_finding_quality

    source_val = "axe" if "axe" in rule_engine.lower() else "heuristic"

    # Enforce universal quality gate before persisting any finding
    candidate_finding = {
        "rule_id": rule_id,
        "title": title,
        "selector": selector,
        "dom_snippet": clean_dom,
        "source": source_val,
    }
    is_valid, _ = validate_finding_quality(candidate_finding)
    if not is_valid:
        candidate_finding = regenerate_finding_quality(candidate_finding)
        is_valid, _ = validate_finding_quality(candidate_finding)
        if not is_valid:
            return 0
        rule_id = str(candidate_finding.get("rule_id") or rule_id)
        title = str(candidate_finding.get("title") or title)
        selector = str(candidate_finding.get("selector") or selector)

    desc = sanitize_text(detail.get("description"))
    if len(urls) > 1:
        affects_str = f"affects {len(urls)} URLs"
        if not desc:
            desc = affects_str
        elif affects_str not in desc:
            desc = f"{desc} ({affects_str})"

    finding_id = repo.add_finding(
        conn,
        fingerprint=fingerprint,
        public_id=public_id,
        occurrence_id=occurrence_id,
        component_id=component_id or None,
        template_id=template_id or None,
        title=title,
        check_result_id=check_result_id,
        scan_check_result_id=scan_check_result_id,
        severity=severity,
        priority=priority,
        impact=raw_impact,
        status=status,
        rule_engine=rule_engine,
        rule_id=rule_id,
        selector=selector,
        dom_snippet=clean_dom,
        expected_condition=expected,
        observed_condition=observed,
        reproduction_steps=repro,
        description=desc,
        recommendation=detail.get("recommendation"),
        wcag_criterion=criterion,
        affected_urls=json.dumps(urls),
        source=source_val,
        cluster_key=c_key,
        occurrence_count=initial_count,
        record_occurrence=False,
    )
    record_finding_occurrences(
        conn,
        finding_id,
        check_result_id=check_result_id,
        scan_check_result_id=scan_check_result_id,
        page_id=page_id,
        page_url=page_url,
        selector=selector,
        html=clean_dom or "",
        detail=detail,
        affected_urls=affected_urls,
    )
    actual_count, actual_urls = observed_occurrence_summary(conn, finding_id)
    actual_priority, actual_severity, _ = evaluate_rule_rubric(
        rule_id,
        page_count=max(1, len(actual_urls)),
    )
    conn.execute(
        "UPDATE findings SET occurrence_count = ?, affected_urls = ?, "
        "priority = ?, severity = ? WHERE id = ?",
        (actual_count, json.dumps(actual_urls), actual_priority, actual_severity, finding_id),
    )
    conn.commit()
    return finding_id


def persist_result(
    conn: sqlite3.Connection | None,
    page_id: int | None,
    *,
    rule_id: str,
    result: str,
    detail: dict[str, Any],
    selector: str = "",
    criterion: str | None = None,
    rule_engine: str = "custom-heuristic",
    dom_snippet: str | None = None,
) -> dict[str, Any]:
    """Validate, persist, and return one standard page check result."""
    norm_result = normalize_status(result)
    output: dict[str, Any] = {
        "rule_id": rule_id,
        "result": norm_result,
        "selector": selector,
        "criterion": criterion,
        "detail": detail,
        "evidence_ids": [],
    }
    if conn is None or page_id is None:
        return output

    focused_screenshot_b64 = detail.get("focus_state_screenshot_b64")
    stored_detail = {
        key: value for key, value in detail.items() if key != "focus_state_screenshot_b64"
    }
    output["detail"] = stored_detail
    check_id = repo.add_check_result(
        conn,
        page_id,
        rule_id,
        str(norm_result),
        confidence=1.0 if norm_result in {"PASS", "FAIL", "NOT_APPLICABLE"} else None,
        detail=json.dumps(stored_detail, sort_keys=True),
        criterion=criterion,
    )
    output["check_result_id"] = check_id

    if norm_result == "FAIL":
        scan_id, page_url, template_id = _get_page_context(conn, page_id)
        finding_id = register_finding(
            conn,
            scan_id=scan_id,
            page_id=page_id,
            check_result_id=check_id,
            rule_id=rule_id,
            selector=selector,
            title=detail.get("title", rule_id),
            detail=detail,
            criterion=criterion,
            rule_engine=rule_engine,
            template_id=template_id,
            dom_snippet=dom_snippet or detail.get("html"),
            page_url=page_url,
        )
        if finding_id > 0:
            evidence_id = repo.add_evidence(
                conn,
                finding_id=finding_id,
                page_id=page_id,
                evidence_type="check_detail",
                content=json.dumps(stored_detail, sort_keys=True),
            )
            output["finding_id"] = finding_id
            output["evidence_ids"] = [evidence_id]
            if focused_screenshot_b64:
                screenshot_id = repo.add_evidence(
                    conn,
                    finding_id=finding_id,
                    page_id=page_id,
                    evidence_type="focused_state_screenshot",
                    content=f"data:image/png;base64,{focused_screenshot_b64}",
                )
                output["evidence_ids"].append(screenshot_id)
            if detail.get("focus_trace"):
                trace_id = repo.add_evidence(
                    conn,
                    finding_id=finding_id,
                    page_id=page_id,
                    evidence_type="focus_trace",
                    content=json.dumps(detail["focus_trace"], indent=2),
                )
                output["evidence_ids"].append(trace_id)
            attach_occurrence_evidence(
                conn,
                finding_id,
                output["evidence_ids"],
                check_result_id=check_id,
            )
            conn.commit()

    return output


def persist_scan_result(
    conn: sqlite3.Connection | None,
    scan_id: int | None,
    *,
    rule_id: str,
    result: str,
    detail: dict[str, Any],
    criterion: str | None = None,
    rule_engine: str = "cross-page",
) -> dict[str, Any]:
    """Persist a scan-level execution record with grouping."""
    raw_page_items = detail.get("page_items") or []
    raw_affected_urls = detail.get("affected_pages")
    if raw_affected_urls is None:
        raw_affected_urls = [
            item.get("url", "") if isinstance(item, dict) else str(item) for item in raw_page_items
        ]
    affected_urls = _unique_sanitized_urls(raw_affected_urls)
    stored_detail = {**detail, "affected_pages": affected_urls}
    if "page_items" in detail:
        from ..url_utils import sanitize_url

        stored_detail["page_items"] = [
            {**item, "url": sanitize_url(item.get("url"))}
            if isinstance(item, dict)
            else {"url": sanitize_url(str(item))}
            for item in raw_page_items
        ]
    norm_result = normalize_status(result)
    output = {
        "rule_id": rule_id,
        "result": norm_result,
        "criterion": criterion,
        "detail": stored_detail,
        "evidence_ids": [],
    }
    if conn is None or scan_id is None:
        return output

    result_id = repo.add_scan_check_result(
        conn,
        scan_id,
        rule_id,
        str(norm_result),
        confidence=1.0 if norm_result in {"PASS", "FAIL", "NOT_APPLICABLE"} else None,
        detail=json.dumps(stored_detail, sort_keys=True),
        criterion=criterion,
    )
    output["scan_check_result_id"] = result_id

    if norm_result in {"FAIL", "NEEDS_REVIEW"}:
        finding_id = register_finding(
            conn,
            scan_id=scan_id,
            page_id=None,
            check_result_id=None,
            scan_check_result_id=result_id,
            rule_id=rule_id,
            selector=detail.get("selector") or ":root",
            title=detail.get("title", rule_id),
            detail=stored_detail,
            criterion=criterion,
            rule_engine=rule_engine,
            status="NEEDS_REVIEW" if norm_result == "NEEDS_REVIEW" else "OPEN",
            affected_urls=affected_urls,
        )
        if finding_id > 0:
            output["finding_id"] = finding_id

            # Cross-page findings (2.4.2, 3.2.6, etc.) must list evidence as page-level items:
            # {url, title or help-link-location}, not element snippets. Never attach 'label'.
            page_items = raw_page_items
            if not page_items and detail.get("affected_pages"):
                page_items = [{"url": u} for u in detail["affected_pages"]]

            for p_item in page_items:
                p_url = p_item.get("url") if isinstance(p_item, dict) else str(p_item)
                page_id = None
                if p_url:
                    row = conn.execute(
                        "SELECT id FROM pages WHERE scan_id = ? AND url = ?",
                        (scan_id, p_url),
                    ).fetchone()
                    if row:
                        page_id = row[0]
                from ..url_utils import sanitize_url

                stored_item = p_item.copy() if isinstance(p_item, dict) else {}
                stored_item["url"] = sanitize_url(p_url)
                ev_content = json.dumps(stored_item)
                ev_id = repo.add_evidence(
                    conn,
                    finding_id=finding_id,
                    page_id=page_id,
                    evidence_type="page_level_item",
                    content=ev_content,
                    file_path=None,
                    sha256=None,
                )
                output["evidence_ids"].append(ev_id)
                attach_occurrence_evidence(
                    conn,
                    finding_id,
                    [ev_id],
                    scan_check_result_id=result_id,
                    page_url=p_url,
                )
            conn.commit()

    return output
