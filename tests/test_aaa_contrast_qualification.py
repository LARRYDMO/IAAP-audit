"""Actual enhanced axe failures must receive the same safe rendered qualification as AA."""

import base64
import json
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright

from a11y_audit.ai.schemas import EvidencePacket
from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.checks.contrast import qualify_contrast_target
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.evidence.packet import enrich_page_findings_evidence
from a11y_audit.remediation.colors import contrast_color_proposal, contrast_ratio
from a11y_audit.remediation.templates import regenerate_scan_remediations
from a11y_audit.report.action_guide import build_action_guide


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        instance = playwright.chromium.launch(headless=True)
        yield instance
        instance.close()


def _record_actual_aaa_failure(
    browser, tmp_path: Path, large: bool, both: bool = False, aa: bool = False,
):
    url = "https://contrast.example.invalid/visitor-information"
    foreground = "#999999" if aa else "#888888" if large else "#707070"
    markup = (
        '<!doctype html><html lang="en"><head><title>Visitor information</title></head>'
        '<body style="background:white;color:#111"><main><h1>Visitor information</h1>'
        f'<p id="target" style="font-size:{24 if large else 16}px;'
        f'color:{foreground};background:white">'
        'Recorded visitor information text</p>'
        + ('<p id="large" style="font-size:24px;color:#888888;background:white">'
           'Large visitor information text</p>' if both else '')
        + '</main></body></html>'
    )
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.fulfill(
        status=200, content_type="text/html", body=markup,
    ) if route.request.url == url else route.abort())
    page = context.new_page()
    page.goto(url)
    conn = init_db(tmp_path / "aaa-qualification.db")
    scan_id = repo.create_scan(conn, [url], {"wcag_level": "AAA"}, str(tmp_path))
    page_id = repo.create_page(conn, scan_id, url)
    run_axe(page, conn, page_id, wcag_level="AAA")
    finding = conn.execute(
        "SELECT f.id,fo.selector,fo.check_result_id,cr.detail FROM finding_occurrences fo "
        "JOIN findings f ON f.id=fo.finding_id JOIN check_results cr ON cr.id=fo.check_result_id "
        "WHERE cr.rule_id=? AND fo.selector='#target'",
        ("color-contrast" if aa else "color-contrast-enhanced",),
    ).fetchone()
    assert finding is not None
    assert conn.execute(
        "SELECT COUNT(*) FROM check_results WHERE rule_id='color-contrast' AND result='FAIL'",
    ).fetchone()[0] == (1 if aa else 0)
    return context, page, conn, scan_id, page_id, finding


def test_real_deduplicated_aaa_targets_keep_their_own_thresholds_colors_and_qualification(
    browser, tmp_path: Path,
):
    context, page, conn, _, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False, both=True,
    )
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM findings WHERE rule_id='color-contrast-enhanced'",
        ).fetchone()[0] == 1
        occurrences = conn.execute(
            "SELECT * FROM finding_occurrences WHERE finding_id=? ORDER BY selector",
            (finding["id"],),
        ).fetchall()
        assert len(occurrences) == 2
        assert len({row["check_result_id"] for row in occurrences}) == 2
        assert enrich_page_findings_evidence(page, conn, page_id) >= 2
        proposals = {}
        for occurrence in conn.execute(
            "SELECT fo.selector,fo.detail AS occurrence_detail,cr.detail AS current_detail "
            "FROM finding_occurrences fo JOIN check_results cr ON cr.id=fo.check_result_id "
            "WHERE fo.finding_id=?", (finding["id"],),
        ):
            detail = json.loads(occurrence["current_detail"])
            saved_occurrence = json.loads(occurrence["occurrence_detail"])
            selector = occurrence["selector"]
            expected_ratio, expected_color = (4.5, "#888888") if selector == "#large" else (
                7.0, "#707070",
            )
            assert detail["required_ratio"] == expected_ratio
            assert detail["fg_color"].lower() == expected_color
            assert detail["fix_eligible"] is True
            assert detail["remediation_selector"] == selector
            assert detail == saved_occurrence
            assert f'id="{selector[1:]}"' in detail["evidence_packet"]["target_html"]
            proposals[selector] = contrast_color_proposal(
                "color-contrast-enhanced", selector, detail,
            )
            assert proposals[selector]["required_ratio"] == expected_ratio
            assert proposals[selector]["achieved_ratio"] >= expected_ratio
        assert set(proposals) == {"#target", "#large"}
        assert (proposals["#target"]["current_foreground"]
                != proposals["#large"]["current_foreground"])
    finally:
        conn.close()
        context.close()


