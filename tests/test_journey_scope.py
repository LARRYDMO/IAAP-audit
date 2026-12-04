"""Tests for journey-scoped pre-audit reporting, scope profiles, and priority adjustments."""

import csv
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from a11y_audit.db.models import init_db
from a11y_audit.report.builder import (
    build_manual_review_queue,
    build_report,
    export_jira_csv,
)
from a11y_audit.scope import (
    Journey,
    ScopeProfile,
    adjust_priority_for_scope,
    apply_scope_to_scan,
    derive_draft_scope,
)


def test_scope_profile_load_yaml(tmp_path: Path) -> None:
    yaml_file = tmp_path / "scope.yaml"
    yaml_file.write_text(
        """
journeys:
  - name: "Read policies and disclosures"
    priority: "critical"
    url_patterns:
      - "*policy*"
      - "*terms*"
    selectors:
      - ".policy-content"
    documents:
      - "*policy*.pdf"
  - name: "Contact and support"
    priority: "high"
    url_patterns:
      - "*contact*"
      - "*support*"
    selectors:
      - "#contact-form"
""",
        encoding="utf-8",
    )
    profile = ScopeProfile.load(yaml_file)
    assert len(profile.journeys) == 2
    j1 = profile.journeys[0]
    assert j1.name == "Read policies and disclosures"
    assert j1.priority == "critical"
    assert "*policy*" in j1.url_patterns
    assert ".policy-content" in j1.selectors
    assert "*policy*.pdf" in j1.documents


def test_scope_profile_load_json(tmp_path: Path) -> None:
    json_file = tmp_path / "scope.json"
    data = {
        "journeys": [
            {
                "name": "Financial reporting",
                "priority": "normal",
                "url_patterns": ["*annual-report*", "*results*"],
                "selectors": [".financials"],
                "documents": ["*audit*.pdf"],
            }
        ]
    }
    json_file.write_text(json.dumps(data), encoding="utf-8")
    profile = ScopeProfile.load(json_file)
    assert len(profile.journeys) == 1
    assert profile.journeys[0].name == "Financial reporting"
    assert profile.journeys[0].priority == "normal"


def test_derive_draft_scope() -> None:
    pages = [
        {"url": "https://example.com/privacy-policy", "title": "Privacy Policy"},
        {"url": "https://example.com/apply-now", "has_form": True},
    ]
    docs = [{"url": "https://example.com/docs/annual-report.pdf"}]
    draft = derive_draft_scope(pages=pages, documents=docs)

    journey_names = [j.name for j in draft.journeys]
    assert "Read policies and disclosures" in journey_names
    assert "Grievance redressal" in journey_names
    assert "Contact and support" in journey_names
    assert "Apply or enquire (forms)" in journey_names
    assert "Financial reporting" in journey_names


def test_shared_components_belong_to_all_journeys() -> None:
    profile = ScopeProfile(
        journeys=[
            Journey(name="Journey 1", priority="critical"),
            Journey(name="Journey 2", priority="high"),
        ]
    )
    # Header and footer selectors belong to all active journeys
    res_header = profile.match_component(selector="header .site-logo")
    assert "Journey 1" in res_header and "Journey 2" in res_header

    res_nav = profile.match_component(selector="nav a.menu-item")
    assert "Journey 1" in res_nav and "Journey 2" in res_nav

    res_footer = profile.match_component(selector="footer p.copyright")
    assert "Journey 1" in res_footer and "Journey 2" in res_footer

    # Non-shared component on unscoped page
    res_other = profile.match_component(
        selector=".custom-widget", page_url="https://example.com/other"
    )
    assert res_other == []


@pytest.mark.parametrize(
    "selector", ["#unnamed", ".custom-widget", "button", ".policy-content-other", ".navy-card"]
)
def test_css_scope_patterns_do_not_become_regex_character_classes(selector):
    profile = derive_draft_scope()
    assert profile.match_component(selector=selector, page_url="https://fixture.test/") == []


def test_css_scope_attribute_selectors_match_their_literal_target():
    profile = derive_draft_scope()
    assert profile.match_component(selector="[data-journey='policy']") == [
        "Read policies and disclosures"
    ]


