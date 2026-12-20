"""AAA is an explicit, evidence-backed extension of the unchanged AA profile."""

import json
from pathlib import Path

import pytest
import yaml
from api.routes.scans import StartScanIn
from playwright.sync_api import sync_playwright
from pydantic import ValidationError
from typer.testing import CliRunner

from a11y_audit.checks.aaa import check_aaa
from a11y_audit.checks.axe_runner import _extract_axe_contrast_evidence, run_axe
from a11y_audit.checks.target_size import check_target_size
from a11y_audit.cli import app
from a11y_audit.config import AppConfig
from a11y_audit.coverage.matrix import build_matrix, load_criteria, wcag_level_for_scan
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.report.catalogue import build_criterion_results, load_criteria_catalogue

AAA_IDS = {
    "1.2.6", "1.2.7", "1.2.8", "1.2.9", "1.3.6", "1.4.6", "1.4.7", "1.4.8",
    "1.4.9", "2.1.3", "2.2.3", "2.2.4", "2.2.5", "2.2.6", "2.3.2", "2.3.3",
    "2.4.8", "2.4.9", "2.4.10", "2.4.12", "2.4.13", "2.5.5", "2.5.6", "3.1.3",
    "3.1.4", "3.1.5", "3.1.6", "3.2.5", "3.3.5", "3.3.6", "3.3.9",
}


@pytest.fixture(scope="module")
def browser():
    """Use actual Chromium for rule thresholds and rendered measurements."""
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch()
        yield instance
        instance.close()


def _database(tmp_path: Path, level: str = "AA"):
    conn = init_db(tmp_path / "aaa.db")
    scan_id = repo.create_scan(
        conn, ["https://example.test/"], {"wcag_level": level}, str(tmp_path),
    )
    page_id = repo.create_page(conn, scan_id, "https://example.test/")
    conn.execute("UPDATE pages SET status='completed', render_quality='OK' WHERE id=?", (page_id,))
    conn.commit()
    return conn, scan_id, page_id


def test_default_aa_and_complete_explicit_aaa_inventory():
    aa, aaa = load_criteria(), load_criteria(wcag_level="AAA")
    assert len(aa) == 55
    assert len(aaa) == 86
    assert {c["id"] for c in aaa if c["level"] == "AAA"} == AAA_IDS
    assert {c["id"] for c in aaa} - {c["id"] for c in aa} == AAA_IDS
    assert "4.1.1" not in {c["id"] for c in aaa}
    assert len({c["id"] for c in aaa}) == 86
    assert AppConfig().wcag_level == "AA"
    assert StartScanIn(target_url="https://example.test").wcag_level == "AA"
    assert StartScanIn(target_url="https://example.test", wcag_level="AAA").wcag_level == "AAA"
    with pytest.raises(ValidationError):
        AppConfig(wcag_level="incorrect")
    with pytest.raises(ValidationError):
        StartScanIn(target_url="https://example.test", wcag_level="incorrect")


def test_aaa_catalogue_has_requirements_evidence_and_actionable_fixes():
    assert len(load_criteria_catalogue()) == 55
    entries = load_criteria_catalogue("AAA")
    assert len(entries) == 86
    aaa = {row["id"]: row for row in entries if row["level"] == "AAA"}
    assert set(aaa) == AAA_IDS
    for row in aaa.values():
        assert row["requires"] and row["fix_pattern"] and len(row["manual_checks"]) >= 2
        assert row["source_url"].startswith("https://www.w3.org/TR/WCAG22/#")
        assert row["understanding_url"].startswith("https://www.w3.org/WAI/WCAG22/Understanding/")
        assert row["automation_limits"]
    assert "7:1" in aaa["1.4.6"]["requires"]
    assert "44" in aaa["2.5.5"]["requires"]
    assert "spacing alone" in aaa["2.5.5"]["manual_checks"][0].lower()


def test_matrix_infers_saved_target_and_never_passes_unimplemented_aaa(tmp_path):
    conn, scan_id, page_id = _database(tmp_path, "AAA")
    try:
        repo.add_check_result(conn, page_id, "image-alt", "PASS", criterion="1.1.1")
        matrix = build_matrix(conn, scan_id)
        assert wcag_level_for_scan(conn, scan_id) == "AAA"
        assert len(matrix) == 86
        aaa = {row["criterion"]: row for row in matrix if row["level"] == "AAA"}
        assert set(aaa) == AAA_IDS
        assert all(row["audit_outcome"] == "NOT_TESTED" for row in aaa.values())
        assert all(row["manual_review_needed"] == "YES" for row in aaa.values())
        assert aaa["1.2.6"]["capability"] == "MANUAL"
        assert len(build_matrix(conn, scan_id, wcag_level="AA")) == 55
    finally:
        conn.close()


