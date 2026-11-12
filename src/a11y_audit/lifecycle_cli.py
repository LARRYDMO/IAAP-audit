"""Explicit source implementation and evidence-backed verification workflow."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer

from .db.models import get_connection, init_db
from .decision.lifecycle import get_finding_history, get_finding_lifecycle, transition_finding
from .decision.occurrences import get_finding_redirect
from .manual_cli import _emit, _error

app = typer.Typer(
    help="Inspect and update the independent finding lifecycle.", no_args_is_help=True
)


@app.command("show")
def show(
    finding_id: int = typer.Argument(...),
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
    history: bool = typer.Option(False, "--history"),
) -> None:
    """Show canonical finding, remediation and verification states as JSON."""
    try:
        with closing(get_connection(db)) as conn:
            row = conn.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
            if row is None:
                redirect = get_finding_redirect(conn, finding_id)
                if redirect and redirect["canonical_finding_id"] is not None:
                    raise ValueError(
                        f"Finding {finding_id} was consolidated into "
                        f"{redirect['canonical_finding_id']}; "
                        f"use finding ID {redirect['canonical_finding_id']}"
                    )
                raise ValueError(f"Unknown finding: {finding_id}")
            result = {"finding_id": finding_id, **get_finding_lifecycle(row)}
            if history:
                result["history"] = get_finding_history(conn, finding_id)
            _emit(result)
    except (ValueError, sqlite3.Error, OSError) as exc:
        _error(exc)


@app.command("update")
def update(
    finding_id: int = typer.Argument(...),
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
    actor: str = typer.Option("auditor", "--actor"),
    reason: str = typer.Option(..., "--reason"),
    finding_status: str | None = typer.Option(None, "--finding-status"),
    remediation_status: str | None = typer.Option(None, "--remediation-status"),
    verification_status: str | None = typer.Option(None, "--verification-status"),
    implementation_reference: str | None = typer.Option(None, "--implementation-reference"),
    verified_scan_id: int | None = typer.Option(None, "--verified-scan-id"),
    check_ids: Annotated[list[int] | None, typer.Option("--check-id")] = None,
    scan_check_ids: Annotated[list[int] | None, typer.Option("--scan-check-id")] = None,
    evidence_ids: Annotated[list[int] | None, typer.Option("--evidence-id")] = None,
) -> None:
    """Record an implementation or retest; successful previews cannot verify repair."""
    try:
        if not any((finding_status, remediation_status, verification_status)):
            raise ValueError("Supply at least one lifecycle state to change")
        with closing(init_db(db)) as conn:
            _emit(
                transition_finding(
                    conn,
                    finding_id,
                    finding_status=finding_status,
                    remediation_status=remediation_status,
                    verification_status=verification_status,
                    actor=actor,
                    reason=reason,
                    implementation_reference=implementation_reference,
                    verified_scan_id=verified_scan_id,
                    verification_check_ids=check_ids or (),
                    verification_scan_check_ids=scan_check_ids or (),
                    evidence_ids=evidence_ids or (),
                )
            )
    except (ValueError, sqlite3.Error, OSError) as exc:
        _error(exc)
