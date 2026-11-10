"""Read-only QA for one isolated AI-enabled scan; never calls the website or model."""

import csv
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
RUN_DIR = Path(__file__).resolve().parents[1]
PROJECT = RUN_DIR.parents[1]
BASELINE = PROJECT / "output" / "live-test-neo-2026-11-09"
sys.path.insert(0, str(PROJECT / "src"))

from a11y_audit.ai.schemas import (  # noqa: E402
    AIDecision,
    DecorativeVsContentDecision,
    ImageAnalysisVerdict,
    KeyboardToolBugAssessment,
    ManualReviewDraft,
    TriageResult,
    ValidatedFixSuggestion,
)

RESULTS = []
COUNTS = {}
BUGS = []
OBSERVATIONS = []
SCHEMAS = {
    "triage_finding": TriageResult,
    "classify_image_purpose": ImageAnalysisVerdict,
    "classify_decorative": DecorativeVsContentDecision,
    "keyboard_tool_bug": KeyboardToolBugAssessment,
    "draft_manual_review": ManualReviewDraft,
    "propose_fix": ValidatedFixSuggestion,
}


def record(name, status, details=None, reproduction=None):
    item = {"check": name, "status": status, "details": details}
    if reproduction:
        item["reproduction"] = reproduction
    RESULTS.append(item)
    if status == "FAIL":
        BUGS.append(item.copy())


def check(name, condition, details=None, reproduction=None):
    record(name, "PASS" if condition else "FAIL", details, reproduction)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def decode(text):
    try:
        return json.loads(text or "null")
    except (ValueError, TypeError):
        return None


def compare_baseline(report, profile, issue):
    prior = read_json(BASELINE / "report.json")
    prior_profile = read_json(BASELINE / "performance_profile.json") or {}
    prior_issue = read_json(BASELINE / "logs" / "scan_1" / "issues_and_fixes.json")
    if not prior:
        return {"status": "NOT_TESTED", "reason": "Deterministic baseline report not available."}
    return {
        "interpretation": "Descriptive comparison, not an accuracy score; timing, sampling, and DOM can change.",
        "baseline": {
            "total_seconds": prior_profile.get("total_seconds"),
            "pages": len(prior.get("pages", [])), "grouped_findings": len(prior.get("findings", [])),
            "raw_findings": prior_issue.get("finding_count") if prior_issue else None,
            "criterion_outcomes": prior.get("outcome_counts"),
        },
        "ai_run": {
            "total_seconds": profile.get("total_seconds"),
            "pages": len(report.get("pages", [])), "grouped_findings": len(report.get("findings", [])),
            "raw_findings": issue.get("finding_count") if issue else None,
            "criterion_outcomes": report.get("outcome_counts"),
        },
    }


