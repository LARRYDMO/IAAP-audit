"""Authoritative WCAG criterion coverage calculation."""

import contextlib
import csv
import json
import re
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from ..checks.pdf_checker import compute_pdf_document_counts
from ..checks.rules import EMITTED_RULE_IDS
from ..db import repo

_STATES = {"PASS", "FAIL", "INCONCLUSIVE", "NEEDS_REVIEW"}
# Empty until measured precision is established on reviewed labels.
AUTOMATED_ALLOWLIST: set[str] = set()


def load_criteria(
    path: str | Path = "config/wcag22_criteria.yaml", *, wcag_level: str = "AA",
) -> list[dict[str, Any]]:
    """Load the selected inventory, retaining A/AA as the default profile."""
    if wcag_level not in {"AA", "AAA"}:
        raise ValueError("wcag_level must be AA or AAA.")
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    meta = data.get("meta", {})
    if meta.get("human_verified") is not False:
        raise ValueError("WCAG criteria inventory must declare meta.human_verified: false.")
    criteria = list(data.get("criteria", []))
    if wcag_level == "AAA":
        aaa_path = Path(path).with_name("wcag22_aaa_criteria.yaml")
        aaa_data = yaml.safe_load(aaa_path.read_text(encoding="utf-8")) or {}
        if aaa_data.get("meta", {}).get("human_verified") is not False:
            raise ValueError("AAA inventory must declare meta.human_verified: false.")
        criteria.extend(aaa_data.get("criteria", []))
        criteria.sort(key=lambda item: tuple(int(n) for n in str(item["id"]).split(".")))
    if len({item.get("id") for item in criteria}) != len(criteria):
        raise ValueError("WCAG criteria inventory contains duplicate IDs.")
    if any(item.get("id") == "4.1.1" for item in criteria):
        raise ValueError("WCAG 4.1.1 is obsolete and must not be in the criteria inventory.")
    for item in criteria:
        if not item.get("source_url", "").startswith("https://www.w3.org/TR/WCAG22/#"):
            raise ValueError(f"Criterion {item.get('id')} must have an official W3C source_url.")
        if "vision_required" not in item:
            item["vision_required"] = False
        for check_id in item.get("checks", []):
            if check_id not in EMITTED_RULE_IDS and not re.fullmatch(r"axe-tag:wcag\d+", check_id):
                raise ValueError(f"Criterion {item.get('id')} has unknown check ID {check_id}.")
    return criteria


def wcag_level_for_scan(conn: sqlite3.Connection, scan_id: int) -> str:
    """Read the selected target; historical scans retain their original AA scope."""
    row = repo.get_scan(conn, scan_id)
    if row is None:
        return "AA"
    try:
        configuration = json.loads(row["config_json"] or "{}")
    except (ValueError, TypeError):
        return "AA"
    return (
        "AAA" if isinstance(configuration, dict) and configuration.get("wcag_level") == "AAA"
        else "AA"
    )


