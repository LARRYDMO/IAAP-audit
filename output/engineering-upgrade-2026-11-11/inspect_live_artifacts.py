"""Read-only reconciliation of the completed live report and isolated database."""

import importlib.metadata
import json
import platform
import re
import sqlite3
import math
import html
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

folder = Path(__file__).resolve().parent
live = folder / "live-neo-release"
report = json.loads((live / "report.json").read_text(encoding="utf-8"))
profile = json.loads((live / "performance_profile.json").read_text(encoding="utf-8"))
connection = sqlite3.connect((live / "audit.db").as_uri() + "?mode=ro", uri=True)
connection.row_factory = sqlite3.Row
scan_id = report["scan"]["id"]
scan = dict(connection.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone())
checks = {}
checks["scan_completed"] = scan["status"] == report["scan"]["status"] == "completed"
matrix = report["coverage_matrix"]
checks["criteria_55_unique"] = len(matrix) == len({r["criterion"] for r in matrix}) == 55
checks["criterion_outcomes_55"] = sum(report["outcome_counts"].values()) == 55
checks["criterion_execution_55"] = (
    report["accounting"]["executed_criteria"] + report["accounting"]["not_executed_criteria"] == 55
)
ledger = report["crawl_ledger"]
checks["crawl_totals_reconcile"] = sum(ledger["counts"].values()) == ledger["total"] == len(ledger["items"])
checks["only_final_url_states"] = set(ledger["counts"]) <= {
    "INSPECTED", "SKIPPED", "FAILED", "REDIRECTED", "BLOCKED", "DUPLICATE"
}
checks["every_uninspected_url_has_reason"] = all(
    item["reason"] for item in ledger["items"] if item["state"] != "INSPECTED"
)
images = report["image_pixel_summary"]
checks["image_totals_reconcile"] = sum(images["status_counts"].values()) == images["total"] == len(images["items"])
canonical = {key: dict(row) for row in connection.execute("SELECT * FROM findings")
             for key in (row["id"], row["public_id"]) if key is not None}
cards = report["findings"] + report["likely_false_positives"] + report["resolved_findings"]
checks["finding_states_match_database"] = all(
    card[key] == canonical[card["id"]][key]
    for card in cards
    for key in ("finding_status", "remediation_status", "verification_status")
)
checks["no_source_repairs_claimed"] = not any(
    row["finding_status"] == "RESOLVED" or row["verification_status"] == "PASSED"
    or row["remediation_status"] in {"IMPLEMENTED", "VERIFIED"} for row in canonical.values()
)

