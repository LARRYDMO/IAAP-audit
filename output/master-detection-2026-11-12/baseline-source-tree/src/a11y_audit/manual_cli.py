"""Local, explicit database commands for the human observation register."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated, Any

import typer

from .db.models import get_connection, init_db
from .decision.manual_register import (
    create_manual_observation,
    get_manual_observation_history,
    get_manual_observations,
    update_manual_observation,
)
from .report.privacy import public_report_data
from .url_utils import sanitize_text

app = typer.Typer(help="Create, update and inspect human audit observations.", no_args_is_help=True)


def _emit(value: Any) -> None:
    # Apply redaction to values before serializing, preserving valid JSON strings.
    def clean(item: Any) -> Any:
        if isinstance(item, str):
            try:
                structured = json.loads(item)
            except (ValueError, TypeError):
                pass
            else:
                if isinstance(structured, (dict, list)):
                    return clean(structured)
            return sanitize_text(item)
        if isinstance(item, dict):
            return {key: clean(value) for key, value in item.items()}
        if isinstance(item, list):
            return [clean(value) for value in item]
        return item

    typer.echo(json.dumps(public_report_data(clean(value)), indent=2, ensure_ascii=False))


def _error(exc: Exception) -> None:
    typer.echo(f"Register error: {sanitize_text(str(exc))}", err=True)
    raise typer.Exit(code=1) from exc


@app.command("create")
def create(
    db: Annotated[
        Path, typer.Option("--db", help="Explicit SQLite database to create or update.")
    ] = ...,
    description: str = typer.Option(..., "--description"),
    url: str = typer.Option(..., "--url"),
    criterion: str = typer.Option(..., "--criterion"),
    evidence: str = typer.Option(..., "--evidence", help="Observed evidence text."),
    severity: str = typer.Option(..., "--severity"),
    actor: str = typer.Option("auditor", "--actor"),
    status: str = typer.Option("OPEN", "--status"),
    reviewer: str | None = typer.Option(None, "--reviewer"),
    notes: str = typer.Option("", "--notes"),
    scan_id: int | None = typer.Option(None, "--scan-id"),
) -> None:
    """Record an observation and its original evidence; never assume it is fixed."""
    try:
        with closing(init_db(db)) as conn:
            _emit(
                create_manual_observation(
                    conn,
                    description=description,
                    url=url,
                    wcag_criterion=criterion,
                    evidence=evidence,
                    severity=severity,
                    actor=actor,
                    status=status,
                    assigned_reviewer=reviewer,
                    remediation_notes=notes,
                    scan_id=scan_id,
                )
            )
    except (ValueError, sqlite3.Error, OSError) as exc:
        _error(exc)


@app.command("update")
def update(
    observation_id: str = typer.Argument(...),
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
    actor: str = typer.Option("auditor", "--actor"),
    reason: str = typer.Option(..., "--reason"),
    status: str | None = typer.Option(None, "--status"),
    reviewer: str | None = typer.Option(None, "--reviewer"),
    notes: str | None = typer.Option(None, "--notes"),
    verification_evidence: Annotated[
        Path | None,
        typer.Option(
            "--verification-evidence",
            exists=True,
            dir_okay=False,
            help="JSON list of dated verification evidence; required for FIXED.",
        ),
    ] = None,
) -> None:
    """Append a status/notes change; FIXED needs fresh dated verification proof."""
    try:
        proof = (
            json.loads(verification_evidence.read_text(encoding="utf-8"))
            if verification_evidence
            else None
        )
        changes = {}
        if reviewer is not None:
            changes["assigned_reviewer"] = reviewer
        if notes is not None:
            changes["remediation_notes"] = notes
        with closing(init_db(db)) as conn:
            _emit(
                update_manual_observation(
                    conn,
                    observation_id,
                    actor=actor,
                    reason=reason,
                    status=status,
                    verification_evidence=proof,
                    **changes,
                )
            )
    except (ValueError, sqlite3.Error, OSError) as exc:
        _error(exc)


@app.command("list")
def list_observations(
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
    scan_id: int | None = typer.Option(None, "--scan-id"),
    history: bool = typer.Option(False, "--history", help="Include every prior observation state."),
) -> None:
    """Read the register as JSON without initializing or migrating the database."""
    try:
        with closing(get_connection(db)) as conn:
            observations = get_manual_observations(conn, scan_id)
            if history:
                for observation in observations:
                    observation["history"] = get_manual_observation_history(conn, observation["id"])
            _emit(observations)
    except (ValueError, sqlite3.Error, OSError) as exc:
        _error(exc)
