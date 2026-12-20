"""Controlled engineering regression benchmark; no human accuracy labels are implied.

Run the same harness with an archived source root and the current source root.
All content is fulfilled locally; no external website or provider is contacted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter
from typing import Any


def _numbered_contrast_metrics(
    page: Any, conn: Any, page_id: int, page_url: str,
) -> dict[str, Any]:
    """Verify both actual target occurrences across canonical contrast paths."""
    from a11y_audit.remediation.colors import parse_color

    targets = {"parent": ".radio-card", "child": ".radio-card > span"}
    errors = []

    def target_identity(selector: str, html: str) -> str | None:
        try:
            if not selector or page.locator(selector).count() != 1:
                return None
            for identity, expected_selector in targets.items():
                expected = page.locator(expected_selector)
                if expected.count() == 1 and expected.evaluate(
                    "(target, selector) => target === document.querySelector(selector)", selector,
                ) and expected.evaluate("target => target.outerHTML") == html:
                    return identity
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
        return None

    def measured_low_pair(detail: dict[str, Any]) -> bool:
        ratio = detail.get("contrast_ratio")
        return (
            parse_color(detail.get("fg_color")) == (238, 238, 238)
            and parse_color(detail.get("bg_color")) == (255, 255, 255)
            and detail.get("required_ratio") == 4.5
            and type(ratio) in (int, float) and 0 < ratio < 4.5
        )

    checks = {
        row["id"]: dict(row) for row in conn.execute(
            "SELECT id,page_id,rule_id,criterion,result,detail FROM check_results "
            "WHERE page_id=? AND result='FAIL' "
            "AND rule_id IN ('color-contrast','contextual-contrast')", (page_id,),
        )
    }
    check_targets, check_measurements = {}, {}
    for check_id, check in checks.items():
        detail = json.loads(check["detail"] or "{}")
        path = detail.get("target_path") or []
        selector = detail.get("selector") or (path[0] if len(path) == 1 else "")
        check_targets[check_id] = target_identity(
            selector, detail.get("html") or detail.get("dom_snippet") or "",
        )
        check_measurements[check_id] = (
            check["criterion"] == "1.4.3" and measured_low_pair(detail)
        )
    occurrences = [dict(row) for row in conn.execute(
        "SELECT o.id,o.check_result_id,o.page_id,o.page_url,o.selector,o.html,o.detail,"
        "f.id AS finding_id,f.rule_id AS finding_rule,f.check_result_id AS root_check_id,"
        "f.selector AS root_selector,f.dom_snippet AS root_html,"
        "f.wcag_criterion AS root_criterion "
        "FROM finding_occurrences o JOIN findings f ON f.id=o.finding_id "
        "WHERE o.page_id=? AND f.rule_id IN ('color-contrast','contextual-contrast') "
        "ORDER BY o.check_result_id,o.id", (page_id,),
    )]
    records = []
    for occurrence in occurrences:
        check_id, root_id = occurrence["check_result_id"], occurrence["root_check_id"]
        own_target = target_identity(occurrence["selector"], occurrence["html"])
        root_target = target_identity(occurrence["root_selector"], occurrence["root_html"])
        links_match = (
            check_id in checks and root_id in checks and own_target in targets
            and own_target == check_targets[check_id]
            and root_target == check_targets[root_id] and root_target in targets
            and occurrence["finding_rule"] == checks[check_id]["rule_id"]
            == checks[root_id]["rule_id"]
            and occurrence["root_criterion"] == "1.4.3"
            and occurrence["page_id"] == page_id and occurrence["page_url"] == page_url
            and measured_low_pair(json.loads(occurrence["detail"] or "{}"))
        )
        records.append({
            "occurrence_id": occurrence["id"], "check_result_id": check_id,
            "finding_id": occurrence["finding_id"], "root_check_result_id": root_id,
            "selector": occurrence["selector"], "target_identity": own_target,
            "same_target_and_canonical_links": links_match,
        })
    identity_checks = {
        "exact_two_measured_target_checks": Counter(check_targets.values())
        == Counter({"parent": 1, "child": 1}) and all(check_measurements.values()),
        "exact_two_own_target_occurrences": Counter(row["target_identity"] for row in records)
        == Counter({"parent": 1, "child": 1}),
        "each_check_has_exactly_one_occurrence": Counter(row["check_result_id"] for row in records)
        == Counter(checks.keys()),
        "occurrence_ids_unique": len({row["occurrence_id"] for row in records}) == len(records),
        "own_check_and_root_finding_links_match": bool(records)
        and all(row["same_target_and_canonical_links"] for row in records),
        "target_resolution_without_error": not errors,
    }
    return {
        "numbered_contrast_failed_checks": len(checks),
        "numbered_contrast_findings": len({row["finding_id"] for row in records}),
        "numbered_contrast_persisted_occurrences": len(records),
        "numbered_contrast_identity_checks": identity_checks,
        "numbered_contrast_target_records": records,
        "numbered_contrast_resolution_errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=Path("src"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phase", choices=["baseline", "current"], required=True)
    args = parser.parse_args()
    source = args.source_root.resolve()
    sys.path.insert(0, str(source))
    from playwright.sync_api import sync_playwright

    import a11y_audit
    from a11y_audit.checks import keyboard
    from a11y_audit.checks.axe_runner import run_axe
    from a11y_audit.checks.contrast import check_contextual_contrast
    from a11y_audit.checks.extended import check_forms_and_input_assistance
    from a11y_audit.config import AppConfig
    from a11y_audit.db import repo
    from a11y_audit.db.models import init_db

    imported = Path(a11y_audit.__file__).resolve()
    if source not in imported.parents:
        raise RuntimeError(f"Wrong source imported: {imported}")
    args.output.mkdir(parents=True, exist_ok=False)
    markup = (
        '<!doctype html><html lang="en"><head><title>Engineering detection fixture</title>'
        "<style>body{background:white;color:black}button{width:84px;height:32px}</style>"
        "</head><body><main><h1>Detection fixture</h1>"
        + "".join(f'<button id="empty-{i}"></button>' for i in range(27))
        + '<input id="newsletter" type="email" aria-label="Email address for newsletter">'
        '<input id="unlabeled" type="text">'
        '<label for="duplicate">Duplicated ID label</label>'
        '<input id="duplicate" aria-label="First correct name">'
        '<input id="duplicate" aria-label="Second correct name">'
        '<div class="radio-card" style="color:#eee;background:#fff">/01 '
        "<span>Delhi office</span></div>"
        '<img id="informative" src="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' '
        "width='80' height='80'%3E%3Cpath fill='blue' d='M0 0h80v80H0z'/%3E%3C/svg%3E\">"
        '<img id="decorative" alt="" src="data:image/svg+xml,%3Csvg '
        "xmlns='http://www.w3.org/2000/svg' width='8' height='8'/%3E\">"
        "</main></body></html>"
    )
    keyboard_markup = (
        '<!doctype html><html lang="en"><head><title>Keyboard fixture</title>'
        "</head><body>"
        + "".join(f'<button id="k{i}">Action {i}</button>' for i in range(305))
        + "</body></html>"
    )
    fixtures = {
        "https://benchmark.test/detection": markup,
        "https://benchmark.test/keyboard": keyboard_markup,
    }
    fixture_hash = hashlib.sha256(json.dumps(fixtures, sort_keys=True).encode()).hexdigest()
    for index, content in enumerate(fixtures.values()):
        (args.output / f"fixture-{index}.html").write_text(content, encoding="utf-8")
    source_hashes = {
        str(p.relative_to(source)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((source / "a11y_audit").rglob("*.py"))
    }
    conn = init_db(args.output / "benchmark.db")
    config = AppConfig()
    started = perf_counter()
    metrics = {}
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True)
            try:
                with browser.new_context(viewport={"width": 1280, "height": 720}) as context:

                    def fulfill(route):
                        content = fixtures.get(route.request.url)
                        if content is None:
                            route.abort()
                        else:
                            route.fulfill(status=200, content_type="text/html", body=content)

                    context.route("**/*", fulfill)
                    page = context.new_page()
                    url = next(iter(fixtures))
                    page.goto(url)
                    scan = repo.create_scan(conn, list(fixtures), {}, str(args.output))
                    pid = repo.create_page(conn, scan, url)
                    checks = run_axe(page, conn, pid, incomplete_cap=20)
                    buttons = [
                        r for r in checks if r["rule_id"] == "button-name" and r["result"] == "FAIL"
                    ]
                    metrics["button_name_detections"] = len(buttons)
                    metrics["button_name_selectors"] = sorted(r["selector"] for r in buttons)
                    metrics["button_name_persisted_occurrences"] = conn.execute(
                        "SELECT COUNT(*) FROM finding_occurrences o JOIN findings f "
                        "ON f.id=o.finding_id WHERE f.rule_id='button-name'"
                    ).fetchone()[0]
                    metrics["newsletter_missing_name"] = any(
                        r["rule_id"] in {"label", "aria-input-field-name"}
                        and r["result"] == "FAIL"
                        and r.get("selector") == "#newsletter"
                        for r in checks
                    )
                    metrics["unlabeled_neighbor_detected"] = any(
                        r["rule_id"] == "label"
                        and r["result"] == "FAIL"
                        and r.get("selector") == "#unlabeled"
                        for r in checks
                    )
                    metrics["image_missing_alt_detected"] = any(
                        r["rule_id"] == "image-alt"
                        and r["result"] == "FAIL"
                        and r.get("selector") == "#informative"
                        for r in checks
                    )
                    metrics["decorative_empty_alt_failed"] = any(
                        r["rule_id"] == "image-alt"
                        and r["result"] == "FAIL"
                        and r.get("selector") == "#decorative"
                        for r in checks
                    )
                    metrics["duplicate_selector_matches"] = page.locator("#duplicate").count()
                    check_contextual_contrast(page, conn, pid)
                    metrics.update(_numbered_contrast_metrics(page, conn, pid, url))
                    form = check_forms_and_input_assistance(page)
                    metrics["form_check_outcomes"] = {r["rule_id"]: r["result"] for r in form}
                    page.goto("https://benchmark.test/keyboard")
                    # Keep actual Tab navigation. Pixel sampling is not this case's target.
                    original_capture = keyboard._capture_focus_frame
                    keyboard._capture_focus_frame = lambda _page: None
                    try:
                        traversed = keyboard.check_keyboard(page)
                    finally:
                        keyboard._capture_focus_frame = original_capture
                    reachability = next(
                        r for r in traversed if r["rule_id"] == "keyboard-reachable"
                    )
                    metrics["bounded_keyboard_outcome"] = reachability["result"]
                    metrics["bounded_keyboard_detail"] = reachability.get("detail")
                    metrics["browser_version"] = browser.version
            finally:
                browser.close()
        conn.commit()
    finally:
        conn.close()
    metrics["runtime_seconds"] = round(perf_counter() - started, 4)
    expected = {
        "button_name_detections": 27,
        "button_name_persisted_occurrences": 27,
        "newsletter_missing_name": False,
        "unlabeled_neighbor_detected": True,
        "image_missing_alt_detected": True,
        "decorative_empty_alt_failed": False,
        "duplicate_selector_matches": 2,
        "bounded_keyboard_outcome": "NEEDS_REVIEW",
    }
    assertions = {
        key: {"expected": value, "actual": metrics[key], "passed": metrics[key] == value}
        for key, value in expected.items()
    }
    assertions["numbered_contrast_retained"] = {
        "passed": metrics["numbered_contrast_persisted_occurrences"] == 2
        and all(metrics["numbered_contrast_identity_checks"].values()),
        "expected": "Both measured target occurrences retained, with grouping allowed",
        "actual": metrics["numbered_contrast_persisted_occurrences"],
    }
    payload = {
        "schema_version": 1,
        "phase": args.phase,
        "fixture_hash": fixture_hash,
        "source_path": str(imported),
        "source_hashes": source_hashes,
        "fixture_urls": list(fixtures),
        "viewport": {"width": 1280, "height": 720},
        "shared_configuration": {"axe_incomplete_cap_per_rule": 20},
        "configuration_defaults": config.model_dump(),
        "metrics": metrics,
        "assertions": assertions,
        "ai_provider_calls": 0,
        "ground_truth_status": "Engineering-authored regression expectations; "
        "no independent human adjudication",
        "accuracy_metrics": None,
        "limitations": [
            "Controlled synthetic DOM; no production accuracy estimate.",
            "Focus pixels intentionally unavailable in the traversal-cap case.",
            "Engine/rule changes are the treatment under test; production "
            "scan comparability must still reject changed fingerprints.",
        ],
    }
    (args.output / "results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "phase": args.phase,
                "metrics": {
                    k: v
                    for k, v in metrics.items()
                    if k not in {"bounded_keyboard_detail", "button_name_selectors"}
                },
                "passed_assertions": sum(a["passed"] for a in assertions.values()),
                "assertions": len(assertions),
            }
        )
    )
    return int(args.phase == "current" and not all(a["passed"] for a in assertions.values()))


if __name__ == "__main__":
    raise SystemExit(main())
