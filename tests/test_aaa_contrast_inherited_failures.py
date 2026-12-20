"""Real pinned enhanced-contrast decisions, with one bounded multi-target AAA run."""

from __future__ import annotations

import json

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.remediation.colors import contrast_ratio


@pytest.fixture(scope="module")
def actual_run(tmp_path_factory):
    styles = {
        "normal-low": "font-size:16px;color:#41545d;background:#a9b8bf",
        "large-low": "font-size:24px;color:#aaa;background:#fff",
        "normal-between": "font-size:16px;color:#707070;background:#fff",
        "large-between": "font-size:24px;color:#888;background:#fff",
        "normal-pass": "font-size:16px;color:#000;background:#fff",
        "large-pass": "font-size:24px;color:#000;background:#fff",
        "uncertain": "font-size:16px;color:#41545d;background:linear-gradient(#fff,#000)",
    }
    markup = (
        '<!doctype html><html lang="en"><head><title>Contrast threshold fixture</title></head>'
        '<body style="background:white;color:black"><main><h1>Threshold fixture</h1>'
        + "".join(
            f'<p id="{name}" style="{style}">Recorded visitor information {name}</p>'
            for name, style in styles.items()
        )
        + '<p id="hidden" hidden style="color:#ddd;background:white">Hidden text control</p>'
        '<button disabled id="disabled" style="color:#ddd;background:white">'
        "Disabled control</button></main></body></html>"
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 1600})
        page.set_content(markup)
        folder = tmp_path_factory.mktemp("enhanced-contrast")
        conn = init_db(folder / "contrast.db")
        scan = repo.create_scan(
            conn, ["https://contrast.example.test/thresholds"], {"wcag_level": "AAA"}, str(folder)
        )
        page_id = repo.create_page(conn, scan, "https://contrast.example.test/thresholds")
        try:
            run_axe(page, conn, page_id, wcag_level="AAA")
            yield page, conn, page_id
        finally:
            conn.close()
            browser.close()


def own_nodes(conn, page, page_id, rule, selector):
    records = []
    for row in conn.execute(
        "SELECT id,result,criterion,detail FROM check_results WHERE page_id=? AND rule_id=?",
        (page_id, rule),
    ):
        detail = json.loads(row["detail"])
        for node in detail.get("nodes", []):
            target = node.get("target") or []
            if len(target) != 1 or not isinstance(target[0], str):
                continue
            same = page.evaluate(
                """([ownSelector, selector]) => {
                const own = document.querySelectorAll(ownSelector);
                const actual = document.querySelectorAll(selector);
                return own.length === 1 && actual.length === 1 && own[0] === actual[0];
            }""",
                [selector, target[0]],
            )
            if same:
                records.append((dict(row), detail, node))
    return records


def assert_own_failure(conn, page, page_id, rule, selector, required, foreground, background):
    records = own_nodes(conn, page, page_id, rule, selector)
    assert len(records) == 1, [(row["id"], row["result"]) for row, _, _ in records]
    row, detail, node = records[0]
    # Old engine gives this exact own DOM target PASS; neither alias nor rule family suffices.
    assert row["result"] == "FAIL", {"check_id": row["id"], "node": node}
    assert detail["required_ratio"] == required
    assert detail["fg_color"].lower() == foreground.lower()
    assert detail["bg_color"].lower() == background.lower()
    assert detail["contrast_ratio"] < required
    assert abs(detail["contrast_ratio"] - contrast_ratio(foreground, background)) < 0.01
    assert detail["selector_match_count"] == 1
    joined = conn.execute(
        "SELECT fo.selector,fo.page_id,fo.check_result_id FROM finding_occurrences fo "
        "JOIN findings f ON f.id=fo.finding_id WHERE fo.check_result_id=? AND f.rule_id=?",
        (row["id"], rule),
    ).fetchall()
    assert len(joined) == 1 and tuple(joined[0]) == (selector, page_id, row["id"])