def test_historical_scans_keep_aa_scope(tmp_path):
    conn, scan_id, _page_id = _database(tmp_path)
    try:
        conn.execute("UPDATE scans SET config_json='{}' WHERE id=?", (scan_id,))
        assert wcag_level_for_scan(conn, scan_id) == "AA"
        assert len(build_matrix(conn, scan_id)) == 55
    finally:
        conn.close()


def test_report_criterion_results_respect_target_and_untested_status():
    arguments = dict(findings=[], checks=[], pages=[], document_audits=[],
                     manual_review_queue=[], reconciliation_rows=[])
    assert len(build_criterion_results(**arguments)) == 55
    aaa = build_criterion_results(**arguments, wcag_level="AAA")
    assert len(aaa) == 86
    assert all(c["verdict"] == "NOT_TESTED" for c in aaa if c["level"] == "AAA")


@pytest.mark.parametrize("large", [False, True])
def test_real_axe_aaa_enhanced_contrast_is_stricter_than_aa(browser, tmp_path, large):
    conn, scan_id, page_id = _database(tmp_path, "AAA")
    page = browser.new_page()
    color, size, required = ("#888888", "24px", 4.5) if large else ("#707070", "16px", 7.0)
    try:
        page.set_content(
            '<html lang="en"><head><title>Contrast test</title></head><body>'
            f'<main><p id="sample" style="color:{color};background:white;font-size:{size}">'
            'Important information for the visitor</p></main></body></html>'
        )
        aa = run_axe(page, conn, page_id)
        assert not any(row["criterion"] == "1.4.6" for row in aa)
        assert not any(row["rule_id"] == "color-contrast" and row["result"] == "FAIL" for row in aa)
        aaa = run_axe(page, conn, page_id, wcag_level="AAA")
        enhanced = [row for row in aaa if row["rule_id"] == "color-contrast-enhanced"
                    and row["result"] == "FAIL"]
        assert len(enhanced) == 1 and enhanced[0]["criterion"] == "1.4.6"
        saved = conn.execute("SELECT detail FROM check_results WHERE id=?",
                             (enhanced[0]["check_result_id"],)).fetchone()
        detail = json.loads(saved["detail"])
        assert detail["required_ratio"] == required
        assert detail["contrast_ratio"] < required
        assert detail["selector_match_count"] == 1
        assert len(build_matrix(conn, scan_id)) == 86
    finally:
        page.close()
        conn.close()


def test_real_measured_aaa_size_has_no_aa_spacing_exception(browser):
    page = browser.new_page()
    try:
        page.set_content('<button id="small" style="width:32px;height:32px">Go</button>')
        aa = check_target_size(page)
        aaa = check_aaa(page)
        assert aa and not any(row["result"] == "FAIL" for row in aa)
        target = next(row for row in aaa if row["rule_id"] == "target-size-enhanced")
        assert target["result"] == "NEEDS_REVIEW"
        assert target["detail"]["target_measurements"]["width"] == 32
        assert target["detail"]["target_measurements"]["required_width"] == 44
        assert "Spacing alone is not" in target["detail"]["recommendation"]
    finally:
        page.close()


def test_real_axe_aaa_refresh_reports_both_criteria(browser, tmp_path):
    conn, _scan_id, page_id = _database(tmp_path, "AAA")
    page = browser.new_page()
    try:
        page.set_content(
            '<html lang="en"><head><title>Refresh test</title>'
            '<meta http-equiv="refresh" content="72001"></head>'
            '<body><main><h1>Long refresh interval</h1><p>Important content.</p></main>'
            '</body></html>'
        )
        aa = run_axe(page, conn, page_id)
        assert not any(row["rule_id"] == "meta-refresh-no-exceptions" for row in aa)
        assert not any(row["rule_id"] == "meta-refresh" and row["result"] == "FAIL"
                       for row in aa)
        aaa = run_axe(page, conn, page_id, wcag_level="AAA")
        refresh = [row for row in aaa if row["rule_id"] == "meta-refresh-no-exceptions"
                   and row["result"] == "FAIL"]
        assert {row["criterion"] for row in refresh} == {"2.2.4", "3.2.5"}
    finally:
        page.close()
        conn.close()


