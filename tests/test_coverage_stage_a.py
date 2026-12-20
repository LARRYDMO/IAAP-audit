"""Stage A coverage and execution-record guarantees."""



import sqlite3
from pathlib import Path
from urllib.parse import urlparse

from a11y_audit.ai.analyzers import AIAnalyzers
from a11y_audit.checks.axe_runner import run_axe
from a11y_audit.checks.behavioral import check_presentation
from a11y_audit.checks.cross_page import check_cross_page, check_skip_link
from a11y_audit.coverage.matrix import EMITTED_RULE_IDS, build_matrix, load_criteria
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import add_check_result, add_finding, create_page, create_scan


class _AxePage:

    """Small page double returning deterministic axe result groups."""



    def __init__(self, results: dict) -> None:

        self.results = results



    def add_script_tag(self, *, content: str) -> None:

        """Accept the vendored script injection."""



    def evaluate(self, script: str, tags: list[str]) -> dict:

        """Return the configured axe result groups."""

        return self.results





def _scan_db(tmp_path: Path) -> tuple[sqlite3.Connection, int, int]:

    conn = init_db(tmp_path / "audit.db")

    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))

    page_id = create_page(conn, scan_id, "https://example.test")

    return conn, scan_id, page_id





def test_inventory_has_unique_official_a_aa_criteria() -> None:

    """Every inventory entry is unique and points to the official WCAG source."""

    criteria = load_criteria()

    ids = [item["id"] for item in criteria]

    assert len(ids) == len(set(ids))

    assert all(item["source_url"].startswith("https://www.w3.org/TR/WCAG22/#") for item in criteria)

    assert sum(item["level"] == "A" for item in criteria) == 31

    assert sum(item["level"] == "AA" for item in criteria) == 24

    assert not any(item["id"] == "4.1.1" for item in criteria)

    assert all(

        urlparse(item["source_url"]).scheme == "https"

        and urlparse(item["source_url"]).netloc == "www.w3.org"

        and urlparse(item["source_url"]).path == "/TR/WCAG22/"

        and urlparse(item["source_url"]).fragment

        for item in criteria

    )

    assert all(

        check_id.startswith("axe-tag:") or check_id in EMITTED_RULE_IDS

        for item in criteria

        for check_id in item.get("checks", [])

    )





def test_loader_default_status_and_vision_counts_are_reportable() -> None:

    """The loader exposes stable inventory counts without network access."""

    criteria = load_criteria()

    defaults = {

        value: sum(item["automation"] == value for item in criteria)

        for value in ("AUTOMATED", "PARTIAL", "MANUAL_REVIEW")

    }

    vision = {

        value: sum(bool(item["vision_required"]) is value for item in criteria)

        for value in (True, False)

    }

    assert sum(defaults.values()) == len(criteria)

    assert sum(vision.values()) == len(criteria)





def test_non_axe_check_ids_match_emitted_rule_registry() -> None:

    """Checks across the selected AAA superset match the implementation registry."""

    configured = {

        check_id

        for item in load_criteria(wcag_level="AAA")

        for check_id in item.get("checks", [])

        if not check_id.startswith("axe-tag:")

    }

    assert configured == EMITTED_RULE_IDS





def test_axe_metadata_gaps_are_classified_honestly() -> None:

    """Checks inventory has deterministic rules configured for enhanced coverage."""

    by_id = {item["id"]: item for item in load_criteria()}

    assert "orientation" in by_id["1.3.4"]["checks"]

    assert "language-of-parts" in by_id["3.1.2"]["checks"]

    assert "form-error-identification" in by_id["3.3.1"]["checks"]





def test_single_page_cross_page_checks_are_not_applicable(tmp_path: Path) -> None:

    """Cross-page comparisons explicitly record N/A when only one page exists."""

    conn, scan_id, page_id = _scan_db(tmp_path)

    check_cross_page(

        [{"url": "https://example.test", "nav": [], "help": [], "title": "Example"}],

        conn,

        scan_id,

    )

    rows = conn.execute(

        "SELECT rule_id, result FROM scan_check_results WHERE scan_id = ?",

        (scan_id,),

    ).fetchall()

    assert len(rows) == 4

    assert all(row["result"] == "NOT_TESTED" for row in rows)

    assert page_id





def test_skip_link_result_cases(tmp_path: Path) -> None:

    """Skip-link classification distinguishes working, broken, and uncertain links."""

    conn, _, page_id = _scan_db(tmp_path)



    class Page:

        def __init__(self, payload: dict) -> None:

            self.payload = payload



        def evaluate(self, script: str, limit: int) -> dict:

            return self.payload



    for payload, expected in (

        ({"state": "PASS", "reason": "working"}, "PASS"),

        ({"state": "FAIL", "reason": "missing"}, "FAIL"),

        ({"state": "INCONCLUSIVE", "reason": "uncertain"}, "INCONCLUSIVE"),

    ):

        result = check_skip_link(Page(payload), conn, page_id)

        assert result[0]["result"] == expected





