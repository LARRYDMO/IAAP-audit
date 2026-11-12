"""Read-only format verification for the successful final deterministic smoke."""

import json
from pathlib import Path

from pypdf import PdfReader

folder = Path(__file__).resolve().parent
live = folder / "final-source-deterministic"
report = json.loads((live / "report.json").read_text(encoding="utf-8"))
profile = json.loads((live / "performance_profile.json").read_text(encoding="utf-8"))
pdf = PdfReader(live / "report.pdf")
checks = {
    "pdf_pages_have_text": bool(pdf.pages) and all(page.extract_text().strip() for page in pdf.pages),
    "pdf_has_tags": bool(pdf.trailer["/Root"].get("/StructTreeRoot")),
    "criterion_totals_reconcile": sum(report["outcome_counts"].values()) == 55,
    "no_inference_attempts": report["ai_metrics"]["inference_attempts"] == 0,
    "profile_has_no_sent_requests": profile["ai_requests_sent"] == 0,
    "no_implemented_or_verified_source_claims": all(
        finding["remediation_status"] not in {"IMPLEMENTED", "VERIFIED"}
        and finding["verification_status"] != "PASSED"
        for finding in report["findings"]),
}
result = {"checks": checks, "all_passed": all(checks.values()), "pdf_pages": len(pdf.pages),
          "disclosure": "Text and tags do not establish PDF/UA or complete accessibility."}
(folder / "deterministic-artifact-qa.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2))
raise SystemExit(0 if all(checks.values()) else 1)