def test_expanded_packet_targets_have_a_bounded_page_budget(browser, tmp_path: Path, monkeypatch):
    context, page, conn, _, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False,
    )
    try:
        from a11y_audit.evidence import packet as packet_module

        targets = [dict(
            id=finding["id"], public_id="budget", rule_id="test-budget", wcag_criterion="",
            selector=f"#target-{index}", dom_snippet="", detail="{}",
            check_result_id=finding["check_result_id"], occurrence_ids=[], update_check=False,
            representative=False,
        ) for index in range(257)]
        monkeypatch.setattr(packet_module, "_page_evidence_targets", lambda *_: targets)
        captured_selectors = []

        def record_build(**kwargs):
            captured_selectors.append(kwargs["selector"])
            return EvidencePacket(
                finding_id="budget", wcag="", rule="test-budget", page_url=page.url,
                target_html="", screenshot_capture={"status": "skipped", "usable": False},
            )

        monkeypatch.setattr(packet_module, "build_evidence_packet", record_build)
        assert enrich_page_findings_evidence(page, conn, page_id) == 256
        assert captured_selectors == [f"#target-{index}" for index in range(256)]
        attempts = [json.loads(row[0]) for row in conn.execute(
            "SELECT content FROM evidence WHERE evidence_type='capture_attempt'",
        )]
        limited = [attempt for attempt in attempts if "target limit" in attempt["reason"]]
        assert len(limited) == 1
        assert limited[0]["selector"] == "#target-256"
        assert limited[0]["status"] == "SKIPPED" and limited[0]["attempted"] is False
    finally:
        conn.close()
        context.close()


def test_exact_check_rule_and_criterion_override_cross_rule_canonical_group(
    browser, tmp_path: Path,
):
    context, page, conn, _, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False,
    )
    try:
        # Canonical groups may combine related AA/AAA findings. The live target
        # still belongs to its actual enhanced check rather than the root label.
        conn.execute("UPDATE findings SET rule_id='color-contrast', wcag_criterion='1.4.3' "
                     "WHERE id=?", (finding["id"],))
        enrich_page_findings_evidence(page, conn, page_id)
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["evidence_packet"]["rule"] == "color-contrast-enhanced"
        assert detail["evidence_packet"]["wcag"] == "1.4.6"
        assert contrast_color_proposal(
            "color-contrast-enhanced", "#target", detail,
        )["required_ratio"] == 7.0
    finally:
        conn.close()
        context.close()


@pytest.mark.parametrize("contradiction", [
    "occurrence_rule", "occurrence_inner_url", "occurrence_url", "check_rule", "check_url",
])
def test_explicit_wrong_target_rule_or_page_never_receives_qualification(
    browser, tmp_path: Path, contradiction: str,
):
    context, page, conn, _, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False,
    )
    try:
        occurrence = conn.execute(
            "SELECT * FROM finding_occurrences WHERE finding_id=?", (finding["id"],),
        ).fetchone()
        own_detail = json.loads(occurrence["detail"])
        check_detail = json.loads(finding["detail"])
        if contradiction == "occurrence_rule":
            own_detail["rule_id"] = "label"
        elif contradiction == "occurrence_inner_url":
            own_detail["page_url"] = "https://other.example.invalid/"
        elif contradiction == "occurrence_url":
            conn.execute("UPDATE finding_occurrences SET page_url=? WHERE id=?",
                         ("https://other.example.invalid/", occurrence["id"]))
        elif contradiction == "check_rule":
            check_detail["rule_id"] = "label"
        else:
            check_detail["page_url"] = "https://other.example.invalid/"
        conn.execute("UPDATE finding_occurrences SET detail=? WHERE id=?",
                     (json.dumps(own_detail), occurrence["id"]))
        conn.execute("UPDATE check_results SET detail=? WHERE id=?",
                     (json.dumps(check_detail), finding["check_result_id"]))
        enrich_page_findings_evidence(page, conn, page_id)
        after = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert after == check_detail
        assert after.get("fix_eligible") is not True
        assert contrast_color_proposal("color-contrast-enhanced", "#target", after) is None
        assert json.loads(conn.execute(
            "SELECT detail FROM finding_occurrences WHERE id=?", (occurrence["id"],),
        ).fetchone()[0]) == own_detail
        attempts = [json.loads(row[0]) for row in conn.execute(
            "SELECT content FROM evidence WHERE finding_id=? AND evidence_type='capture_attempt'",
            (finding["id"],),
        )]
        assert len(attempts) == 1
        assert "contradicts its own check result" in attempts[0]["reason"]
        assert attempts[0]["attempted"] is False and attempts[0]["status"] == "SKIPPED"
    finally:
        conn.close()
        context.close()


