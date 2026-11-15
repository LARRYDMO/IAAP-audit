"""Inspect generated advice and record explicit reviews without resolving findings."""

from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer

from .ai.advisories import load_advisories, review_advisory
from .db.models import get_connection
from .manual_cli import _emit, _error

app = typer.Typer(help="Inspect and review AI advisories.", no_args_is_help=True)


@app.command("list")
def list_advisories(
    scan_id: int = typer.Option(..., "--scan-id"),
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
) -> None:
    """Read persisted suggestions and review states without calling a model."""
    try:
        with closing(get_connection(db)) as conn:
            _emit(load_advisories(conn, scan_id))
    except (ValueError, OSError) as exc:
        _error(exc)


@app.command("review")
def review(
    advisory_id: int = typer.Argument(...),
    state: str = typer.Option(..., "--state"),
    reviewer: str = typer.Option(..., "--reviewer"),
    reason: str = typer.Option(..., "--reason"),
    db: Annotated[Path, typer.Option("--db", exists=True, dir_okay=False)] = ...,
) -> None:
    """Append the named review decision; detector and repair states are independent."""
    try:
        with closing(get_connection(db)) as conn:
            review_advisory(conn, advisory_id, state.upper(), reviewer=reviewer, reason=reason)
            _emit(
                {
                    "advisory_id": advisory_id,
                    "state": state.upper(),
                    "finding_lifecycle_changed": False,
                }
            )
    except (ValueError, OSError) as exc:
        _error(exc)
