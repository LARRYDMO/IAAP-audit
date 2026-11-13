"""Controlled engineering regression benchmark; no human accuracy labels are implied.

Run the same harness with an archived source root and the current source root.
All content is fulfilled locally; no external website or provider is contacted.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from time import perf_counter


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
                    contrast = check_contextual_contrast(page, conn, pid)
                    metrics["numbered_contrast_failed_checks"] = sum(
                        r["result"] == "FAIL" for r in contrast
                    )
                    metrics["numbered_contrast_findings"] = conn.execute(
                        "SELECT COUNT(*) FROM findings WHERE rule_id='contextual-contrast'"
                    ).fetchone()[0]
                    metrics["numbered_contrast_persisted_occurrences"] = conn.execute(
                        "SELECT COUNT(*) FROM finding_occurrences o JOIN findings f "
                        "ON f.id=o.finding_id WHERE f.rule_id='contextual-contrast'"
                    ).fetchone()[0]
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
        "passed": metrics["numbered_contrast_persisted_occurrences"] == 2,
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
