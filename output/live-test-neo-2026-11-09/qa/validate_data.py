"""Read-only QA of one completed live scan; generated validation output stays beside it."""

import csv
import json
import re
import runpy
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.dont_write_bytecode = True
RUN_DIR = Path(__file__).resolve().parents[1]
PROJECT = RUN_DIR.parents[1]
sys.path.insert(0, str(PROJECT / "src"))
SCAN_ID = 1
RESULTS = []
COUNTS = {}
BUGS = []
OBSERVATIONS = []


def record(name, status, details=None, reproduction=None):
    item = {"check": name, "status": status}
    if details is not None:
        item["details"] = details
    if reproduction:
        item["reproduction"] = reproduction
    RESULTS.append(item)
    if status == "FAIL":
        BUGS.append({"check": name, "details": details, "reproduction": reproduction})


def check(name, condition, details=None, reproduction=None):
    record(name, "PASS" if condition else "FAIL", details, reproduction)


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def file_nonempty(path):
    return path.is_file() and path.stat().st_size > 0


def rows_csv(path):
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def walk_strings(value, location="root"):
    if isinstance(value, str):
        yield location, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from walk_strings(child, location + "." + str(key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from walk_strings(child, location + f"[{index}]")


def validate():
    database = RUN_DIR / "audit.db"
    if not database.exists():
        record("database_available", "NOT_TESTED", "The live run has not created its database.")
        return
    conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        scan = conn.execute("SELECT * FROM scans WHERE id=?", (SCAN_ID,)).fetchone()
        if scan is None or scan["status"] != "completed":
            record("scan_completed", "NOT_TESTED", {
                "scan_id": SCAN_ID, "observed_status": scan["status"] if scan else "missing"
            })
            return
        check("scan_completed", True, {"scan_id": SCAN_ID, "status": scan["status"]})
        pages = conn.execute("SELECT * FROM pages WHERE scan_id=?", (SCAN_ID,)).fetchall()
        page_checks = conn.execute(
            "SELECT cr.* FROM check_results cr JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=?",
            (SCAN_ID,),
        ).fetchall()
        scan_checks = conn.execute(
            "SELECT * FROM scan_check_results WHERE scan_id=?", (SCAN_ID,)
        ).fetchall()
        findings = conn.execute(
            "SELECT f.*, COALESCE(cr.result,scr.result) AS detection_status FROM findings f "
            "LEFT JOIN check_results cr ON cr.id=f.check_result_id "
            "LEFT JOIN pages p ON p.id=cr.page_id "
            "LEFT JOIN scan_check_results scr ON scr.id=f.scan_check_result_id "
            "WHERE p.scan_id=? OR scr.scan_id=? ORDER BY f.id", (SCAN_ID, SCAN_ID)
        ).fetchall()
        counts = {
            "pages": len(pages),
            "page_statuses": dict(Counter(row["status"] for row in pages)),
            "render_qualities": dict(Counter(str(row["render_quality"]) for row in pages)),
            "page_check_count": len(page_checks),
            "page_check_outcomes": dict(Counter(row["result"] for row in page_checks)),
            "scan_check_count": len(scan_checks),
            "scan_check_outcomes": dict(Counter(row["result"] for row in scan_checks)),
            "database_finding_count": len(findings),
        }
        COUNTS.update(counts)
        inspectable = [row for row in pages if row["status"] == "completed"
                       and str(row["render_quality"] or "OK") in {"OK", "PARTIAL"}]
        if inspectable:
            check("live_content_checks_executed", bool(page_checks), {
                "inspectable_completed_pages": len(inspectable), "page_checks": len(page_checks)
            }, "Compare pages.status/render_quality with check_results for scan 1.")
        else:
            record("live_content_checks_executed", "NOT_TESTED", {
                "inspectable_completed_pages": 0,
                "reason": "The target did not yield a completed inspectable HTML page."
            })

        report_file = RUN_DIR / "report.pdf"
        report_json = RUN_DIR / "report.json"
        report = read_json(report_json)
        issue_dir = RUN_DIR / "logs" / f"scan_{SCAN_ID}"
        issue_json = issue_dir / "issues_and_fixes.json"
        issue_csv = issue_dir / "issues_and_fixes.csv"
        issue = read_json(issue_json)
        expected = [
            report_file, report_json, RUN_DIR / "report.html", RUN_DIR / "jira_export.csv",
            RUN_DIR / "performance_profile.json", issue_json, issue_csv,
            RUN_DIR / str(SCAN_ID) / "coverage_matrix.csv",
            RUN_DIR / str(SCAN_ID) / "manual_review_checklist.csv",
        ]
        missing = [str(path.relative_to(RUN_DIR)) for path in expected if not file_nonempty(path)]
        check("required_artifacts_nonempty", not missing, {"missing_or_empty": missing},
              "Run the recorded CLI command with --report and without --clean; inspect these paths.")
        check("pdf_signature", file_nonempty(report_file)
              and report_file.read_bytes().startswith(b"%PDF"),
              "Only the PDF file signature is checked here; visual QA is separate.")
        if report is None or issue is None:
            record("structured_exports_parse", "FAIL", "Report or issue inventory is absent/malformed.",
                   "Load report.json and logs/scan_1/issues_and_fixes.json with json.load().")
            return
        check("structured_exports_parse", True)
        check("report_scan_metadata_matches_completed_database", report.get("scan", {}).get("status")
              == scan["status"], {"database_status": scan["status"],
                                     "report_status": report.get("scan", {}).get("status")},
              "Compare SELECT status FROM scans WHERE id=1 with report.json scan.status.")

        validators = runpy.run_path(str(PROJECT / "tests" / "test_report_invariants.py"))
        report_findings = report.get("findings", [])
        for name, value in (
            ("assert_executive_summary_counts_match", report),
            ("assert_summary_arithmetic_derives_from_one_list", report),
            ("assert_no_pass_matrix_with_open_findings", report),
            ("assert_no_url_query_strings", report_findings),
            ("assert_no_placeholder_remediations", report_findings),
            ("assert_contrast_summary_matches_details", report_findings),
            ("assert_cross_page_evidence_is_page_level", report_findings),
        ):
            try:
                validators[name](value)
                record(name, "PASS")
            except Exception as exc:
                record(name, "FAIL", {"exception_type": type(exc).__name__,
                       "reason": "Existing report invariant rejected generated scan data; raw values omitted."},
                       f"Load report.json and call tests/test_report_invariants.py::{name} on its expected input.")
        try:
            validators["assert_screenshots_exist_and_non_blank"](report_findings, RUN_DIR)
            record("report_screenshot_references", "PASS")
        except Exception as exc:
            record("report_screenshot_references", "FAIL", {"exception_type": type(exc).__name__},
                   "Call assert_screenshots_exist_and_non_blank(report['findings'], run_dir).")

        COUNTS.update({"report_grouped_findings": len(report_findings),
                       "issue_inventory_findings": len(issue.get("findings", [])),
                       "report_summary": report.get("summary"),
                       "report_page_set": {key: value for key, value in report.get("page_set", {}).items()
                                           if key.endswith("_count")},
                       "report_criterion_metrics": report.get("criterion_metrics"),
                       "report_execution_counts": report.get("execution_counts")})
        exported = issue.get("findings", [])
        check("issue_inventory_matches_database_rows", issue.get("finding_count") == len(exported)
              == len(findings), {"declared": issue.get("finding_count"), "exported": len(exported),
                                "database": len(findings)},
              "Count findings joined through either check_results/pages or scan_check_results for scan 1.")
        unresolved = {scope: dict.fromkeys(("ERROR", "NEEDS_REVIEW", "NOT_TESTED"), 0)
                      for scope in ("page", "scan")}
        for scope, checks in (("page", page_checks), ("scan", scan_checks)):
            for row in checks:
                state = {"AI_ERROR": "ERROR", "INCONCLUSIVE": "NEEDS_REVIEW"}.get(row["result"], row["result"])
                if state in unresolved[scope]:
                    unresolved[scope][state] += 1
        check("issue_unresolved_counts_match_database", issue.get("unresolved_check_counts") == unresolved,
              {"actual": unresolved, "exported": issue.get("unresolved_check_counts")},
              "Group page and scan check_results by result, normalizing legacy aliases.")
        COUNTS["unresolved_check_counts"] = unresolved

        csv_records = rows_csv(issue_csv)
        csv_findings = [row for row in csv_records if row["record_type"] == "finding"]
        csv_summaries = [row for row in csv_records if row["record_type"] == "check_summary"]
        check("issue_csv_inventory_and_summary_rows", len(csv_findings) == len(exported)
              and len(csv_summaries) == 6,
              {"finding_rows": len(csv_findings), "summary_rows": len(csv_summaries)},
              "Parse issues_and_fixes.csv with csv.DictReader and count record_type values.")
        csv_counts = {(row["scope"], row["detection_status"]): int(row["count"]) for row in csv_summaries}
        check("issue_csv_summary_values", csv_counts == {
            (scope, state): count for scope, states in unresolved.items() for state, count in states.items()
        }, {"summary_rows": len(csv_counts)})
        issue_ids = {item["id"] for item in exported}
        report_ids = {str(item.get("public_id")) for item in report_findings if item.get("public_id")}
        check("report_public_ids_are_in_raw_inventory", report_ids <= issue_ids,
              {"unmatched_public_id_count": len(report_ids - issue_ids)},
              "Compare report.findings[*].public_id with issue inventory IDs; grouped counts may differ.")
        bad_source = sum(item.get("application_status") != "not_applied_to_source" for item in exported)
        bad_scope = sum(item.get("browser_preview", {}).get("scope") != "temporary_browser_preview"
                        for item in exported)
        check("preview_is_not_source_application", issue.get("application_status") == "not_applied_to_source"
              and not bad_source and not bad_scope,
              {"incorrect_application_states": bad_source, "incorrect_preview_scopes": bad_scope},
              "Inspect application_status and browser_preview.scope in each exported issue.")
        raw_by_public_id = {row["public_id"]: row for row in findings if row["public_id"]}
        detection_mismatch = sum(item["detection_status"] != raw_by_public_id[item["id"]]["detection_status"]
                                 for item in exported if item["id"] in raw_by_public_id)
        check("preview_preserves_database_detection", not detection_mismatch,
              {"mismatched_detection_status_count": detection_mismatch})

        failed_image_crops = []
        for row in page_checks:
            if row["rule_id"] != "images-of-text":
                continue
            try:
                detail = json.loads(row["detail"] or "{}")
            except ValueError:
                continue
            if detail.get("pixels_captured") is False:
                failed_image_crops.append((row, detail))
        if failed_image_crops:
            failed_ids = {row["id"] for row, _ in failed_image_crops}
            wrongly_decided = [row["id"] for row, _ in failed_image_crops
                               if row["result"] not in {"NEEDS_REVIEW", "INCONCLUSIVE"}]
            missing_reason = [row["id"] for row, detail in failed_image_crops
                              if not detail.get("capture_failure_reason")]
            definitive_findings = [row["id"] for row in findings
                                   if row["check_result_id"] in failed_ids
                                   and row["detection_status"] == "FAIL"]
            check("failed_image_crops_remain_uncertain_with_reason", not wrongly_decided
                  and not missing_reason and not definitive_findings,
                  {"failed_crop_check_ids": sorted(failed_ids),
                   "incorrectly_decided_check_ids": wrongly_decided,
                   "missing_failure_reason_check_ids": missing_reason,
                   "unsupported_definitive_finding_ids": definitive_findings},
                  "Inspect images-of-text check_results where detail.pixels_captured=false; "
                  "require review status, capture_failure_reason, and no definitive FAIL finding.")
            report_text = json.dumps(report, ensure_ascii=False)
            reason_in_report = [row["id"] for row, detail in failed_image_crops
                                if detail.get("capture_failure_reason")
                                and detail["capture_failure_reason"] in report_text]
            image_rows = [row for row in page_checks if row["rule_id"] == "images-of-text"]
            captured_count = sum(json.loads(row["detail"] or "{}").get("pixels_captured") is True
                                 for row in image_rows)
            image_groups = [row for row in report.get("inconclusive", [])
                            if row.get("rule_id") == "images-of-text"]
            missing_reason_ids = sorted(failed_ids - set(reason_in_report))
            check("image_review_preserves_capture_limitations", not missing_reason_ids,
                  {"image_review_executions": len(image_rows), "pixels_captured": captured_count,
                   "failed_crop_executions": len(failed_image_crops),
                   "grouped_report_rows": len(image_groups),
                   "grouped_occurrences": [row.get("occurrence_count") for row in image_groups],
                   "grouped_pixel_states": [row.get("pixels_captured") for row in image_groups],
                   "failure_check_ids_missing_their_reason_in_report": missing_reason_ids,
                   "assessment": "Grouping retains review status but loses distinct capture limitations "
                                 "and applies the first occurrence's capture state to a mixed group."},
                  "Compare images-of-text check_results.detail for IDs171,177,367,555 against "
                  "report.json inconclusive/manual_review_queue. The54-occurrence group combines50 "
                  "captured images with4 failed captures and retains only the first failure reason.")
        else:
            record("failed_image_crops_remain_uncertain_with_reason", "NOT_TESTED",
                   "No images-of-text execution with pixels_captured=false was found.")

        evidence = conn.execute(
            "SELECT e.* FROM evidence e JOIN pages p ON p.id=e.page_id WHERE p.scan_id=?", (SCAN_ID,)
        ).fetchall()
        missing_files = []
        empty_required = []
        empty_unlinked_snippets = []
        for row in evidence:
            if not row["file_path"]:
                continue
            path = Path(row["file_path"])
            options = [path] if path.is_absolute() else [PROJECT / path, RUN_DIR / path]
            existing = next((option for option in options if option.is_file()), None)
            if existing is None:
                missing_files.append(row["id"])
            elif existing.stat().st_size == 0:
                if row["finding_id"] is None and row["evidence_type"] == "element_snippet":
                    empty_unlinked_snippets.append(row["id"])
                else:
                    empty_required.append(row["id"])
        check("stored_evidence_files_exist", not missing_files,
              {"evidence_records": len(evidence), "missing_file_evidence_ids": missing_files},
              "Inspect evidence.file_path entries joined to scan1 pages and resolve absolute/relative paths.")
        check("required_evidence_files_have_content", not empty_required,
              {"empty_linked_or_nonsnippet_evidence_ids": empty_required,
               "empty_unlinked_raw_snippet_count": len(empty_unlinked_snippets)},
              "Verify linked finding evidence and page/screenshot artifacts are nonempty. "
              "Unlinked raw snippet placeholders are recorded separately.")
        if empty_unlinked_snippets:
            OBSERVATIONS.append({
                "type": "raw_artifact_quality", "blocking": False,
                "description": "Empty raw element-snippet files were recorded without finding links. "
                               "These are not missing files or missing linked finding evidence.",
                "count": len(empty_unlinked_snippets), "example_evidence_ids": empty_unlinked_snippets[:5],
                "reproduction": "Inspect zero-byte element_snippet evidence rows with finding_id IS NULL."
            })
        no_evidence = [row["id"] for row in findings if not conn.execute(
            "SELECT 1 FROM evidence WHERE finding_id=? LIMIT 1", (row["id"],)
        ).fetchone()]
        check("database_findings_have_stored_evidence", not no_evidence,
              {"finding_ids_without_evidence": no_evidence},
              "For each scan 1 finding, require at least one linked evidence record.")

        matrix = report.get("coverage_matrix", [])
        criteria = {str(item.get("criterion")) for item in matrix}
        check("coverage_inventory", len(matrix) == len(criteria) == 55
              and "4.1.1" not in criteria and {"2.5.8", "2.4.11"} <= criteria,
              {"matrix_rows": len(matrix), "unique_criteria": len(criteria)})
        auto = report.get("automation_summary", {})
        check("coverage_execution_totals", auto.get("executed_count", 0)
              + auto.get("not_executed_count", 0) == len(matrix),
              {"executed": auto.get("executed_count"), "not_executed": auto.get("not_executed_count")})
        profile = read_json(RUN_DIR / "performance_profile.json") or {}
        check("deterministic_run_has_no_ai_calls", profile.get("ai_call_count") == 0
              and report.get("ai_enabled") is False,
              {"profile_ai_calls": profile.get("ai_call_count"), "report_ai_enabled": report.get("ai_enabled")})

        text_sources = {"report": report, "issues": issue}
        for path in list(RUN_DIR.glob("*.html")) + list(RUN_DIR.glob("*.csv")):
            text_sources[path.name] = path.read_text(encoding="utf-8")
        for pattern in ("findings_appendix_*.json", "url_inventory_*.json"):
            for path in RUN_DIR.rglob(pattern):
                text_sources[path.name] = read_json(path)
        private_locations = []
        url_pattern = re.compile(r"https?://[^\s\"'<>\\]+", re.IGNORECASE)
        sensitive = {"token", "key", "apikey", "api_key", "signature", "sig", "secret", "password",
                     "auth", "session", "sessionid", "access_token", "credential"}
        for source, value in text_sources.items():
            for location, text in walk_strings(value, source):
                for match in url_pattern.finditer(text):
                    try:
                        parsed = urlsplit(match.group(0))
                    except ValueError:
                        continue
                    names = {name.lower() for name in parse_qs(parsed.query)}
                    if parsed.username or parsed.password or sensitive & names or any(
                        name.startswith("x-amz-") for name in names
                    ):
                        private_locations.append(location)
        check("export_url_secrets_redacted", not private_locations,
              {"violation_count": len(private_locations), "field_locations": sorted(set(private_locations))[:30]},
              "Parse URLs in report/issue exports; inspect userinfo and sensitive query parameter names without printing values.")
        formula_cells = sum(
            isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
            for row in csv_records for value in row.values()
        )
        check("issue_csv_formula_cells_neutralized", not formula_cells, {"unsafe_cell_count": formula_cells})

        class ActiveContentParser(HTMLParser):
            def __init__(self):
                super().__init__()
                self.counts = Counter()

            def handle_starttag(self, tag, attrs):
                if tag in {"script", "iframe", "object", "embed"}:
                    self.counts[tag] += 1
                for key, value in attrs:
                    if key.lower().startswith("on"):
                        self.counts["event_handlers"] += 1
                    if value and value.lstrip().lower().startswith("javascript:"):
                        self.counts["javascript_urls"] += 1

        parser = ActiveContentParser()
        parser.feed((RUN_DIR / "report.html").read_text(encoding="utf-8"))
        check("report_has_no_active_captured_scripts_or_handlers", not sum(parser.counts.values()),
              {key: parser.counts[key] for key in
               ("script", "iframe", "object", "embed", "event_handlers", "javascript_urls")},
              "Parse saved report.html with HTMLParser; inspect real active tags/attributes, not escaped snippets.")
    finally:
        conn.close()


try:
    validate()
except Exception as exc:
    record("validation_execution", "FAIL", {"exception_type": type(exc).__name__,
           "reason": "QA could not complete; raw exception text omitted to prevent secret disclosure."},
           "Run qa/validate_data.py with the project .venv after scan completion.")

summary = dict(Counter(item["status"] for item in RESULTS))
overall = "FAIL" if summary.get("FAIL") else "NOT_TESTED" if summary.get("NOT_TESTED") else "PASS"
payload = {"scan_id": SCAN_ID, "generated_at_utc": datetime.now(timezone.utc).isoformat(),
           "overall_status": overall, "summary": summary, "counts": COUNTS, "results": RESULTS,
           "suspected_bugs": BUGS, "observations": OBSERVATIONS,
           "scope": "Read-only validation of stored live scan artifacts; no website requests or source/config changes."}
result_path = Path(__file__).with_name("data_validation.json")
result_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(json.dumps({"overall_status": overall, "summary": summary, "result_path": str(result_path)}))