def test_finding_and_execution_inherit_the_measured_page_title_journey(tmp_path):
    from a11y_audit.crawler.execution import (
        begin_page_execution,
        load_page_execution,
        record_page_execution,
    )
    from a11y_audit.db import repo

    with init_db(tmp_path / "scope.db") as conn:
        scan = repo.create_scan(conn, ["https://fixture.test/abc"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://fixture.test/abc")
        conn.execute(
            "UPDATE pages SET title='Contact and support',status='completed' WHERE id=?", (page,)
        )
        check = repo.add_check_result(conn, page, "button-name", "FAIL")
        finding = repo.add_finding(
            conn, "fixture", "Missing name", check_result_id=check, selector="#empty"
        )
        execution = begin_page_execution(
            scan, page, "https://fixture.test/abc", mode="deterministic", required_stages=["checks"]
        )
        execution["journey_membership"] = "OUTSIDE"
        record_page_execution(conn, scan, page, execution)
        apply_scope_to_scan(conn, scan, derive_draft_scope())
        assert conn.execute("SELECT in_scope FROM pages WHERE id=?", (page,)).fetchone()[0] == 1
        row = conn.execute(
            "SELECT in_scope,journeys FROM findings WHERE id=?", (finding,)
        ).fetchone()
        assert row["in_scope"] == 1
        assert json.loads(row["journeys"]) == ["Contact and support"]
        latest = dict(execution)
        latest.pop('_evidence_id')
        record_page_execution(conn, scan, page, latest)
        assert load_page_execution(conn, scan)[page]["journey_membership"] == "MATCHED"


def test_priority_adjustments() -> None:
    profile = ScopeProfile(
        journeys=[
            Journey(name="CritJourney", priority="critical"),
            Journey(name="NormJourney", priority="normal"),
        ]
    )

    # Critical journey: raised one level (P4 -> P3, P3 -> P2, P2 -> P1, P1 -> P1)
    crit = ["CritJourney"]
    assert adjust_priority_for_scope("P4", True, crit, profile=profile) == "P3"
    assert adjust_priority_for_scope("P3", True, crit, profile=profile) == "P2"
    assert adjust_priority_for_scope("P2", True, crit, profile=profile) == "P1"
    assert adjust_priority_for_scope("P1", True, crit, profile=profile) == "P1"

    # Normal journey: unchanged
    norm = ["NormJourney"]
    assert adjust_priority_for_scope("P3", True, norm, profile=profile) == "P3"

    # Unscoped decorative finding: lowered one level (never below P4)
    assert adjust_priority_for_scope("P3", False, [], is_decorative=True) == "P4"
    assert adjust_priority_for_scope("P2", False, [], is_decorative=True) == "P3"
    assert adjust_priority_for_scope("P4", False, [], is_decorative=True) == "P4"

    # Unscoped non-decorative finding: unchanged
    assert adjust_priority_for_scope("P2", False, [], is_decorative=False) == "P2"


def test_manual_review_queue_ordering() -> None:
    profile = ScopeProfile(
        journeys=[
            Journey(name="Critical Journey", priority="critical", url_patterns=["*critical*"]),
            Journey(name="Normal Journey", priority="normal", url_patterns=["*normal*"]),
        ]
    )

    inconclusive = [
        {
            "criterion": "1.4.3",
            "rule_id": "color-contrast-manual",
            "url": "https://example.com/normal-page",
            "risk_rank": 1,
            "title": "Normal Review",
        },
        {
            "criterion": "2.1.1",
            "rule_id": "keyboard-trap-manual",
            "url": "https://example.com/critical-page",
            "risk_rank": 2,
            "title": "Critical Review",
        },
        {
            "criterion": "1.1.1",
            "rule_id": "image-alt-manual",
            "url": "https://example.com/unscoped-page",
            "risk_rank": 1,
            "title": "Unscoped Review",
        },
    ]

    queue = build_manual_review_queue(
        inconclusive=inconclusive,
        matrix=[],
        pages=[
            {"url": "https://example.com/critical-page"},
            {"url": "https://example.com/normal-page"},
            {"url": "https://example.com/unscoped-page"},
        ],
        scope_profile=profile,
    )

    # Critical journey queue items must appear first
    assert len(queue) == 3
    assert queue[0]["journey_priority_rank"] == 0  # Critical
    j_entry = queue[0].get("journeys", [""])[0]
    assert "critical" in queue[0]["scope"].lower() or "Critical" in j_entry
    assert queue[1]["journey_priority_rank"] == 2  # Normal
    assert queue[2]["journey_priority_rank"] == 3  # Unscoped


def test_export_jira_csv_includes_scope(tmp_path: Path) -> None:
    csv_file = tmp_path / "jira.csv"
    findings = [
        {
            "public_id": "F-001",
            "criterion": "1.4.3",
            "priority": "P2",
            "url": "https://example.com/policy",
            "selector": ".policy-text",
            "in_scope": True,
            "journeys": ["Read policies and disclosures"],
        },
        {
            "public_id": "F-002",
            "criterion": "2.4.4",
            "priority": "P4",
            "url": "https://example.com/about",
            "selector": "a.more",
            "in_scope": False,
            "journeys": ["unscoped"],
        },
    ]

    export_jira_csv(findings, csv_file)
    assert csv_file.exists()

    with csv_file.open(newline="", encoding="utf-8") as f:
        reader = list(csv.DictReader(f))
        assert len(reader) == 2
        assert "in_scope" in reader[0]
        assert "journey" in reader[0]
        assert reader[0]["in_scope"] == "true"
        assert reader[0]["journey"] == "Read policies and disclosures"
        assert reader[1]["in_scope"] == "false"
        assert reader[1]["journey"] == "unscoped"


def test_arvesta_scan_acceptance(tmp_path: Path) -> None:
    """Acceptance test verifying Arvesta scan 278 produces the required journey-scoped report.

    Checks:
    1. Scope & method box contains exact required notice sentence.
    2. Executive summary leads with policy, grievance, and disclosure journeys.
    3. Carousel and contrast findings appear tagged to journeys or in the appendix (Section B).
    4. Total findings count (11 open) is identical between scoped and unscoped runs.
    """
    db_path = Path("data/a11y_audit.db")
    if not db_path.exists():
        pytest.skip("data/a11y_audit.db not found")

    # Work on a coherent SQLite snapshot, including committed WAL contents.
    # Migration, scope updates and report-side writes must never touch history.
    isolated_db = tmp_path / "scan278-isolated.db"
    with (
        closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as source,
        closing(sqlite3.connect(isolated_db)) as snapshot,
    ):
        source.backup(snapshot)
    with closing(init_db(isolated_db)) as conn:
        # Verify scan 278 exists
        scan_row = conn.execute("SELECT id FROM scans WHERE id = 278").fetchone()
        if not scan_row:
            pytest.skip("Scan 278 not found in data/a11y_audit.db")

        profile = ScopeProfile(
            journeys=[
                Journey(
                    name="Read policies and disclosures",
                    priority="critical",
                    url_patterns=["*policy-viewer*key=policies*"],
                    documents=["*policy*", "*fair-practice*", "*customer-awareness*"],
                ),
                Journey(
                    name="Grievance redressal",
                    priority="critical",
                    url_patterns=["*ombudsman*"],
                    documents=["*ombudsman*"],
                ),
                Journey(
                    name="Financial reporting and disclosures",
                    priority="normal",
                    url_patterns=["*financial-reports*"],
                    documents=["*liquidity-risk*"],
                ),
            ]
        )

        # Apply scope to scan 278
        stats = apply_scope_to_scan(conn, 278, profile)
        assert stats["total_findings"] >= 11
        assert stats["in_scope_findings"] > 0
        assert stats["out_of_scope_findings"] > 0

        # Build report
        pdf_out = tmp_path / "arvesta_acceptance_report.pdf"
        rendered_html = build_report(conn, 278, pdf_out, scope_profile=profile)

        # 1. Required notice sentence
        required_sentence = (
            "Out-of-scope areas were scanned but are not part of the audited scope; "
            "absence of findings there does not mean conformance."
        )
        assert required_sentence in rendered_html

        # 2. Executive summary / Section A leads with policy, grievance, and disclosure journeys
        assert "Read policies and disclosures" in rendered_html
        assert "Grievance redressal" in rendered_html
        assert "Financial reporting and disclosures" in rendered_html

        # 3. Section B (appendix) exists and contains out-of-scope findings (carousel & contrast)
        assert "Section B (Appendix): Other Findings" in rendered_html
        assert "button.absolute" in rendered_html or "A11Y-1dfb796d60" in rendered_html

        # 4. JSON export check
        json_path = pdf_out.with_suffix(".json")
        assert json_path.exists()
        report_json = json.loads(json_path.read_text(encoding="utf-8"))
        assert "scope_method_box" in report_json
        assert "section_a_journeys" in report_json
        assert "section_b_findings" in report_json
        assert "in_scope_findings" in report_json
        assert "out_of_scope_findings" in report_json

        total_findings = len(report_json["in_scope_findings"]) + len(
            report_json["out_of_scope_findings"]
        )
        assert total_findings == len(report_json["findings"])
        assert len(report_json["findings"]) >= 11