def build_matrix(
    conn: sqlite3.Connection,
    scan_id: int,
    criteria_path: str | Path = "config/wcag22_criteria.yaml",
    page_set: Any | None = None,
    wcag_level: str | None = None,
    *,
    persist: bool = True,
) -> list[dict[str, Any]]:
    """Compute coverage, optionally refreshing the scan cache outside read-only reports."""
    from ..crawler.execution import load_page_execution
    from ..pageset import PageSet

    criteria = load_criteria(
        criteria_path, wcag_level=wcag_level or wcag_level_for_scan(conn, scan_id),
    )

    if page_set is None:
        try:
            page_set = PageSet.from_db(conn, scan_id)
        except Exception:
            page_set = None

    # Load page render qualities to ensure only inspectable pages support PASS outcomes
    try:
        page_rows = conn.execute(
            "SELECT id, url, render_quality, status FROM pages WHERE scan_id = ?",
            (scan_id,),
        ).fetchall()
        p_rq_col = "p.render_quality"
    except sqlite3.OperationalError:
        page_rows = conn.execute(
            "SELECT id, url, 'OK' AS render_quality, 'completed' AS status "
            "FROM pages WHERE scan_id = ?",
            (scan_id,),
        ).fetchall()
        p_rq_col = "'OK' AS render_quality"

    if page_set is not None and page_set.sampled_count > 0:
        total_sampled_pages = page_set.sampled_count
        x_embedded = page_set.opaque_count
        n_comparable = page_set.inspectable_count
        ok_page_ids = {p["id"] for p in page_set.inspectable if isinstance(p, dict) and "id" in p}
    else:
        # Fallback if page_set was not provided
        inspected_rows = [
            r for r in page_rows if str(r["status"] or "").lower() != "skipped_template_cluster"
        ]
        total_sampled_pages = len(inspected_rows) or len(page_rows)
        ok_page_ids = {
            row["id"] for row in inspected_rows if (row["render_quality"] or "OK") == "OK"
        }
        x_embedded = sum(
            1 for row in inspected_rows if row["render_quality"] == "EMBEDDED_DOCUMENT_OPAQUE"
        )
        n_comparable = len(ok_page_ids)

    executions = load_page_execution(conn, scan_id)
    failed_page_ids = {
        page_id
        for page_id, record in executions.items()
        if record.get("page_state") == "FAILED" or record.get("coverage") == "FAILED"
    }
    ok_page_ids -= failed_page_ids
    n_comparable = len(ok_page_ids)

    executed: dict[str, list[sqlite3.Row]] = {}
    query = f"""
        SELECT cr.criterion, cr.rule_id, cr.result, cr.detail, cr.page_id, {p_rq_col}
        FROM check_results cr JOIN pages p ON p.id = cr.page_id
        WHERE p.scan_id = ? AND cr.criterion IS NOT NULL
        UNION ALL
        SELECT scr.criterion, scr.rule_id, scr.result, scr.detail,
               NULL AS page_id, 'OK' AS render_quality
        FROM scan_check_results scr
        WHERE scr.scan_id = ? AND scr.criterion IS NOT NULL
    """
    for row in conn.execute(query, (scan_id, scan_id)).fetchall():
        if row["result"] in _STATES | {"NOT_APPLICABLE", "NOT_TESTED"}:
            executed.setdefault(row["criterion"], []).append(row)
    all_fps_by_criterion: set[str] = set()
    dismissed_findings_by_criterion: set[str] = set()
    findings_by_criterion: dict[str, list[dict[str, Any]]] = {}

    doc_rows = []
    with contextlib.suppress(Exception):
        doc_rows = conn.execute(
            "SELECT * FROM document_audits WHERE scan_id = ?",
            (scan_id,),
        ).fetchall()
    total_docs = len(doc_rows)
    fetched_docs = [
        d
        for d in doc_rows
        if (d["file_size_bytes"] or 0) > 0
        and "could not fetch" not in str(d["raw_details"] or "").lower()
    ]
    failed_fetch_docs = [d for d in doc_rows if d not in fetched_docs]
    n_fetched = compute_pdf_document_counts(fetched_docs)["document_count"]
    m_failed_fetch = len(failed_fetch_docs)

    def parsed_document(document: sqlite3.Row) -> bool:
        try:
            summary = json.loads(document["raw_details"] or "{}").get("summary", {})
        except (ValueError, TypeError, AttributeError):
            return False
        return summary.get("parse_status") not in {"FAILED", "NOT_TESTED"} and (
            summary.get("status") != "NOT_TESTED"
        )

    parsed_docs = [document for document in fetched_docs if parsed_document(document)]
    n_parsed = compute_pdf_document_counts(parsed_docs)["document_count"]

    doc_has_title_fail = any(not d["has_title"] or not d["display_doc_title"] for d in parsed_docs)
    doc_has_lang_fail = any(not d["catalog_lang"] or not d["lang_match"] for d in parsed_docs)
    doc_has_lang_review = any(
        "pdf-embedded-lang-parts" in (d["raw_details"] or "")
        or (d["detected_lang"] in ("hi", "mr") and d["catalog_lang"] == "en")
        or not d["detected_lang"]
        for d in parsed_docs
    )
    doc_has_tag_fail = any(not d["is_tagged"] for d in parsed_docs)
    doc_has_form_fail = any(d["forms_have_tooltips"] == 0 for d in parsed_docs)

    for row in conn.execute(
        """
        SELECT f.wcag_criterion, COALESCE(NULLIF(f.finding_status,''), f.status) AS status,
               f.severity, CASE WHEN f.finding_status IS NULL OR f.finding_status = ''
                               THEN f.triage_verdict ELSE NULL END AS triage_verdict,
               COALESCE(cr.result, scr.result, 'FAIL') AS check_result_state
        FROM findings f
        LEFT JOIN check_results cr ON f.check_result_id = cr.id
        LEFT JOIN pages p ON cr.page_id = p.id
        LEFT JOIN scan_check_results scr ON f.scan_check_result_id = scr.id
        WHERE f.wcag_criterion IS NOT NULL
          AND (p.scan_id = ? OR scr.scan_id = ?)
        """,
        (scan_id, scan_id),
    ).fetchall():
        crit = str(row["wcag_criterion"] or "").strip()
        if crit:
            findings_by_criterion.setdefault(crit, []).append(dict(row))
            status_val = str(row["status"] or "").upper()
            verdict_val = str(row["triage_verdict"] or "").lower()
            if (
                status_val in {"FALSE_POSITIVE", "LIKELY_FALSE_POSITIVE"}
                or verdict_val == "likely_false_positive"
            ):
                dismissed_findings_by_criterion.add(crit)

    for crit, f_list in findings_by_criterion.items():
        open_cnt = sum(
            1
            for f in f_list
            if str(f.get("status") or "").upper()
            not in ("FALSE_POSITIVE", "LIKELY_FALSE_POSITIVE", "AI_ERROR", "RESOLVED")
            and str(f.get("triage_verdict") or "").lower() != "likely_false_positive"
        )
        fp_cnt = sum(
            1
            for f in f_list
            if str(f.get("status") or "").upper() in {"FALSE_POSITIVE", "LIKELY_FALSE_POSITIVE"}
            or str(f.get("triage_verdict") or "").lower() == "likely_false_positive"
        )
        if fp_cnt > 0 and open_cnt == 0:
            all_fps_by_criterion.add(crit)

    matrix: list[dict[str, Any]] = []
    for criterion in criteria:
        criterion_id = criterion["id"]
        rows = executed.get(criterion_id, [])
        configured = set(criterion.get("checks", []))
        rows = [
            row
            for row in rows
            if row["rule_id"] in configured
            or any(
                check_id.startswith("axe-tag:")
                and check_id[8:] in (json.loads(row["detail"] or "{}").get("tags", []))
                for check_id in configured
            )
        ]
        # An error document is not an evaluated website page. Retain the resource
        # in execution accounting, but none of its checks may establish PASS/N/A.
        rows = [row for row in rows if row["page_id"] not in failed_page_ids]
        results = {row["result"] for row in rows}
        check_ids = sorted({row["rule_id"] for row in rows})
        evidence_ids = [
            evidence["id"]
            for evidence in conn.execute(
                """
                SELECT DISTINCT e.id FROM evidence e
                JOIN findings f ON e.finding_id = f.id
                WHERE f.wcag_criterion = ?
                LIMIT 20
                """,
                (criterion_id,),
            ).fetchall()
        ]
        evidence_paths = [
            evidence["file_path"]
            for evidence in conn.execute(
                """
                SELECT DISTINCT e.file_path FROM evidence e
                JOIN findings f ON e.finding_id = f.id
                WHERE f.wcag_criterion = ? AND e.file_path IS NOT NULL
                LIMIT 5
                """,
                (criterion_id,),
            ).fetchall()
        ]
        # Separate capability, execution status, audit outcome, and manual review need
        default_auto = criterion.get("automation", "MANUAL_REVIEW")
        if (
            default_auto == "AUTOMATED"
            and not criterion.get("vision_required")
            and criterion_id in AUTOMATED_ALLOWLIST
        ):
            capability = "AUTOMATED"
        elif default_auto == "MANUAL_REVIEW" and not configured:
            capability = "MANUAL"
        else:
            capability = "PARTIAL"

        # Evaluate inspectable page execution coverage per aggregation rule
        has_scan_level_check = any(row["page_id"] is None for row in rows)
        ok_pages_executed = {
            row["page_id"]
            for row in rows
            if row["page_id"] in ok_page_ids and row["result"] != "NOT_TESTED"
        }
        if has_scan_level_check and any(
            row["page_id"] is None and row["result"] != "NOT_TESTED" for row in rows
        ):
            n_ok = n_comparable
        else:
            n_ok = len(ok_pages_executed)

        # Keep the machine-readable count numeric, while exposing document coverage separately.
        doc_eval_criteria = {"1.1.1", "1.3.1", "2.4.2", "3.1.1", "3.1.2", "4.1.2"}
        pages_executed = n_ok + n_parsed if criterion_id in doc_eval_criteria else n_ok
        pages_executed_display = (
            f"{n_ok} pages + {n_parsed} parsed documents"
            if criterion_id in doc_eval_criteria and n_parsed
            else str(pages_executed)
        )

        # Inspect active findings mapped to this criterion
        active_f = [
            f
            for f in findings_by_criterion.get(criterion_id, [])
            if str(f.get("status") or "").upper()
            not in ("FALSE_POSITIVE", "LIKELY_FALSE_POSITIVE", "AI_ERROR", "RESOLVED")
            and str(f.get("triage_verdict") or "").lower() != "likely_false_positive"
        ]
        has_review_finding = any(
            str(f.get("status") or "").upper() in ("REVIEW", "NEEDS_REVIEW", "INCONCLUSIVE")
            or str(f.get("check_result_state") or "").upper() in ("NEEDS_REVIEW", "INCONCLUSIVE")
            for f in active_f
        )
        has_fail_finding = any(
            (
                str(f.get("status") or "").upper() in ("OPEN", "FAIL")
                or str(f.get("check_result_state") or "").upper() == "FAIL"
            )
            and str(f.get("status") or "").upper() not in ("REVIEW", "NEEDS_REVIEW", "INCONCLUSIVE")
            for f in active_f
        )
        has_fail_check_result = "FAIL" in results and (criterion_id not in all_fps_by_criterion)
        has_review_check_result = "NEEDS_REVIEW" in results or "INCONCLUSIVE" in results

        # Document evaluation roll-up for 2.4.2, 3.1.1, 3.1.2, 1.3.1, 4.1.2
        if n_parsed > 0:
            if (
                (criterion_id == "2.4.2" and doc_has_title_fail)
                or (criterion_id == "3.1.1" and doc_has_lang_fail)
                or (criterion_id == "1.3.1" and doc_has_tag_fail)
                or (criterion_id == "4.1.2" and doc_has_form_fail)
            ):
                has_fail_finding = True
            elif criterion_id == "3.1.2" and doc_has_lang_review:
                has_review_finding = True

        # Enforce Worst-Of Aggregation
        # 1. Any FAIL finding or FAIL check_result -> FAIL
        if has_fail_finding or has_fail_check_result:
            audit_outcome = "FAIL"
            execution_status = "EXECUTED"
            manual_review_needed = "YES"
            status = "TESTED_PARTIAL"

        # 2. Any REVIEW finding, review check_result, or AI-dismissed finding -> NEEDS_REVIEW
        elif (
            (
                has_review_finding
                or has_review_check_result
                or criterion_id in all_fps_by_criterion
                or criterion_id in dismissed_findings_by_criterion
            )
            or criterion_id == "1.4.1"
            and rows
        ):
            audit_outcome = "NEEDS_REVIEW"
            execution_status = "EXECUTED"
            manual_review_needed = "YES"
            status = "TESTED_PARTIAL"

        # 3. Cross-page criteria require >= 2 inspected comparable pages
        elif criterion_id in {"3.2.3", "3.2.4", "3.2.6", "2.4.5"} and n_comparable < 2:
            audit_outcome = "NOT_TESTED"
            execution_status = "NOT_EXECUTED"
            manual_review_needed = "YES"
            status = "NEEDS_MANUAL_REVIEW"

        # 4. 3.3.1 & 3.3.3: PASS only if an error state was actually triggered and observed
        elif criterion_id in {"3.3.1", "3.3.3"}:
            error_triggered = any(
                bool(json.loads(r["detail"] or "{}").get("error_state_triggered"))
                or bool(json.loads(r["detail"] or "{}").get("error_observed"))
                for r in rows
            )
            has_form_controls = any(
                (json.loads(r["detail"] or "{}").get("controlCount", 0) > 0)
                or (json.loads(r["detail"] or "{}").get("form_controls_count", 0) > 0)
                or (json.loads(r["detail"] or "{}").get("inputCount", 0) > 0)
                or (json.loads(r["detail"] or "{}").get("formCount", 0) > 0)
                for r in rows
            )
            if error_triggered and "PASS" in results and pages_executed >= 1:
                audit_outcome = "PASS"
                execution_status = "EXECUTED"
                manual_review_needed = "OPTIONAL" if capability == "AUTOMATED" else "YES"
                status = "TESTED_PARTIAL"
            elif not has_form_controls and all(
                r["result"] == "NOT_APPLICABLE" for r in rows if r["result"] != "NOT_TESTED"
            ):
                audit_outcome = "NOT_APPLICABLE"
                execution_status = "EXECUTED"
                manual_review_needed = "NO"
                status = "TESTED_PARTIAL"
            else:
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"

        # 5. 1.3.1 can NEVER be N/A on an inspected page with content
        elif criterion_id == "1.3.1":
            if "PASS" in results and pages_executed >= 1:
                audit_outcome = "PASS"
                execution_status = "EXECUTED"
                manual_review_needed = "OPTIONAL" if capability == "AUTOMATED" else "YES"
                status = "TESTED_PARTIAL"
            else:
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED" if pages_executed == 0 else "EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"

        # 6. 3.3.2 is N/A ONLY IF no form controls were found
        elif criterion_id == "3.3.2":
            has_form_controls = any(
                r["result"] in ("PASS", "FAIL", "NEEDS_REVIEW")
                or (json.loads(r["detail"] or "{}").get("controlCount", 0) > 0)
                or (json.loads(r["detail"] or "{}").get("form_controls_count", 0) > 0)
                or (json.loads(r["detail"] or "{}").get("inputCount", 0) > 0)
                for r in rows
            )
            if has_form_controls and "PASS" in results and pages_executed >= 1:
                audit_outcome = "PASS"
                execution_status = "EXECUTED"
                manual_review_needed = "OPTIONAL" if capability == "AUTOMATED" else "YES"
                status = "TESTED_PARTIAL"
            elif not has_form_controls:
                audit_outcome = "NOT_APPLICABLE"
                execution_status = "EXECUTED"
                manual_review_needed = "NO"
                status = "TESTED_PARTIAL"
            else:
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"

        # 7. PASS if checks executed and passed on at least 1 ok page
        elif "PASS" in results and pages_executed >= 1:
            audit_outcome = "PASS"
            execution_status = "EXECUTED"
            manual_review_needed = "OPTIONAL" if capability == "AUTOMATED" else "YES"
            status = (
                "TESTED_AUTOMATED"
                if (capability == "AUTOMATED" and criterion_id in AUTOMATED_ALLOWLIST)
                else "TESTED_PARTIAL"
            )

        # 8. NOT_APPLICABLE if purely inapplicable checks
        elif "NOT_APPLICABLE" in results and not (results - {"NOT_APPLICABLE"}):
            has_proof = any(
                bool(json.loads(r["detail"] or "{}").get("selectors_checked"))
                or bool(json.loads(r["detail"] or "{}").get("proof"))
                for r in rows
            )
            if pages_executed >= 1 or has_proof:
                audit_outcome = "NOT_APPLICABLE"
                execution_status = "EXECUTED"
                manual_review_needed = "NO"
                status = "TESTED_PARTIAL"
            else:
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"

        # 9. Otherwise NOT_TESTED
        else:
            execution_status = "NOT_EXECUTED" if not rows else "EXECUTED"
            audit_outcome = "NOT_TESTED"
            manual_review_needed = "YES"
            status = "NEEDS_MANUAL_REVIEW"

        # Invariant Guard 1: Outcome can NEVER be PASS or N/A if findings/review items exist
        if audit_outcome in ("PASS", "NOT_APPLICABLE", "N/A"):
            if has_fail_finding or has_fail_check_result:
                audit_outcome = "FAIL"
                execution_status = "EXECUTED"
                manual_review_needed = "YES"
                status = "TESTED_PARTIAL"
            elif (
                has_review_finding
                or has_review_check_result
                or criterion_id in all_fps_by_criterion
                or criterion_id in dismissed_findings_by_criterion
            ):
                audit_outcome = "NEEDS_REVIEW"
                execution_status = "EXECUTED"
                manual_review_needed = "YES"
                status = "TESTED_PARTIAL"

        # Invariant Guard 2: outcome PASS requires pages_executed >= 1 and evidence for the check.
        # pages_executed == 0 yields NOT_TESTED.
        if audit_outcome == "PASS":
            if pages_executed < 1 or ("PASS" not in results and total_docs == 0):
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"
                notes = "No automated checks executed with passing evidence on inspected pages."

        # Invariant Guard 3: N/A requires recorded selectors proving absence or pages >= 1
        elif audit_outcome in ("NOT_APPLICABLE", "N/A"):
            has_proof = any(
                bool(json.loads(r["detail"] or "{}").get("selectors_checked"))
                or bool(json.loads(r["detail"] or "{}").get("proof"))
                for r in rows
            )
            if pages_executed == 0 and not has_proof:
                audit_outcome = "NOT_TESTED"
                execution_status = "NOT_EXECUTED"
                manual_review_needed = "YES"
                status = "NEEDS_MANUAL_REVIEW"
                notes = (
                    "Feature absence could not be proved with recorded selectors; "
                    "manual verification required."
                )

        # State sample coverage and embedded uninspectable document notices
        doc_eval_criteria = {"1.3.1", "2.4.2", "3.1.1", "3.1.2"}
        if total_docs > 0:
            if criterion_id in doc_eval_criteria:
                doc_note_part = f"documents: {n_fetched} fetched, {m_failed_fetch} failed"
                if total_sampled_pages > 0:
                    sample_note = (
                        f"evaluated on {n_ok} of {total_sampled_pages} pages ({doc_note_part})."
                    )
                else:
                    sample_note = f"{doc_note_part}."
            else:
                sample_note = (
                    f"evaluated on {n_ok} of {total_sampled_pages} pages and "
                    f"{n_fetched} PDF document(s)."
                    if total_sampled_pages > 0
                    else f"evaluated on {n_fetched} PDF document(s)."
                )
        else:
            sample_note = (
                f"evaluated on {n_ok} of {total_sampled_pages} pages."
                if total_sampled_pages > 0
                else ""
            )
        if x_embedded > 0 and total_sampled_pages > 0:
            sample_note += (
                f" {x_embedded} of {total_sampled_pages} sampled pages were embedded documents "
                "that could not be inspected."
            )

        # Construct short, complete notes without repeated boilerplate
        if criterion_id in {"3.2.3", "3.2.4", "3.2.6", "2.4.5"} and n_comparable < 2:
            notes = (
                f"Cross-page evaluation requires at least 2 inspected comparable pages; "
                f"{n_comparable} page(s) inspected."
            )
        elif audit_outcome == "FAIL":
            notes = "Automated checks detected accessibility violations."
        elif audit_outcome == "NEEDS_REVIEW":
            if criterion_id == "3.1.2" and total_docs > 0 and doc_has_lang_review:
                notes = (
                    "Embedded Hindi/Marathi documents identified on English host pages; "
                    "requires human review of language switching (SC 3.1.2)."
                )
            elif criterion_id in all_fps_by_criterion:
                notes = (
                    "Dismissed findings do not settle the criterion; "
                    "other findings or required manual checks remain unresolved, "
                    "so expert verification is still required."
                )
            elif criterion_id in dismissed_findings_by_criterion:
                notes = "Finding dismissed by AI triage; expert auditor verification required."
            elif criterion_id == "1.4.4" and (has_review_check_result or has_review_finding):
                notes = "Embedded viewer controls require review for zoom and resize conformance."
            else:
                notes = "Automated signals captured; expert auditor verification required."
        elif audit_outcome == "PASS":
            if capability == "AUTOMATED" and criterion_id in AUTOMATED_ALLOWLIST:
                notes = "Automated checks executed and satisfied all configured rules."
            elif criterion_id == "1.3.1":
                notes = "Content structure and semantic relationships programmatically exposed."
            elif criterion_id == "3.3.2":
                notes = "Form controls and labels are programmatically associated."
            else:
                notes = "Automated checks passed all configured rules."
        elif audit_outcome == "NOT_APPLICABLE":
            if criterion_id in {"3.3.1", "3.3.2", "3.3.3"}:
                notes = (
                    "No form controls found on inspected pages "
                    "(checked input, select, textarea, [role=textbox], [role=combobox])."
                )
            elif criterion_id == "2.5.7":
                notes = (
                    "No draggable elements found on inspected pages "
                    "(checked [draggable=true], [role=slider], input[type=range], .draggable)."
                )
            elif criterion_id == "3.3.8":
                notes = (
                    "No login or authentication inputs found on inspected pages "
                    "(checked input[type=password], [autocomplete*=password], "
                    "[autocomplete=username])."
                )
            elif criterion_id == "4.1.3":
                notes = (
                    "No status messages or live regions found on inspected pages "
                    "(checked [role=status], [role=alert], [aria-live], output)."
                )
            elif criterion_id == "3.3.7":
                notes = (
                    "No multi-step forms found on inspected pages "
                    "(checked form, [role=form], .step, .wizard)."
                )
            elif criterion_id == "2.1.4":
                notes = (
                    "No single-character key handlers detected on inspected pages "
                    "(checked [accesskey], [data-key-shortcut], [data-hotkey])."
                )
            elif criterion_id == "2.5.4":
                notes = (
                    "No devicemotion or orientation listeners detected on inspected pages "
                    "(checked DeviceMotionEvent, DeviceOrientationEvent)."
                )
            elif criterion_id == "1.3.5":
                notes = (
                    "No personal-data inputs found on inspected pages "
                    "(checked input[autocomplete*=name/email/tel/address], input[type=email/tel])."
                )
            else:
                row_proof = next(
                    (
                        json.loads(r["detail"] or "{}").get("proof")
                        for r in rows
                        if r["detail"] and json.loads(r["detail"] or "{}").get("proof")
                    ),
                    None,
                )
                row_selectors = next(
                    (
                        json.loads(r["detail"] or "{}").get("selectors_checked")
                        for r in rows
                        if r["detail"] and json.loads(r["detail"] or "{}").get("selectors_checked")
                    ),
                    None,
                )
                if row_proof and row_selectors:
                    sel_display = ", ".join(row_selectors[:4])
                    notes = f"{row_proof.capitalize()} (checked {sel_display})."
                elif row_proof:
                    notes = f"{row_proof.capitalize()} on inspected pages."
                else:
                    notes = "Feature or content type not present on inspected pages."
        else:
            notes = "No automated check executed for this criterion on sampled pages."

        doc_eval_criteria = {"1.3.1", "2.4.2", "3.1.1", "3.1.2"}
        if criterion_id in doc_eval_criteria and total_docs > 0:
            doc_str = f"documents: {n_fetched} fetched, {m_failed_fetch} failed"
            if doc_str not in notes:
                notes = f"{notes} ({doc_str})" if notes else f"{doc_str}."

        matrix.append(
            {
                "criterion": criterion_id,
                "title": criterion["title"],
                "level": criterion["level"],
                "principle": criterion["principle"],
                "capability": capability,
                "implemented": bool(configured),
                "capability_limitations": (
                    "Automated checks cover selected signals; manual review remains required."
                    if capability == "PARTIAL"
                    else "No implemented automated test; manual assessment required."
                    if capability == "MANUAL"
                    else "Validated automated scope only."
                ),
                "execution_status": execution_status,
                "audit_outcome": audit_outcome,
                "outcome": audit_outcome,
                "pages_checked": n_ok,
                "pages_flagged": len(
                    {
                        row["page_id"]
                        for row in rows
                        if row["page_id"] in ok_page_ids
                        and row["result"] in {"FAIL", "NEEDS_REVIEW", "INCONCLUSIVE"}
                    }
                ),
                "pages_executed": pages_executed,
                "pages_executed_display": pages_executed_display,
                "manual_review_needed": manual_review_needed,
                "manual_review": "NO"
                if audit_outcome == "NOT_APPLICABLE"
                else "RECOMMENDED"
                if audit_outcome == "PASS"
                else "REQUIRED",
                "default_automation": default_auto,
                "status": status,
                "check_ids": check_ids,
                "evidence_ids": evidence_ids,
                "evidence_paths": evidence_paths,
                "manual_steps": criterion.get("steps", []),
                "notes": notes,
                "sample_note": sample_note,
            }
        )
    if persist:
        repo.replace_criterion_coverage(conn, scan_id, matrix)
    return matrix


def matrix_counts(matrix: list[dict[str, Any]]) -> dict[str, int]:
    """Return raw counts for the three coverage states."""
    return {
        state: sum(item["status"] == state for item in matrix)
        for state in ("TESTED_AUTOMATED", "TESTED_PARTIAL", "NEEDS_MANUAL_REVIEW")
    }


def export_matrix_csv(matrix: list[dict[str, Any]], output_path: str | Path) -> Path:
    """Export the matrix as a portable CSV file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "criterion",
        "title",
        "level",
        "principle",
        "pages_executed",
        "status",
        "audit_outcome",
        "check_ids",
        "notes",
    ]
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in matrix:
            writer.writerow(
                {
                    field: json.dumps(row[field]) if isinstance(row[field], list) else row[field]
                    for field in fields
                }
            )
    return path
