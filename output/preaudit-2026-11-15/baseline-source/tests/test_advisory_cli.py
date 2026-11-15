"""Explicit advisory reviews persist without changing detector conclusions."""

import json

from typer.testing import CliRunner

from a11y_audit.ai.advisories import record_advisory
from a11y_audit.cli import app
from a11y_audit.db import repo
from a11y_audit.db.models import get_connection, init_db


def test_advice_cli_lists_and_reviews_only_the_bound_suggestion(tmp_path):
    database = tmp_path / "audit.db"
    with init_db(database) as conn:
        scan = repo.create_scan(conn, ["https://fixture.test/"], {}, str(tmp_path))
        page = repo.create_page(conn, scan, "https://fixture.test/")
        check = repo.add_check_result(conn, page, "button-name", "FAIL")
        finding = repo.add_finding(conn, "fixture", "Unnamed button", check_result_id=check)
        evidence = repo.add_evidence(
            conn, "dom_snippet", finding_id=finding, page_id=page, content="<button></button>"
        )
        advisory = record_advisory(
            conn, finding, kind="triage", suggestion={"reason": "Review"}, evidence_ids=[evidence]
        )
    runner = CliRunner()
    result = runner.invoke(app, ["advice", "list", "--scan-id", str(scan), "--db", str(database)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["state_counts"] == {"PENDING_REVIEW": 1}
    result = runner.invoke(
        app,
        [
            "advice",
            "review",
            str(advisory),
            "--state",
            "ACCEPTED",
            "--reviewer",
            "Synthetic test reviewer",
            "--reason",
            "Fixture review only",
            "--db",
            str(database),
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["finding_lifecycle_changed"] is False
    result = runner.invoke(app, ["advice", "list", "--scan-id", str(scan), "--db", str(database)])
    assert json.loads(result.output)["state_counts"] == {"ACCEPTED": 1}
    with get_connection(database) as conn:
        assert (
            conn.execute("SELECT finding_status FROM findings WHERE id=?", (finding,)).fetchone()[0]
            == "OPEN"
        )
        assert (
            conn.execute("SELECT result FROM check_results WHERE id=?", (check,)).fetchone()[0]
            == "FAIL"
        )
    invalid = runner.invoke(
        app,
        [
            "advice",
            "review",
            str(advisory),
            "--state",
            "RESOLVED",
            "--reviewer",
            "Synthetic test reviewer",
            "--reason",
            "Invalid",
            "--db",
            str(database),
        ],
    )
    assert invalid.exit_code == 1