def validate():
    database = RUN_DIR / "audit.db"
    if not database.exists():
        record("scan_ready", "NOT_TESTED", "The isolated AI database has not been produced.")
        return
    conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        scan = conn.execute("SELECT * FROM scans ORDER BY id DESC LIMIT 1").fetchone()
        if scan is None or scan["status"] != "completed":
            record("scan_ready", "NOT_TESTED", {"database_status": scan["status"] if scan else "missing"})
            return
        scan_id = scan["id"]
        record("scan_ready", "PASS", {"scan_id": scan_id, "database_status": scan["status"]})
        report = read_json(RUN_DIR / "report.json")
        profile = read_json(RUN_DIR / "performance_profile.json")
        issue = read_json(RUN_DIR / "logs" / f"scan_{scan_id}" / "issues_and_fixes.json")
        if not all(isinstance(value, dict) for value in (report, profile, issue)):
            record("ai_exports_ready", "FAIL", "Report/profile/issue JSON is missing or malformed.")
            return
        record("ai_exports_ready", "PASS")
        config = decode(scan["config_json"]) or {}
        threshold = config.get("confidence_threshold", 0.85)
        evaluation_mode = config.get("evaluation_mode", False)
        rows = conn.execute("SELECT * FROM ai_runs WHERE scan_id=? ORDER BY id", (scan_id,)).fetchall()
        page_checks = conn.execute(
            "SELECT cr.* FROM check_results cr JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=?",
            (scan_id,),
        ).fetchall()
        scan_checks = conn.execute("SELECT * FROM scan_check_results WHERE scan_id=?", (scan_id,)).fetchall()
        findings = conn.execute(
            "SELECT f.*, cr.detail AS check_detail_json, p.url AS page_url "
            "FROM findings f LEFT JOIN check_results cr ON cr.id=f.check_result_id "
            "LEFT JOIN pages p ON p.id=cr.page_id LEFT JOIN scan_check_results scr "
            "ON scr.id=f.scan_check_result_id WHERE p.scan_id=? OR scr.scan_id=?", (scan_id, scan_id)
        ).fetchall()
        schema_valid = []
        schema_invalid = []
        schema_unknown = []
        fallback_rows = []
        parsed_by_id = {}
        confidence_violations = []
        rejected_evidence_decisive = []
        model_triage_reasons = set()
        for row in rows:
            parsed = decode(row["parsed_decision"])
            parsed_by_id[row["id"]] = parsed
            schema = AIDecision if isinstance(parsed, dict) and "decision" in parsed else SCHEMAS.get(row["analyzer"])
            if schema is None:
                schema_unknown.append(row["id"])
                continue
            try:
                schema.model_validate(parsed)
                schema_valid.append(row["id"])
            except Exception:
                schema_invalid.append(row["id"])
                continue
            if isinstance(parsed, dict):
                reason = str(parsed.get("reason") or "").lower()
                if row["analyzer"] == "triage_finding":
                    model_triage_reasons.add(parsed.get("reason"))
                if any(term in reason for term in ("call failed", "after retry", "ai_error:", "timed out", "timeout")):
                    fallback_rows.append(row["id"])
            if schema is AIDecision:
                decisive = row["final_state"] in {"PASS", "FAIL", "NOT_APPLICABLE"}
                if decisive and (row["confidence"] is None or row["confidence"] < threshold):
                    confidence_violations.append(row["id"])
                if decisive and row["evidence_rejected"]:
                    rejected_evidence_decisive.append(row["id"])
        schema_valid_fresh = [row["id"] for row in rows if row["id"] in schema_valid
                              and not row["cache_hit"] and row["id"] not in fallback_rows]
        COUNTS.update({
            "scan_id": scan_id, "confidence_threshold": threshold, "evaluation_mode": evaluation_mode,
            "configured_text_model": config.get("model"),
            "configured_vision_model": config.get("vision_model"),
            "ai_run_records": len(rows), "ai_run_analyzers": dict(Counter(row["analyzer"] for row in rows)),
            "models": sorted({row["model_name"] for row in rows if row["model_name"]}),
            "ai_final_states": dict(Counter(row["final_state"] for row in rows)),
            "schema_valid_records": len(schema_valid), "schema_invalid_record_ids": schema_invalid,
            "schema_unmapped_record_ids": schema_unknown, "schema_valid_fallback_record_ids": fallback_rows,
            "schema_valid_fresh_records": len(schema_valid_fresh),
            "malformed_flags": sum(row["malformed"] for row in rows),
            "retried_records": sum(row["retried"] for row in rows),
            "low_confidence_flags": sum(row["low_confidence"] for row in rows),
            "evidence_rejected_flags": sum(row["evidence_rejected"] for row in rows),
            "cache_hit_records": sum(row["cache_hit"] for row in rows),
            "page_check_outcomes": dict(Counter(row["result"] for row in page_checks)),
            "scan_check_outcomes": dict(Counter(row["result"] for row in scan_checks)),
            "raw_findings": len(findings), "grouped_report_findings": len(report.get("findings", [])),
        })
        if rows:
            check("persisted_ai_decisions_validate_against_expected_schemas", not schema_invalid,
                  {"valid": len(schema_valid), "invalid_record_ids": schema_invalid,
                   "unmapped_record_ids": schema_unknown}, "Validate ai_runs.parsed_decision using the task's Pydantic schema.")
        else:
            record("persisted_ai_decisions_validate_against_expected_schemas", "NOT_TESTED",
                   "No AI decision/reply records were persisted; schema success is not inferred from an empty table.")
        if schema_unknown:
            record("all_ai_task_schemas_identified", "NOT_TESTED", {"unmapped_record_ids": schema_unknown})
        contextual_records = [row for row in rows if isinstance(parsed_by_id.get(row["id"]), dict)
                              and "decision" in parsed_by_id[row["id"]]]
        for name, violations in (("contextual_confidence_gate", confidence_violations),
                                 ("rejected_evidence_is_not_decisive", rejected_evidence_decisive)):
            if contextual_records:
                check(name, not violations, {"threshold": threshold, "unsupported_decisive_run_ids": violations})
            else:
                record(name, "NOT_TESTED", "No stored contextual AIDecision outcomes are available to assess this gate.")
        unsupported_dismissals = [row["id"] for row in findings
                                  if row["status"] == "LIKELY_FALSE_POSITIVE"
                                  and row["triage_reason"] in model_triage_reasons
                                  and (row["triage_confidence"] is None or row["triage_confidence"] < threshold)]
        if model_triage_reasons:
            check("model_triage_dismissals_meet_confidence_gate", not unsupported_dismissals,
                  {"unsupported_finding_ids": unsupported_dismissals})
        else:
            record("model_triage_dismissals_meet_confidence_gate", "NOT_TESTED",
                   "No schema-validated model triage replies were stored.")
        unsupported_images = []
        failed_crops = []
        for row in page_checks:
            detail = decode(row["detail"])
            if not isinstance(detail, dict):
                continue
            if detail.get("is_ai_draft") or detail.get("label") == "AI-suggested":
                if row["result"] in {"PASS", "FAIL", "NOT_APPLICABLE"} and (
                    detail.get("requires_human_accept") or detail.get("pixels_captured") is False
                    or row["confidence"] is None or row["confidence"] < threshold
                ):
                    unsupported_images.append(row["id"])
            if row["rule_id"] == "images-of-text" and detail.get("pixels_captured") is False:
                failed_crops.append(row["id"])
                if row["result"] not in {"NEEDS_REVIEW", "INCONCLUSIVE", "AI_ERROR", "ERROR"}:
                    unsupported_images.append(row["id"])
        check("advisory_image_or_failed_capture_is_not_unsupported_pass", not unsupported_images,
              {"unsupported_check_ids": sorted(set(unsupported_images)), "failed_image_crop_check_ids": failed_crops})
        raw_output_ids = [row["id"] for row in rows if row["raw_model_output"]]
        check("raw_model_output_retention_respects_evaluation_mode", evaluation_mode or not raw_output_ids,
              {"evaluation_mode": evaluation_mode, "records_retaining_raw_output": len(raw_output_ids)},
              "Inspect ai_runs.raw_model_output presence when scans.config_json evaluation_mode is false; do not print content.")

        menu_rows = [row for row in findings if row["public_id"] == "A11Y-a87298cfbd"
                     or row["selector"] == "#menu"]
        menu_observations = []
        if menu_rows:
            from a11y_audit.evidence.packet import finding_to_evidence_packet

            for row in menu_rows:
                detail = decode(row["check_detail_json"]) or {}
                packet_input = dict(row)
                packet_input["detail"] = row["check_detail_json"]
                packet = finding_to_evidence_packet(packet_input)
                report_items = [item for item in report.get("findings", [])
                                if item.get("public_id") == row["public_id"]
                                or row["public_id"] in (item.get("related_finding_ids") or [])]
                source_name = detail.get("parent_accessible_name")
                packet_names = [packet.computed.accessible_name, packet.computed.parent_link_button_name]
                names_preserved = source_name in packet_names if source_name else False
                reason = str(row["triage_reason"] or "").lower()
                menu_observations.append({
                    "finding_id": row["public_id"], "selector": row["selector"],
                    "source_parent_accessible_name": source_name,
                    "packet_accessible_name": packet.computed.accessible_name,
                    "packet_parent_link_button_name": packet.computed.parent_link_button_name,
                    "packet_source": "stored_live_packet" if isinstance(detail.get("evidence_packet"), dict)
                                     else "post_run_reconstruction",
                    "packet_name_preserved": names_preserved,
                    "packet_has_image_crop": bool(packet.screenshot_crop_b64),
                    "finding_status": row["status"], "triage_verdict": row["triage_verdict"],
                    "triage_confidence": row["triage_confidence"],
                    "triage_reason_markers": [term for term in
                        ("ai_error", "evidence_incomplete", "vision", "screenshot_crop_b64", "missing")
                        if term in reason],
                    "report_occurrences": [{"priority": item.get("priority"), "severity": item.get("severity"),
                                            "status": item.get("status")} for item in report_items],
                })
            COUNTS["prior_named_menu_control_trace"] = menu_observations
            check("known_menu_accessible_name_preserved_in_packet", all(
                item["packet_name_preserved"] for item in menu_observations
            ), menu_observations,
                  "Compare the menu check detail parent_accessible_name with its saved/reconstructed EvidencePacket computed names.")
            active_menu = any(item["report_occurrences"] for item in menu_observations)
            corrected = all(item["finding_status"] == "LIKELY_FALSE_POSITIVE" for item in menu_observations)
            check("known_named_menu_false_positive_corrected_by_ai", corrected and not active_menu,
                  {"removed_from_active_report": not active_menu,
                   "finding_statuses": [item["finding_status"] for item in menu_observations],
                   "triage_reason_markers": [item["triage_reason_markers"] for item in menu_observations]},
                  "Track baseline finding A11Y-a87298cfbd/#menu through ai-run DB triage and active report findings; "
                  "its source control is named Open navigation menu.")
        else:
            record("prior_named_menu_control_trace", "NOT_TESTED",
                   "The baseline menu finding was not present; absence alone does not prove an AI correction.")

        focus_rows = [row for row in findings if row["rule_id"] == "focus-visible"]
        focus_details = []
        for row in focus_rows:
            matching_check = next((item for item in page_checks if item["id"] == row["check_result_id"]), None)
            report_present = any(item.get("public_id") == row["public_id"] for item in report.get("findings", []))
            queue_present = any(row["public_id"] in json.dumps(item)
                                for item in report.get("manual_review_queue", []))
            detail = decode(row["check_detail_json"]) or {}
            focus_details.append({
                "finding_id": row["public_id"], "finding_status": row["status"],
                "representative_check_id": row["check_result_id"],
                "representative_check_result": matching_check["result"] if matching_check else None,
                "retained_deterministic_detail_title": detail.get("title"),
                "active_report_present": report_present, "manual_review_queue_present": queue_present,
            })
        if focus_details:
            focus_outcomes = dict(Counter(row["result"] for row in page_checks if row["rule_id"] == "focus-visible"))
            focus_criterion = next((row.get("audit_outcome") for row in report.get("coverage_matrix", [])
                                    if row.get("criterion") == "2.4.7"), None)
            lost = [item for item in focus_details if item["representative_check_result"] == "AI_ERROR"
                    and not item["active_report_present"] and not item["manual_review_queue_present"]]
            check("deterministic_focus_failure_remains_actionable_after_ai_failure", not lost,
                  {"representative_findings": focus_details, "all_focus_visible_check_outcomes": focus_outcomes,
                   "criterion_2_4_7_outcome": focus_criterion,
                   "assessment": "This checks loss of the actionable grouped finding/queue and mutation of its "
                                 "representative result. Other page FAIL results and criterion FAIL may remain."},
                  "Compare baseline and AI-run finding A11Y-2060dbc29d, its representative check_result, "
                  "retained Missing visible focus indicator detail, and report/manual-review inclusion.")

        metrics = report.get("ai_metrics", {})
        keys = {
            "inference_attempts": "ai_requests_sent", "successful_responses": "ai_successful_responses",
            "retried_requests": "ai_retries", "cache_lookups": "ai_cache_lookups",
            "cache_hits": "ai_cache_hits", "cache_misses": "ai_cache_misses",
        }
        counters = {key: {"report": metrics.get(key), "profile": profile.get(profile_key)}
                    for key, profile_key in keys.items()}
        mismatches = [key for key, value in counters.items() if value["profile"] is not None
                      and value["report"] != value["profile"]]
        check("report_ai_counters_match_final_profile", not mismatches,
              {"counter_pairs": counters, "mismatches": mismatches})
        attempts = profile.get("ai_requests_sent", profile.get("ai_call_count", 0)) or 0
        successes = profile.get("ai_successful_responses", 0) or 0
        failures = profile.get("ai_failures", 0) or 0
        timeouts = profile.get("ai_timeouts", 0) or 0
        COUNTS["provider_telemetry"] = {
            "attempts": attempts, "successful_responses": successes, "failed_tasks": failures,
            "timeout_attempts": timeouts, "retries": profile.get("ai_retries"),
            "report_ai_errors": metrics.get("ai_errors"), "report_ai_enabled": report.get("ai_enabled"),
        }
        check("successful_responses_do_not_exceed_attempts", 0 <= successes <= attempts,
              {"successes": successes, "attempts": attempts})
        if attempts:
            check("ai_enabled_disclosure_matches_actual_requests", report.get("ai_enabled") is True,
                  {"attempts": attempts, "report_ai_enabled": report.get("ai_enabled")})
            check("contextual_or_vision_ai_persisted_a_valid_model_reply", successes > 0 and bool(schema_valid_fresh),
                  {"successful_response_counter": successes, "fresh_schema_valid_records": len(schema_valid_fresh),
                   "attempts": attempts, "timeouts": timeouts, "failed_tasks": failures})
        else:
            record("contextual_or_vision_ai_persisted_a_valid_model_reply", "NOT_TESTED", "No provider request was recorded.")
        check("ai_failures_are_disclosed_in_report", not failures or metrics.get("ai_errors", 0) >= failures,
              {"profile_failed_tasks": failures, "report_ai_errors": metrics.get("ai_errors")},
              "Compare performance_profile.ai_failures with report.ai_metrics.ai_errors and visible review/error disclosure.")
        check("issue_inventory_is_complete_and_preview_only", issue.get("finding_count") == len(findings)
              == len(issue.get("findings", [])) and all(
                  item.get("application_status") == "not_applied_to_source"
                  and item.get("browser_preview", {}).get("scope") == "temporary_browser_preview"
                  for item in issue.get("findings", [])
              ), {"database_findings": len(findings), "issue_findings": issue.get("finding_count")})
        csv_path = RUN_DIR / "logs" / f"scan_{scan_id}" / "issues_and_fixes.csv"
        if csv_path.exists():
            with csv_path.open(encoding="utf-8", newline="") as handle:
                csv_rows = list(csv.DictReader(handle))
            check("issue_csv_matches_raw_inventory", sum(row["record_type"] == "finding" for row in csv_rows)
                  == len(findings) and sum(row["record_type"] == "check_summary" for row in csv_rows) == 6)
        else:
            record("issue_csv_matches_raw_inventory", "FAIL", "Issue CSV not present.")
        log_text = (RUN_DIR / "scan.log").read_text(encoding="utf-8") if (RUN_DIR / "scan.log").exists() else ""
        failed_wrapper_lines = [line for line in log_text.splitlines() if "Validation failed after retry for" in line]
        model_missing_lines = [line for line in failed_wrapper_lines
                               if "not found" in line.lower() and "404" in line]
        missing_models = sorted(set(re.findall(r"model '([^']+)' not found", "\n".join(model_missing_lines))))
        direct_timeout_lines = [line for line in log_text.splitlines()
                                if "Remediation suggestion failed" in line and "timed out" in line.lower()]
        COUNTS["log_observations"] = {
            "timeout_mentions": len(re.findall(r"timeout|timed out", log_text, re.I)),
            "failed_wrapper_tasks": len(failed_wrapper_lines),
            "model_not_found_wrapper_tasks": len(model_missing_lines),
            "missing_model_names": missing_models,
            "direct_remediation_timeout_tasks": len(direct_timeout_lines),
            "budget_exceeded_mentions": len(re.findall(r"budget.*exceed|inference cap", log_text, re.I)),
        }
        if model_missing_lines:
            check("configured_model_was_available_for_live_ai_requests", False,
                  {"model_not_found_tasks": len(model_missing_lines), "missing_model_names": missing_models,
                   "failure_class": "Ollama HTTP404 model not found; these are not schema-invalid model replies."},
                  "Inspect scan.log Validation failed after retry entries for the configured vision model.")
        if attempts and failures == len(failed_wrapper_lines) and successes == 0:
            minimum_retries = max(0, attempts - profile.get("ai_cache_misses", 0))
            check("retry_counter_measures_extra_attempts", profile.get("ai_retries") == minimum_retries,
                  {"attempts": attempts, "failed_tasks": failures, "expected_extra_attempts": minimum_retries,
                   "profile_retry_counter": profile.get("ai_retries")},
                  "For the46 failed two-attempt wrapper tasks,92 attempts comprise46 initial attempts and46 retries.")
        if direct_timeout_lines:
            check("all_ai_timeout_paths_are_counted", timeouts >= len(direct_timeout_lines),
                  {"direct_remediation_timeout_tasks": len(direct_timeout_lines), "profile_ai_timeouts": timeouts},
                  "Compare timed-out Remediation suggestion failed log entries with performance_profile.ai_timeouts.")
        record("direct_text_suggestion_schema_success_audit", "NOT_TESTED",
               {"measurement_status": "NOT_MEASURED",
                "non_wrapper_call_count_difference": (profile.get("ai_call_count", 0) or 0) - attempts,
                "direct_text_timeout_tasks": len(direct_timeout_lines),
                "reason": "Direct text suggestions are not recorded in ai_runs, and no accepted-reply counter "
                          "distinguishes valid suggestions from silent schema fallback. FindingRecommendation.used_fallback "
                          "is not persisted, and final recommendation text can be overwritten by deterministic templates. "
                          "HTTP200 responses or report prose do not prove schema acceptance. Separate root-run smoke probes are outside this scan QA."})
        COUNTS["comparison_with_deterministic_run"] = compare_baseline(report, profile, issue)
        OBSERVATIONS.append("Successful wrapper calls, retry attempts, cache fan-out, and fallback decisions are different populations; ai_runs row count is not asserted equal to HTTP attempts.")
        OBSERVATIONS.append("Schema validity and safe review fallback demonstrate pipeline behavior, not accessibility accuracy or model correctness.")
    finally:
        conn.close()


try:
    validate()
except Exception as exc:
    record("validation_execution", "FAIL", {"exception_type": type(exc).__name__,
           "reason": "Validation could not complete; raw exception text omitted for privacy."})
summary = dict(Counter(row["status"] for row in RESULTS))
overall = "FAIL" if summary.get("FAIL") else "NOT_TESTED" if summary.get("NOT_TESTED") else "PASS"
payload = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "overall_status": overall,
           "summary": summary, "counts": COUNTS, "results": RESULTS,
           "suspected_bugs": BUGS, "observations": OBSERVATIONS,
           "scope": "Read-only AI-result assessment of isolated stored artifacts; no website/Ollama requests or source/config edits."}
path = Path(__file__).with_name("ai_data_validation.json")
path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(json.dumps({"overall_status": overall, "summary": summary, "result_path": str(path)}))
