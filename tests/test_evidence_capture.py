"""Evidence-capture regression tests."""

from pathlib import Path

from a11y_audit.db.models import init_db
from a11y_audit.db.repo import create_page, create_scan
from a11y_audit.evidence.capture import capture_page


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