@pytest.mark.parametrize(
    "selector,aa_required,aaa_required,foreground,background",
    (
        ("#normal-low", 4.5, 7, "#41545D", "#A9B8BF"),
        ("#large-low", 3, 4.5, "#aaaaaa", "#ffffff"),
    ),
)
def test_aaa_records_real_enhanced_failure_for_target_already_failing_aa(
    actual_run,
    selector,
    aa_required,
    aaa_required,
    foreground,
    background,
):
    page, conn, page_id = actual_run
    assert_own_failure(
        conn, page, page_id, "color-contrast", selector, aa_required, foreground, background
    )
    assert_own_failure(
        conn,
        page,
        page_id,
        "color-contrast-enhanced",
        selector,
        aaa_required,
        foreground,
        background,
    )


@pytest.mark.parametrize(
    "selector,required,foreground",
    (
        ("#normal-between", 7, "#707070"),
        ("#large-between", 4.5, "#888888"),
    ),
)
def test_aaa_only_failures_keep_normal_and_large_thresholds(
    actual_run, selector, required, foreground
):
    page, conn, page_id = actual_run
    assert_own_failure(
        conn, page, page_id, "color-contrast-enhanced", selector, required, foreground, "#ffffff"
    )
    aa = own_nodes(conn, page, page_id, "color-contrast", selector)
    assert len(aa) == 1 and aa[0][0]["result"] == "PASS"


@pytest.mark.parametrize("selector", ("#normal-pass", "#large-pass"))
def test_above_aaa_passes_and_exempt_controls_are_not_fabricated_failures(actual_run, selector):
    page, conn, page_id = actual_run
    records = own_nodes(conn, page, page_id, "color-contrast-enhanced", selector)
    assert len(records) == 1 and records[0][0]["result"] == "PASS"
    # Test-only observation of pinned internals; production uses only public axe APIs.
    options = page.evaluate("axe._audit.checks['color-contrast-enhanced'].options")
    for key, value in {
        "ignoreUnicode": True,
        "ignoreLength": False,
        "ignorePseudo": False,
        "boldValue": 700,
        "boldTextPt": 14,
        "largeTextPt": 18,
        "pseudoSizeThreshold": 0.25,
        "shadowOutlineEmMax": 0.1,
        "textStrokeEmMin": 0.03,
    }.items():
        assert options[key] == value
    for row in conn.execute(
        "SELECT detail FROM check_results WHERE page_id=? "
        "AND rule_id='color-contrast-enhanced' AND result='FAIL'",
        (page_id,),
    ):
        for node in json.loads(row["detail"]).get("nodes", []):
            assert node["target"] not in (["#hidden"], ["#disabled"])


def test_unknown_background_remains_review_without_conclusive_false_pass(actual_run):
    page, conn, page_id = actual_run
    records = own_nodes(conn, page, page_id, "color-contrast-enhanced", "#uncertain")
    assert len(records) == 1
    assert records[0][0]["result"] == "NEEDS_REVIEW", records[0][2]
    assert (
        conn.execute(
            "SELECT COUNT(*) FROM finding_occurrences fo JOIN findings f ON f.id=fo.finding_id "
            "WHERE f.rule_id='color-contrast-enhanced' AND fo.selector='#uncertain'"
        ).fetchone()[0]
        == 0
    )


def test_aa_profile_after_aaa_retains_only_its_own_thresholds(actual_run):
    page, conn, page_id = actual_run
    aa = run_axe(page, conn, page_id, wcag_level="AA")
    assert aa and not any(row["criterion"] == "1.4.6" for row in aa)
    targets = [
        row for row in aa if row["rule_id"] == "color-contrast" and row["selector"] == "#normal-low"
    ]
    assert len(targets) == 1 and targets[0]["result"] == "FAIL"
    detail = json.loads(
        conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (targets[0]["check_result_id"],)
        ).fetchone()[0]
    )
    assert detail["required_ratio"] == 4.5
