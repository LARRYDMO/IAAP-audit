"""Preserve failed and superseded validation alongside the final proof."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

folder = Path(__file__).resolve().parent
runs = []
for filename, explanation in (
    ("baseline-tests.xml", "Original functional baseline before this accuracy upgrade."),
    ("initial-combined-tests.xml", "Integration exposed contract mismatches and genuine focus, evidence and lifecycle defects; corrected subsequently."),
    ("prefinal-final-tests.xml", "Three confidence/mock/schema failures; source also changed during execution, so this is not final proof."),
    ("prepresentation-final-tests.xml", "Two obsolete report-wording assertions; count assertions retained and corrected labels tested. Frozen source was stable."),
    ("final-tests.xml", "Final complete suite; inspect final-summary.json and source fingerprint before accepting."),
):
    root = ET.parse(folder / filename).getroot()
    cases = list(root.iter("testcase"))
    failures = [{"name": case.get("classname") + "." + case.get("name"),
                 "message": (case.find("failure").get("message") or "")[:500]}
                for case in cases if case.find("failure") is not None]
    skipped = sum(case.find("skipped") is not None for case in cases)
    errors = sum(case.find("error") is not None for case in cases)
    runs.append({"artifact": filename, "total": len(cases),
                 "passed": len(cases) - len(failures) - skipped - errors,
                 "failed": len(failures), "skipped": skipped, "errors": errors,
                 "failures": failures, "interpretation": explanation})

scans = []
for dirname in ("live-neo-ai", "live-neo-final", "live-neo-complete", "live-neo-verified",
                "live-neo-release", "final-source-homepage-smoke", "final-source-deterministic",
                "release-deterministic"):
    path = folder / dirname / "run_manifest.json"
    if not path.exists():
        continue
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    scans.append({"directory": dirname, "manifest": str(path.relative_to(folder)),
                  "outcome": manifest.get("outcome"), "checks": manifest.get("checks"),
                  "source_unchanged": manifest.get("source_unchanged"),
                  "error_type": manifest.get("error_type"),
                  "total_seconds": manifest.get("timings", {}).get("total_seconds")})

summary = {
    "test_runs": runs, "scan_runs": scans,
    "additional_validation_failures": [
        {"artifact": "initial-dependency-check.log", "reason": "The uv-created environment does not include pip; the supported uv pip check --python command subsequently passed."},
        {"artifact": "live-neo-final/run_manifest.json", "reason": "Source was edited during a running scan, causing a mixed-module import failure; preserved and replaced by fresh frozen-source runs."},
        {"artifact": "run_final_source_smoke.exit.json", "reason": "Explicit full mode overrode AI-disabled config. Scan completed but zero-AI assertion failed; not valid deterministic proof."},
        {"artifact": "qa-initial-select-contract.json", "reason": "QA incorrectly required replacement HTML even when the tool safely withheld it with explicit manual guidance; corrected QA accepts either preserved complete control or safe empty/manual mode."},
        {"artifact": "ollama-smoke-initial.json", "reason": "Initial synthetic schema excluded a certainty marker; no model-accuracy claim follows."},
        {"artifact": "ollama-smoke-invalid-scale.json", "reason": "Model returned an invalid confidence scale, correctly rejected rather than normalized."},
    ],
    "disclosure": "Failed, skipped and superseded evidence remains on disk. Only the final successful frozen-source suite and manifests establish release validation; counts are not field precision/recall.",
}
(folder / "validation-history.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps({"runs_preserved": len(runs), "scan_manifests": len(scans)}, indent=2))
