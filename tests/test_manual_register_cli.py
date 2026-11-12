"""User-visible manual register operations use local temporary files only."""

import json
from datetime import UTC, datetime

from typer.testing import CliRunner

from a11y_audit.cli import app

runner = CliRunner()


def _create(path):
    return runner.invoke(
        app,
        [
            "register",
            "create",
            "--db",
            str(path),
            "--description",
            "State not announced",
            "--url",
            "https://user:password@example.test/?token=private",
            "--criterion",
            "4.1.2",
            "--evidence",
            "Screen reader did not announce expanded",
            "--severity",
            "HIGH",
        ],
    )


def test_register_create_update_list_history_and_secret_redaction(tmp_path):
    path = tmp_path / "register.db"
    created = _create(path)
    assert created.exit_code == 0, created.output
    assert "password" not in created.output and "private" not in created.output
    observation = json.loads(created.output)
    assert observation["status"] == "OPEN"
    proof = tmp_path / "proof.json"
    proof.write_text(
        json.dumps(
            [
                {
                    "observed_at": datetime.now(UTC).isoformat(),
                    "description": "Expanded state announced",
                }
            ]
        ),
        encoding="utf-8",
    )
    updated = runner.invoke(
        app,
        [
            "register",
            "update",
            observation["id"],
            "--db",
            str(path),
            "--status",
            "FIXED",
            "--reason",
            "Fresh manual retest",
            "--verification-evidence",
            str(proof),
        ],
    )
    assert updated.exit_code == 0, updated.output
    assert json.loads(updated.output)["status"] == "FIXED"
    listed = runner.invoke(app, ["register", "list", "--db", str(path), "--history"])
    assert listed.exit_code == 0, listed.output
    history = json.loads(listed.output)[0]["history"]
    assert len(history) == 2
    assert "password" not in listed.output and "private" not in listed.output


def test_register_rejects_fixed_without_proof_and_missing_database(tmp_path):
    path = tmp_path / "register.db"
    observation = json.loads(_create(path).output)
    result = runner.invoke(
        app,
        [
            "register",
            "update",
            observation["id"],
            "--db",
            str(path),
            "--status",
            "FIXED",
            "--reason",
            "No evidence",
        ],
    )
    assert result.exit_code == 1
    assert "fresh verification evidence" in result.output
    listed = runner.invoke(app, ["register", "list", "--db", str(tmp_path / "missing.db")])
    assert listed.exit_code != 0
    assert not (tmp_path / "missing.db").exists()