@pytest.mark.parametrize("large,required", [(False, 7.0), (True, 4.5)])
def test_real_aaa_finding_qualification_persists_exact_enhanced_color_proposal(
    browser, tmp_path: Path, large: bool, required: float,
):
    context, page, conn, scan_id, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, large,
    )
    try:
        original = json.loads(finding["detail"])
        assert original["required_ratio"] == required
        assert "fix_eligible" not in original
        assert enrich_page_findings_evidence(page, conn, page_id) > 0
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["required_ratio"] == required
        assert detail["text_classification"] == ("large text" if large else "normal text")
        assert detail["background_kind"] == "SOLID"
        assert detail["fix_eligible"] is True
        assert detail["hit_test"] == {
            "sampled": 9, "blocked": 0, "outside_viewport": 0,
            "geometry": "client_rects", "client_rect_count": 1, "samples_per_rect": 9,
            "blockers": [], "limitation": "",
        }
        assert detail["screenshot_capture"]["usable"] is True
        # The shared qualifier uses AA size thresholds internally. They must
        # remain separate from the actual enhanced rule's recorded requirement.
        assert detail["remediation_measurement"]["required_ratio"] == (3.0 if large else 4.5)
        proposal = contrast_color_proposal("color-contrast-enhanced", "#target", detail)
        assert proposal["required_ratio"] == required
        assert contrast_ratio(
            proposal["proposed_foreground"], proposal["current_background"],
        ) >= required
        regenerate_scan_remediations(conn, scan_id, validate_with_playwright=False)
        saved = conn.execute(
            "SELECT after_code,remediation_verification FROM findings WHERE id=?", (finding["id"],),
        ).fetchone()
        stored = json.loads(saved["remediation_verification"])["contrast_proposal"]
        assert stored == proposal
        assert stored["proposed_foreground"] in saved["after_code"]
        assert stored["verification_status"] == "UNVERIFIED" and stored["source_applied"] is False
    finally:
        conn.close()
        context.close()


@pytest.mark.parametrize("unsafe_state", ["gradient", "opacity", "blocked", "ambiguous"])
def test_aaa_qualification_never_proposes_color_for_unsafe_or_ambiguous_current_state(
    browser, tmp_path: Path, unsafe_state: str,
):
    context, page, conn, scan_id, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False,
    )
    try:
        # Deliberately change the live state after the real deterministic FAIL,
        # as a late overlay/theme update can do during a production scan.
        page.evaluate("""state => {
          const target = document.querySelector('#target');
          if (state === 'gradient') target.style.backgroundImage = 'linear-gradient(white,black)';
          if (state === 'opacity') target.style.opacity = '.5';
          if (state === 'ambiguous') target.after(target.cloneNode(true));
          if (state === 'blocked') {
            const overlay = document.createElement('div');
            overlay.style.cssText = 'position:fixed;inset:0;z-index:999;background:white';
            document.body.append(overlay);
          }
        }""", unsafe_state)
        enrich_page_findings_evidence(page, conn, page_id)
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["required_ratio"] == 7.0
        assert detail.get("fix_eligible") is not True
        assert contrast_color_proposal("color-contrast-enhanced", "#target", detail) is None
        regenerate_scan_remediations(conn, scan_id, validate_with_playwright=False)
        saved = conn.execute(
            "SELECT after_code,remediation_verification FROM findings WHERE id=?", (finding["id"],),
        ).fetchone()
        assert saved["after_code"] == ""
        assert "contrast_proposal" not in json.loads(saved["remediation_verification"])
    finally:
        conn.close()
        context.close()


@pytest.mark.parametrize("large,css,changed_fact", [
    (False, "background-color:black", "background color"),
    (False, "color:#666666", "foreground color"),
    (False, "font-size:24px", "font size"),
    (True, "font-size:16px", "font size"),
    (False, "font-weight:700", "font weight"),
])
def test_real_solid_rendering_drift_preserves_failure_and_withholds_exact_repairs(
    browser, tmp_path: Path, large: bool, css: str, changed_fact: str,
):
    context, page, conn, scan_id, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, large,
    )
    try:
        original = json.loads(finding["detail"])
        html = page.locator("#target").evaluate("el => el.outerHTML")
        page.add_style_tag(content=f"#target {{{css} !important}}")
        assert page.locator("#target").evaluate("el => el.outerHTML") == html
        assert qualify_contrast_target(page, "#target")["fix_eligible"] is True
        enrich_page_findings_evidence(page, conn, page_id)
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["remediation_measurement"]["fix_eligible"] is True
        assert detail["screenshot_capture"]["usable"] is True
        assert base64.b64decode(detail["screenshot_crop_b64"]).startswith(b"\x89PNG\r\n\x1a\n")
        for key in ("fg_color", "bg_color", "font_size", "font_weight", "required_ratio",
                    "text_classification"):
            assert detail.get(key) == original.get(key)
        assert detail["fix_eligible"] is False
        assert changed_fact in detail["measurement_limitation"]
        assert "rendering changed after the recorded failure" in detail["measurement_limitation"]
        assert contrast_color_proposal("color-contrast-enhanced", "#target", detail) is None
        occurrence = conn.execute(
            "SELECT * FROM finding_occurrences WHERE finding_id=?", (finding["id"],),
        ).fetchone()
        guide = build_action_guide({
            "rule_id": "color-contrast-enhanced", "selector": "#target", "occurrences": [{
                **dict(occurrence), "rule_id": "color-contrast-enhanced", "detail": detail,
            }],
        })
        location = guide["locations"][0]
        assert not location["contrast"].get("recommended_foreground")
        assert location["source_change"] == ""
        assert detail["measurement_limitation"] in location["limitations"]
        regenerate_scan_remediations(conn, scan_id, validate_with_playwright=False)
        saved = conn.execute(
            "SELECT after_code FROM findings WHERE id=?", (finding["id"],),
        ).fetchone()
        assert saved[0] == ""
    finally:
        conn.close()
        context.close()


