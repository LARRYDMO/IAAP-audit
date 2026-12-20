"""Evidence-capture regression tests."""

from pathlib import Path

from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.evidence.capture import _capture_targets, capture_page


class _HiddenLocator:
    def count(self) -> int:
        return 1

    @property
    def first(self) -> "_HiddenLocator":
        return self

    def is_visible(self, timeout: int) -> bool:
        return False


class _Page:
    def locator(self, selector: str) -> _HiddenLocator:
        return _HiddenLocator()


def test_grouped_targets_expand_once_without_dropping_new_locations(tmp_path: Path) -> None:
    """Repeated targets from a grouped rule should need one occurrence query."""
    with init_db(tmp_path / "group.db") as conn:
        scan = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
        page = create_page(conn, scan, "https://example.test")
        check = repo.add_check_result(
            conn, page_id=page, rule_id="focus-visible", criterion="2.4.7", result="FAIL",
        )
        finding = repo.add_finding(
            conn, check_result_id=check, fingerprint="group", title="Focus",
            rule_id="focus-visible",
        )
        conn.executemany(
            "INSERT INTO finding_occurrences(id,finding_id,check_result_id,page_id,selector,html) "
            "VALUES(?,?,?,?,?,?)",
            [(str(i), finding, check, page, f"#item-{i}", f"<button>{i}</button>")
             for i in range(32)],
        )
        supplied = [
            {"finding_id": finding, "selector": f"#item-{i}"} for i in range(16)
        ] + [{"finding_id": finding, "selector": "#extra"}]
        statements: list[str] = []
        conn.set_trace_callback(statements.append)
        targets = _capture_targets(conn, page, supplied)
        conn.set_trace_callback(None)
        assert sum("FROM finding_occurrences" in sql for sql in statements) == 1
        assert len(targets) == 33
        assert targets[-1]["selector"] == "#extra"
        assert next(t["html"] for t in targets if t["selector"] == "#item-30") == (
            "<button>30</button>"
        )


def test_hidden_flagged_elements_do_not_block_capture(tmp_path: Path) -> None:
    """Hidden elements retain snippet evidence without a screenshot timeout."""
    conn = init_db(tmp_path / "scan.db")
    scan_id = create_scan(conn, ["https://example.test"], {}, str(tmp_path))
    page_id = create_page(conn, scan_id, "https://example.test")

    capture_page(
        _Page(),
        tmp_path / "evidence",
        scan_id,
        page_id,
        conn,
        flagged_elements=[{"selector": "#hidden", "html": '<div id="hidden"></div>'}],
        include_page_artifacts=False,
        redact_evidence=False,  # This hidden-target test double has no browser image surface.
    )

    evidence = conn.execute(
        "SELECT evidence_type FROM evidence WHERE page_id = ? ORDER BY id",
        (page_id,),
    ).fetchall()
    assert [row["evidence_type"] for row in evidence] == ['element_snippet', 'capture_attempt']
    import json

    capture = json.loads(conn.execute("SELECT content FROM evidence WHERE "
                                      "evidence_type='capture_attempt'").fetchone()[0])
    assert capture['status'] == 'SKIPPED' and capture['attempted'] is False