def test_axe_pass_and_inapplicable_are_execution_records(tmp_path: Path) -> None:

    """Clean axe outcomes are persisted and contribute to configured coverage."""

    conn, scan_id, page_id = _scan_db(tmp_path)

    run_axe(

        _AxePage(

            {

                "violations": [],

                "incomplete": [],

                "passes": [

                    {"id": "image-alt", "tags": ["wcag111"], "nodes": []},

                ],

                "inapplicable": [

                    {"id": "label", "tags": ["wcag131"], "nodes": []},

                ],

            }

        ),

        conn,

        page_id,

    )

    rows = conn.execute(

        "SELECT rule_id, criterion, result FROM check_results WHERE page_id = ?",

        (page_id,),

    ).fetchall()

    assert {(row["rule_id"], row["criterion"], row["result"]) for row in rows} == {

        ("image-alt", "1.1.1", "PASS"),

        ("label", "1.3.1", "NOT_APPLICABLE"),

    }

    matrix = build_matrix(conn, scan_id)

    by_id = {item["criterion"]: item for item in matrix}

    assert by_id["1.1.1"]["status"] == "TESTED_PARTIAL"

    assert by_id["1.3.1"]["status"] in ("TESTED_PARTIAL", "NEEDS_MANUAL_REVIEW")





def test_axe_criteria_are_derived_from_all_wcag_tags(tmp_path: Path) -> None:

    """Axe tags such as wcag1410 map to dotted WCAG criterion IDs."""

    conn, _, page_id = _scan_db(tmp_path)

    run_axe(

        _AxePage(

            {

                "violations": [],

                "incomplete": [

                    {"id": "layout-rule", "tags": ["wcag1410", "wcag22aa"], "nodes": []},

                ],

                "passes": [],

                "inapplicable": [],

            }

        ),

        conn,

        page_id,

    )

    row = conn.execute(

        "SELECT criterion FROM check_results WHERE rule_id = 'layout-rule'"

    ).fetchone()

    assert row["criterion"] == "1.4.10"





def test_axe_tag_mapping_counts_as_partial_execution(tmp_path: Path) -> None:

    """An axe-tag mapping recognizes any rule carrying the configured tag."""

    conn, scan_id, page_id = _scan_db(tmp_path)

    add_check_result(

        conn,

        page_id,

        "some-axe-rule",

        "PASS",

        detail='{"tags": ["wcag412"]}',

        criterion="4.1.2",

    )

    matrix = {item["criterion"]: item for item in build_matrix(conn, scan_id)}

    assert matrix["4.1.2"]["status"] == "TESTED_PARTIAL"

    assert matrix["4.1.2"]["check_ids"] == ["some-axe-rule"]





def test_axe_tag_matching_is_exact_not_a_detail_substring(tmp_path: Path) -> None:

    """wcag14 must not match the distinct wcag1410 tag."""

    conn, scan_id, page_id = _scan_db(tmp_path)

    criteria_path = tmp_path / "criteria.yaml"

    criteria_path.write_text(

        """

meta:

  human_verified: false

criteria:

  - id: "1.4.1"

    title: "Use of Color"

    level: "A"

    principle: "Perceivable"

    source_url: "https://www.w3.org/TR/WCAG22/#use-of-color"

    vision_required: false

    automation: "PARTIAL"

    checks: ["axe-tag:wcag14"]

    steps: []

""",

        encoding="utf-8",

    )

    add_check_result(

        conn,

        page_id,

        "some-axe-rule",

        "PASS",

        detail='{"tags": ["wcag1410"]}',

        criterion="1.4.1",

    )

    matrix = build_matrix(conn, scan_id, criteria_path)

    assert matrix[0]["status"] == "NEEDS_MANUAL_REVIEW"





def test_clean_and_finding_pages_have_identical_coverage(tmp_path: Path) -> None:

    """Findings do not change coverage when the executed checks are unchanged."""

    conn, scan_id, page_id = _scan_db(tmp_path)

    add_check_result(

        conn, page_id, "image-alt", "PASS", detail='{"tags": ["wcag111"]}', criterion="1.1.1"

    )

    clean = {item["criterion"]: item["status"] for item in build_matrix(conn, scan_id)}

    finding_id = add_finding(

        conn,

        fingerprint="image-alt:#hero",

        title="Image alternative",

        wcag_criterion="1.1.1",

    )

    assert finding_id

    with_finding = {item["criterion"]: item["status"] for item in build_matrix(conn, scan_id)}

    assert clean == with_finding





def test_reduced_motion_and_forced_colors_are_manual_only(tmp_path: Path) -> None:

    """Platform-specific presentation checks never create execution rows."""

    conn, _, page_id = _scan_db(tmp_path)

    results = check_presentation(

        type(

            "Page",

            (),

            {

                "viewport_size": {"width": 800, "height": 600},

                "set_viewport_size": lambda self, value: None,

                "evaluate": lambda self, script: False,

                "add_style_tag": lambda self, content: None,

            },

        )(),

        conn,

        page_id,

    )

    assert {item["rule_id"] for item in results} == {"reflow", "resize-text", "text-spacing"}

    count_sql = (

        "SELECT COUNT(*) FROM check_results WHERE rule_id IN ('reduced-motion', 'forced-colors')"

    )

    assert conn.execute(count_sql).fetchone()[0] == 0





def test_vision_candidates_without_image_payload_are_skipped() -> None:

    """Vision analyzers do not claim execution when no image is attached to the request."""



    class Client:

        class Config:

            vision_model = "configured-vision-model"



        config = Config()



        def decide_with_metadata(self, *args, **kwargs):

            raise AssertionError("vision model must not be called without an attached image")



    analyzer = AIAnalyzers(Client())

    result = analyzer.analyze_page(

        None,

        image_text_elements=[

            {

                "tag": "img",

                "element_html": "<img alt='text'>",

                "evidence_refs": ["evidence:1"],

                "vision": True,

            }

        ],

    )

    assert result["images_of_text"] == []

    assert analyzer.stats.llm_calls == 0

