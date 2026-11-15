"""Discovery loading and template inheritance never count as completed checks."""

from a11y_audit.crawler.finalize import finalize_crawl_ledger
from a11y_audit.crawler.ledger import load_crawl_ledger
from a11y_audit.db.models import init_db


def test_final_dispositions_reconcile_actual_page_execution(tmp_path):
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans(id,urls) VALUES(1,'[]')")
    for index, status in enumerate(("completed", "skipped_template_cluster", "error")):
        conn.execute(
            "INSERT INTO pages(scan_id,url,status) VALUES(1,?,?)",
            (f"https://example.com/{index}", status),
        )
    items = [
        {"url": f"https://example.com/{index}", "state": "DISCOVERED", "loaded": True}
        for index in range(4)
    ]
    items.append(
        {
            "url": "https://example.com/redirect",
            "state": "REDIRECTED",
            "reason": "Redirect target loaded separately",
        }
    )
    finalize_crawl_ledger(conn, 1, [], items)
    ledger = load_crawl_ledger(conn, 1)
    assert ledger["counts"] == {"INSPECTED": 1, "SKIPPED": 2, "FAILED": 1, "REDIRECTED": 1}
    assert ledger["total"] == sum(ledger["counts"].values()) == 5
    assert all(item["reason"] for item in ledger["items"])
    conn.close()


def test_aborted_scan_marks_unfinished_pages_failed(tmp_path):
    conn = init_db(tmp_path / "audit.db")
    conn.execute("INSERT INTO scans(id,urls) VALUES(1,'[]')")
    finalize_crawl_ledger(conn, 1, ["https://example.com"], [], failed=True)
    ledger = load_crawl_ledger(conn, 1)
    assert ledger["counts"] == {"FAILED": 1}
    assert "aborted" in ledger["items"][0]["reason"]
    conn.close()
