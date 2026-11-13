"""The public CLI enforces the same lifecycle proof as the service."""

import json

from typer.testing import CliRunner

from a11y_audit.cli import app
from a11y_audit.db import repo
from a11y_audit.db.models import init_db
from a11y_audit.decision.occurrences import transfer_finding_occurrences

runner = CliRunner()


def test_cli_implementation_then_fresh_matching_retest(tmp_path):
    path = tmp_path / "state.db"
    conn = init_db(path)
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test")
    check = repo.add_check_result(conn, page, "link-name", "FAIL")
    finding = repo.add_finding(
        conn, "fp", "Missing name", check_result_id=check, rule_id="link-name", selector='#link'
    )
    rejected = runner.invoke(
        app,
        [
            "finding-state",
            "update",
            str(finding),
            "--db",
            str(path),
            "--reason",
            "Suggestion only",
            "--verification-status",
            "PASSED",
        ],
    )
    assert rejected.exit_code == 1
    assert "cannot pass" in rejected.output
    implemented = runner.invoke(
        app,
        [
            "finding-state",
            "update",
            str(finding),
            "--db",
            str(path),
            "--reason",
            "Source changed",
            "--remediation-status",
            "IMPLEMENTED",
            "--implementation-reference",
            "commit:sample",
        ],
    )
    assert implemented.exit_code == 0, implemented.output
    new_scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    new_page = repo.create_page(conn, new_scan, "https://example.test")
    new_check = repo.add_check_result(conn, new_page, "link-name", "PASS", detail=json.dumps({
        'selector': '#link', 'selector_match_count': 1, 'validation_scope': 'live_page',
    }))
    verified = runner.invoke(
        app,
        [
            "finding-state",
            "update",
            str(finding),
            "--db",
            str(path),
            "--reason",
            "Fresh retest",
            "--verification-status",
            "PASSED",
            "--verified-scan-id",
            str(new_scan),
            "--check-id",
            str(new_check),
        ],
    )
    assert verified.exit_code == 0, verified.output
    assert json.loads(verified.output)["finding_status"] == "RESOLVED"
    shown = runner.invoke(
        app, ["finding-state", "show", str(finding), "--db", str(path), "--history"]
    )
    assert shown.exit_code == 0, shown.output
    assert len(json.loads(shown.output)["history"]) == 3
    conn.close()


def test_removed_intermediate_id_has_actionable_redirect_and_cannot_change_aggregate(tmp_path):
    path = tmp_path / "redirect.db"
    conn = init_db(path)
    scan = repo.create_scan(conn, ["https://example.test"], {}, "unused")
    page = repo.create_page(conn, scan, "https://example.test")
    check = repo.add_check_result(conn, page, "pdf-tagged", "FAIL")
    source = repo.add_finding(conn, "source", "Source", check_result_id=check)
    target = repo.add_finding(conn, "target", "Target", check_result_id=check)
    transfer_finding_occurrences(conn, [source], target)
    conn.execute("DELETE FROM findings WHERE id = ?", (source,))
    conn.commit()
    for command in (
        ["finding-state", "show", str(source), "--db", str(path)],
        [
            "finding-state",
            "update",
            str(source),
            "--db",
            str(path),
            "--reason",
            "Old ID",
            "--finding-status",
            "CONFIRMED",
        ],
    ):
        result = runner.invoke(app, command)
        assert result.exit_code == 1
        assert f"use finding ID {target}" in result.output
    assert (
        conn.execute("SELECT finding_status FROM findings WHERE id = ?", (target,)).fetchone()[0]
        == "OPEN"
    )
    conn.close()