def test_aaa_inline_standalone_links_and_browser_accessible_names(browser):
    page = browser.new_page()
    try:
        page.set_content('''
          <style>a{display:inline-block;width:32px;height:32px}</style>
          <p>Read our <a id="inline" href="/policy">policy</a> before proceeding.</p>
          <p><a id="alone" href="/news">Read more</a></p>
          <a id="named" href="/year" aria-label="Download annual report 2026">Download</a>
          <button id="large" style="width:44px;height:44px">Save</button>
          <button id="hidden" style="display:none;width:10px;height:10px">Hidden</button>
        ''')
        rows = check_aaa(page)
        targets = {r["selector"]: r for r in rows if r["rule_id"] == "target-size-enhanced"}
        assert targets["#inline"]["result"] == "NOT_APPLICABLE"
        assert targets["#alone"]["result"] == "NEEDS_REVIEW"
        assert targets["#large"]["result"] == "PASS"
        assert "#hidden" not in targets
        reviews = [r for r in rows if r["rule_id"] == "link-purpose-only"]
        assert [r["selector"] for r in reviews] == ["#alone"]
        assert reviews[0]["detail"]["accessible_name_source"] == "browser_ax"
        assert all("data-a11y-" not in r["detail"]["html"] for r in rows)
        assert page.evaluate("document.querySelectorAll('#alone').length") == 1
    finally:
        page.close()


def test_missing_aaa_measurement_does_not_become_pass(browser):
    page = browser.new_page()
    try:
        page.set_content('<p>Static content, no pointer targets</p>')
        rows = check_aaa(page)
        assert len(rows) == 1 and rows[0]["result"] == "NOT_APPLICABLE"
    finally:
        page.close()


def test_rendered_aaa_review_targets_and_observations_survive_database_storage(browser, tmp_path):
    """Review rows retain the exact locator even though no failure finding is created."""
    conn, _scan_id, page_id = _database(tmp_path, "AAA")
    page = browser.new_page()
    try:
        page.set_content('''
          <style>
            #small { width:32px; height:32px; }
            #purpose { display:inline-block; width:28px; height:30px; }
          </style>
          <button id="small">Save</button>
          <a id="purpose" href="/news">Read more</a>
        ''')
        returned = check_aaa(page, conn, page_id)
        saved = conn.execute(
            "SELECT rule_id,criterion,result,confidence,detail FROM check_results WHERE page_id=?",
            (page_id,),
        ).fetchall()
        details = {}
        for row in saved:
            detail = json.loads(row["detail"])
            details[(row["rule_id"], detail["selector"])] = detail
            assert row["result"] == "NEEDS_REVIEW" and row["confidence"] is None
            assert row["criterion"] == (
                "2.5.5" if row["rule_id"] == "target-size-enhanced" else "2.4.9"
            )
        assert set(details) == {
            ("target-size-enhanced", "#small"),
            ("target-size-enhanced", "#purpose"),
            ("link-purpose-only", "#purpose"),
        }
        for row in returned:
            assert row["detail"] == details[(row["rule_id"], row["selector"])]
        for selector, width, height in [("#small", 32, 32), ("#purpose", 28, 30)]:
            target = details[("target-size-enhanced", selector)]
            assert target["target_measurements"]["width"] == width
            assert target["target_measurements"]["height"] == height
            assert target["target_measurements"]["required_width"] == 44
            assert target["observed_condition"] == (
                f"Measured target is {width} by {height} CSS pixels."
            )
            assert page.locator(selector).count() == target["selector_match_count"] == 1
        link = details[("link-purpose-only", "#purpose")]
        assert link["accessible_name"] == link["visible_text"] == "Read more"
        assert link["observed_condition"] == "Observed accessible name: Read more."
        assert 'id="purpose"' in link["html"]
        assert conn.execute("SELECT COUNT(*) FROM findings").fetchone()[0] == 0
    finally:
        page.close()
        conn.close()


def test_enhanced_contrast_parser_keeps_aa_and_aaa_thresholds_separate():
    node = {"any": [{"id": "color-contrast", "data": {
        "expectedContrastRatio": "4.5:1", "contrastRatio": 3.54,
    }}]}
    assert _extract_axe_contrast_evidence(node)["required_ratio"] == 4.5
    assert _extract_axe_contrast_evidence(node, enhanced=True)["required_ratio"] == 4.5
    node["any"][0]["data"]["expectedContrastRatio"] = "7:1"
    assert _extract_axe_contrast_evidence(node, enhanced=True)["required_ratio"] == 7.0


def test_cli_exposes_level_and_rejects_invalid_targets():
    runner = CliRunner()
    assert "--wcag-level" in runner.invoke(app, ["scan", "--help"]).stdout
    result = runner.invoke(app, ["scan", "https://example.test", "--wcag-level", "invalid"])
    assert result.exit_code != 0
    assert "Choose AA or AAA" in result.output


def test_aaa_inventory_matches_catalogue_titles_levels_and_anchors():
    inventory = yaml.safe_load(Path("config/wcag22_aaa_criteria.yaml").read_text(encoding="utf-8"))
    catalogue = {c["id"]: c for c in load_criteria_catalogue("AAA") if c["level"] == "AAA"}
    for row in inventory["criteria"]:
        assert row["title"] == catalogue[row["id"]]["title"]
        assert row["source_url"] == catalogue[row["id"]]["source_url"]
        assert row["level"] == catalogue[row["id"]]["level"] == "AAA"
