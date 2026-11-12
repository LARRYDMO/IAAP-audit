"""Reconcile actual final JUnit execution with the classified browser inventory."""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

folder = Path(__file__).resolve().parent


def cases(path):
    return {(case.get("classname"), case.get("name")): case
            for case in ET.parse(path).iter("testcase")}


def counts(items):
    selected = list(items)
    result = {"total": len(selected), "passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    for case in selected:
        status = next((key for tag, key in (("skipped", "skipped"), ("failure", "failed"),
                                             ("error", "errors")) if case.find(tag) is not None), "passed")
        result[status] += 1
    result["executed"] = result["total"] - result["skipped"]
    return result


baseline = cases(folder / "baseline-tests.xml")
final = cases(folder / "final-tests.xml")
inventory = json.loads((folder / "browser-integration-inventory.json").read_text(encoding="utf-8"))
browser_keys = {(item["classname"], item["name"]): item["node_id"] for item in inventory["junit_keys"]}
new_browser = set(inventory["new_browser_node_ids"])
browser_cases = {key: final[key] for key in browser_keys if key in final}
new_browser_cases = {key: value for key, value in browser_cases.items() if browser_keys[key] in new_browser}
missing = [browser_keys[key] for key in browser_keys if key not in final]
skipped = [{"classname": key[0], "name": key[1], "reason": case.find("skipped").get("message")}
           for key, case in final.items() if case.find("skipped") is not None]
snapshot = json.loads((folder / "validated-source-snapshot.json").read_text(encoding="utf-8"))
checks = json.loads((folder / "final-summary.json").read_text(encoding="utf-8"))
run_source_checks = {}
for dirname in ("release-deterministic", "live-neo-release"):
    manifest = json.loads((folder / dirname / "run_manifest.json").read_text(encoding="utf-8"))
    recorded = manifest["source_snapshot"]
    run_source_checks[dirname] = {
        "completed": manifest.get("outcome") == "COMPLETED",
        "recorded_files": len(recorded),
        "matches_final_pipeline": bool(recorded) and all(
            snapshot["files"].get(path) == digest for path, digest in recorded.items()),
    }
summary = {
    "baseline": counts(baseline.values()), "final": counts(final.values()),
    "net_added_cases": len(final) - len(baseline),
    "new_exact_keys_including_renames": len(final.keys() - baseline.keys()),
    "removed_or_renamed_baseline_keys": sorted(baseline.keys() - final.keys()),
    "browser_integration": counts(browser_cases.values()),
    "new_browser_regressions": counts(new_browser_cases.values()),
    "missing_browser_inventory_keys": missing,
    "skipped": skipped, "pipeline": checks,
    "source_unchanged_during_final_pipeline": snapshot["source_unchanged"],
    "live_and_deterministic_source_checks": run_source_checks,
    "browser_definition": inventory["definition"],
    "accuracy_disclosure": "Contract/browser regressions are not an independently reviewed field precision/recall measurement.",
}
(folder / "validation-results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
print(json.dumps({key: summary[key] for key in (
    "baseline", "final", "net_added_cases", "browser_integration", "new_browser_regressions",
    "missing_browser_inventory_keys", "source_unchanged_during_final_pipeline")}, indent=2))
if (missing or not snapshot["source_unchanged"] or any(item["exit_code"] for item in checks)
        or not all(item["completed"] and item["matches_final_pipeline"]
                   for item in run_source_checks.values())):
    raise SystemExit(1)