def strings(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from strings(child)
    elif isinstance(value, str):
        yield value

checks["no_exported_windows_paths_or_auth_headers"] = not any(
    re.search(r"\b[A-Za-z]:[\\/]|\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", value)
    for value in strings(report)
)
sent = []
for row in connection.execute("SELECT * FROM ai_runs WHERE scan_id=?", (scan_id,)):
    parsed = json.loads(row["parsed_decision"] or "{}")
    if not row["cache_hit"] and parsed.get("_audit", {}).get("request_sent"):
        sent.append(dict(row))
ai = report["ai_metrics"]
request_profile = report["scan_metrics"]["ai_request_profile"]
latency_sum = sum(row["latency_seconds"] or 0 for row in sent)
latency_mean = latency_sum / len(sent) if sent else 0
checks["provider_attempt_count_matches_records"] = ai["inference_attempts"] == len(sent)
checks["provider_success_and_failure_reconcile"] = (
    ai["successful_responses"] + ai["failed_attempts"] == len(sent)
)
checks["provider_latency_excludes_blocked_and_cache"] = (
    math.isclose(request_profile["model_latency_seconds"], latency_sum, abs_tol=0.001)
    and math.isclose(request_profile["average_latency_seconds"], latency_mean, abs_tol=0.001)
)
checks["ai_stage_wall_time_is_reported"] = math.isclose(
    request_profile["wall_clock_inference_seconds"], profile["ai_inference_seconds"], abs_tol=0.011
)
checks["native_select_options_not_used_as_visible_label"] = not connection.execute(
    "SELECT 1 FROM check_results cr JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=? "
    "AND cr.rule_id='label-in-name' AND cr.result='FAIL' "
    "AND cr.detail LIKE '%What services are you looking for%Wealth Management%'", (scan_id,)
).fetchone()
select_packets = []
contrast_packets = []
label_advice = []
select_replacements = []
select_remediation_modes = []
for finding in cards:
    detail = finding.get("finding_detail") or {}
    if not isinstance(detail, dict):
        detail = {}
    packet = detail.get("evidence_packet") or {}
    computed = packet.get("computed") or {}
    if finding.get("rule_id") == "select-name":
        select_packets.append(computed.get("accessible_name") == "")
        original = canonical[finding["id"]].get("dom_snippet") or ""
        replacement = finding.get("after_code") or ""
        if not replacement.strip():
            advice = finding.get("recommendation", "").lower()
            select_replacements.append("manual fix required" in advice and "visible" in advice)
            select_remediation_modes.append("MANUAL_NO_REPLACEMENT")
        elif "</select>" in original.lower():
            original_options = re.findall(r"<option\b[^>]*>.*?</option>", original, re.I | re.S)
            replacement_options = re.findall(r"<option\b[^>]*>.*?</option>", replacement, re.I | re.S)
            select_replacements.append(bool(original_options) and original_options == replacement_options
                                       and "</select>" in replacement.lower())
            select_remediation_modes.append("OPTION_PRESERVING_REPLACEMENT")
        else:
            select_replacements.append(False)
            select_remediation_modes.append("UNVERIFIABLE_REPLACEMENT")
    if finding.get("rule_id") == "color-contrast" and "dogood" in finding.get("selector", ""):
        measured = detail.get("contrast_ratio")
        packet_ratio = computed.get("contrast_ratio")
        contrast_packets.append(packet_ratio is None or (
            isinstance(measured, (int, float)) and math.isclose(packet_ratio, measured, abs_tol=0.02)))
    if finding.get("rule_id") == "form-field-multiple-labels":
        advice = finding.get("recommendation", "").lower()
        label_advice.append("visible" in advice and "or provide an aria-label" not in advice)
checks["select_packet_names_not_option_text"] = bool(select_packets) and all(select_packets)
checks["contrast_packet_does_not_contradict_measurement"] = bool(contrast_packets) and all(contrast_packets)
checks["visible_form_label_advice"] = bool(label_advice) and all(label_advice)
checks["select_remediation_preserves_control_or_requires_manual"] = (
    bool(select_replacements) and all(select_replacements))
html_report = html.unescape((live / "report.html").read_text(encoding="utf-8"))
email_cards = [card for card in cards if card.get("rule_id") == "color-alone"
               and "hello@neo.group" in card.get("selector", "")]
checks["email_link_selector_keeps_mailto_scheme"] = bool(email_cards) and all(
    "mailto:hello@neo.group" in card["selector"] for card in email_cards)
help_cards = [card for card in cards if card.get("rule_id") == "consistent-help"]
help_queue = [item for item in report["manual_review_queue"]
              if item.get("rule_id") == "consistent-help"]
recorded_help_counts = []
for card in help_cards:
    check_id = canonical[card["id"]].get("scan_check_result_id")
    stored_check = connection.execute("SELECT detail FROM scan_check_results WHERE id=?",
                                      (check_id,)).fetchone()
    stored_detail = json.loads(stored_check[0] or "{}") if stored_check else {}
    recorded_help_counts.append(len(stored_detail.get("page_items") or []))
checks["cross_page_guidance_lists_recorded_scope"] = bool(help_cards) and all(
    "Navigate to 'Cross-page'" not in card.get("reproduction_steps", "")
    and "recorded affected pages" in card.get("reproduction_steps", "")
    for card in help_cards)
checks["cross_page_review_count_uses_recorded_references"] = bool(help_queue) and all(
    item.get("page_reference_count") in recorded_help_counts
    and item.get("page_reference_count", 0) > 0 and item.get("page_scope_known")
    for item in help_queue)
crop_cards = [card for card in cards if card.get("rule_id") == "color-contrast"
              and "dogood" in card.get("selector", "")]
checks["blocked_crop_reason_printed_beside_finding"] = bool(crop_cards) and all(
    card.get("capture_qualifications") and all(
        qualification["reason"] in html_report for qualification in card["capture_qualifications"])
    for card in crop_cards)
pdf = PdfReader(live / "report.pdf")
focus_targets = set()
focus_failures = set()
for row in connection.execute(
    "SELECT cr.page_id,cr.rule_id,cr.result,cr.detail FROM check_results cr "
    "JOIN pages p ON p.id=cr.page_id WHERE p.scan_id=? "
    "AND cr.rule_id IN ('keyboard-trap','focus-visible')", (scan_id,)
):
    detail = json.loads(row["detail"] or "{}")
    if row["rule_id"] == "keyboard-trap":
        for step in detail.get("focus_trace", []):
            if step.get("path") and step.get("tag") not in {"body", "html"}:
                focus_targets.add((row["page_id"], step.get("document_url"), step["path"]))
    elif row["result"] == "FAIL":
        focus_failures.update((row["page_id"], item.get("selector"))
                              for item in detail.get("focus_occurrences", []))
catalog = pdf.trailer["/Root"]
page_texts = [page.extract_text() or "" for page in pdf.pages]
checks["pdf_has_structure_tree"] = bool(catalog.get("/StructTreeRoot"))
checks["pdf_marked"] = bool(catalog.get("/MarkInfo", {}).get("/Marked"))
checks["pdf_every_page_has_text"] = all(text.strip() for text in page_texts)
section_labels = ("WCAG Coverage & Manual Review Queue", "Section A: In-Scope Findings Grouped by Journey",
                  "Complete WCAG 2.2 Level A/AA Coverage Matrix", "Document accessibility")
normalized_pages = [re.sub(r"\s+", " ", text).casefold() for text in page_texts]
sections = {label: [i + 1 for i, text in enumerate(normalized_pages) if label.casefold() in text]
            for label in section_labels}
checks["pdf_contains_required_report_sections"] = all(sections[label] for label in section_labels[:3])
(live / "qa").mkdir(exist_ok=True)
(live / "qa/page-text.json").write_text(json.dumps(page_texts, ensure_ascii=False), encoding="utf-8")
summary = {
    "run_directory": live.name,
    "checks": checks, "all_passed": all(checks.values()),
    "accounting": report["accounting"], "outcomes": report["outcome_counts"],
    "lifecycle_counts": report["lifecycle_counts"],
    "select_remediation_modes": select_remediation_modes,
    "canonical_help_page_reference_counts": recorded_help_counts,
    "url_counts": ledger["counts"], "url_total": ledger["total"],
    "image_counts": images["status_counts"], "image_total": images["total"],
    "document_stages": report["document_stage_counts"],
    "ai_metrics": report["ai_metrics"], "ai_triage": report["ai_triage_summary"],
    "scan_metrics": report["scan_metrics"], "timings": profile,
    "focus": {"unique_observed_keyboard_targets": len(focus_targets),
              "confirmed_focus_indicator_failure_occurrences": len(focus_failures),
              "definition": "Distinct page/frame-document/path in actual keyboard focus_trace, excluding body/html; not all possible widget states",
              "pixel_limit": "At most three controls per page; uncertain unsampled appearances remain REVIEW"},
    "pdf": {"pages": len(pdf.pages), "language": str(catalog.get("/Lang")),
            "outline_entries": len(pdf.outline), "section_pages": sections,
            "disclosure": "Tags and outline do not establish PDF/UA conformance."},
    "environment": {"python": platform.python_version(), "platform": platform.platform(),
                    "packages": {name: importlib.metadata.version(name)
                                 for name in ("playwright", "pypdf", "pydantic", "Pillow", "pytest", "ruff")}},
}
(folder / "live-artifact-qa.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps({"checks": checks, "pdf": summary["pdf"]}, indent=2))
raise SystemExit(0 if all(checks.values()) else 1)
