"""Typer CLI entrypoint for a11y-audit."""

from pathlib import Path

import typer

from . import config as cfg
from .safety import is_domain_authorized, load_authorized_domains
from .scan import run_scan

app = typer.Typer(
    name="a11y-audit",
    help="Automated accessibility pre-audit tool (WCAG 2.2).",
    no_args_is_help=True,
)


@app.callback()
def main() -> None:
    """Automated accessibility pre-audit tool (WCAG 2.2)."""


@app.command()
def scan(
    urls_file: str = typer.Argument(..., help="Path to a text file with one URL per line."),
    output_dir: str = typer.Option(
        "output", "--output-dir", "-o", help="Directory for scan output."
    ),
    report: str | None = typer.Option(
        None, "--report", help="Write the generated PDF report to this path."
    ),
    no_ai: bool = typer.Option(False, "--no-ai", help="Skip the contextual AI pass."),
) -> None:
    """Run an accessibility pre-audit on the URLs listed in URLS_FILE."""
    config = cfg.load_config()
    typer.echo(f"Loaded config: model={config.model}")
    typer.echo(f"Scanning URLs from: {urls_file}")
    typer.echo(f"Output directory: {output_dir}")

    urls_path = Path(urls_file)
    if not urls_path.exists():
        typer.echo(f"Error: file not found: {urls_file}", err=True)
        raise typer.Exit(code=1)

    content = urls_path.read_text(encoding="utf-8")
    urls = [
        line.strip()
        for line in content.splitlines()
        if line.strip() and not line.startswith("#")
    ]
    typer.echo(f"Found {len(urls)} URL(s) to scan.")
    authorized = load_authorized_domains()
    configured_targets = all(is_domain_authorized(url, authorized) for url in urls)
    if report or no_ai or configured_targets:
        try:
            run_scan(
                urls,
                config,
                authorized=authorized,
                output_dir=output_dir,
                report_path=report,
                no_ai=no_ai,
                progress=typer.echo,
            )
        except Exception as exc:
            typer.echo(f"Scan failed: {exc}", err=True)
            raise typer.Exit(code=1) from exc
    else:
        typer.echo(
            "No scan was run because the URL domain is not authorized. "
            "Add it to config/authorized_domains.txt or use --report/--no-ai after authorization."
        )


@app.command()
def ui() -> None:
    """Open the local desktop UI for running scans."""
    from .ui import launch

    launch()


if __name__ == "__main__":
    app()