def test_equivalent_color_and_font_representations_do_not_create_false_state_drift():
    from a11y_audit.evidence.packet import _contrast_rendering_changes

    assert _contrast_rendering_changes(
        {"fg_color": "#707", "bg_color": "#fff", "font_size": "12pt",
         "font_weight": "normal", "text_classification": "normal text"},
        {"fg_color": "rgb(119, 0, 119)", "bg_color": "rgba(255, 255, 255, 1)",
         "font_size": "16.0px", "font_weight": "400.0"},
    ) == []


@pytest.mark.parametrize("empty", [None, ""])
def test_empty_font_fields_do_not_hide_recorded_aliases_or_large_to_normal_drift(empty):
    from a11y_audit.evidence.packet import _contrast_rendering_changes
    from a11y_audit.remediation.colors import contrast_requirement

    recorded = {"font_size": empty, "fontSize": "24px", "font_weight": empty,
                "fontWeight": "normal"}
    unchanged = {"font_size": "24px", "font_weight": "400"}
    current = {"font_size": "16px", "font_weight": "400"}
    assert contrast_requirement("color-contrast-enhanced", recorded) == 4.5
    assert contrast_requirement("color-contrast-enhanced", current) == 7
    assert _contrast_rendering_changes(recorded, unchanged) == []
    assert _contrast_rendering_changes(recorded, current) == [
        "font size", "text size classification",
    ]


def test_usable_metadata_without_actual_png_cannot_qualify_exact_color(
    browser, tmp_path: Path, monkeypatch,
):
    context, page, conn, _, page_id, finding = _record_actual_aaa_failure(
        browser, tmp_path, False,
    )
    try:
        from a11y_audit.evidence import packet as packet_module

        actual_builder = packet_module.build_evidence_packet

        def omit_payload(**kwargs):
            actual = actual_builder(**kwargs)
            assert actual.screenshot_crop_b64 and actual.screenshot_capture["usable"] is True
            return actual.model_copy(update={"screenshot_crop_b64": None})

        monkeypatch.setattr(packet_module, "build_evidence_packet", omit_payload)
        enrich_page_findings_evidence(page, conn, page_id)
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE id=?", (finding["check_result_id"],),
        ).fetchone()[0])
        assert detail["remediation_measurement"]["fix_eligible"] is True
        assert detail["screenshot_capture"]["usable"] is True
        assert detail["fix_eligible"] is False
        assert "actual target PNG capture is unavailable" in detail["measurement_limitation"]
        assert contrast_color_proposal("color-contrast-enhanced", "#target", detail) is None
    finally:
        conn.close()
        context.close()


def test_unchanged_real_aa_failure_still_gets_its_exact_qualified_color(browser, tmp_path: Path):
    context, page, conn, _, page_id, _ = _record_actual_aaa_failure(
        browser, tmp_path, False, aa=True,
    )
    try:
        enrich_page_findings_evidence(page, conn, page_id)
        detail = json.loads(conn.execute(
            "SELECT detail FROM check_results WHERE rule_id='color-contrast' AND result='FAIL'",
        ).fetchone()[0])
        assert detail["fix_eligible"] is True
        assert not detail.get("measurement_limitation")
        assert base64.b64decode(detail["screenshot_crop_b64"]).startswith(b"\x89PNG\r\n\x1a\n")
        proposal = contrast_color_proposal("color-contrast", "#target", detail)
        assert proposal["required_ratio"] == 4.5 and proposal["achieved_ratio"] >= 4.5
    finally:
        conn.close()
        context.close()
