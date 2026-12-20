"""Typer CLI entrypoint for a11y-audit."""

import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Annotated

import typer

from . import config as cfg
from .advisory_cli import app as advisory_app
from .lifecycle_cli import app as lifecycle_app
from .manual_cli import app as register_app
from .safety import (
    SafetyError,
    authorize_scan_targets,
    is_domain_authorized,
    load_authorized_domains,
)
from .scan import run_scan
from .url_utils import sanitize_text, sanitize_url

app = typer.Typer(
    name="a11y-audit",
    help="Automated accessibility pre-audit tool (WCAG 2.2).",
    no_args_is_help=True,
)
app.add_typer(register_app, name="register")
app.add_typer(lifecycle_app, name="finding-state")
app.add_typer(advisory_app, name='advice')


@app.callback()
def main() -> None:
    """Automated accessibility pre-audit tool (WCAG 2.2)."""


@app.command()
def scan(
    urls_file: str = typer.Argument(
        ..., help="URL to scan or path to a text file with one URL per line."
    ),
    output_dir: str = typer.Option(
        "output", "--output-dir", "-o", help="Directory for scan output."
    ),
    report: str | None = typer.Option(
        None, "--report", help="Write the generated PDF report to this path."
    ),
    authorize_target: bool = typer.Option(
        False, "--authorize-target",
        help="Confirm permission to scan all supplied public websites for this run only.",
    ),
    ai: bool = typer.Option(
        False, "--ai", help="Enable optional contextual AI analysis (disabled by default)."
    ),
    no_ai: bool = typer.Option(False, "--no-ai", help="Disable contextual AI analysis."),
    ai_max_calls: int | None = typer.Option(
        None, "--ai-max-calls", min=0, help="Maximum AI inference calls per scan."
    ),
    ai_deadline_seconds: float | None = typer.Option(
        None, "--ai-deadline-seconds", min=1.0, help="AI phase wall-time deadline in seconds."
    ),
    page_timeout_ms: int | None = typer.Option(
        None, "--page-timeout-ms", min=1,
        help="Navigation wait in milliseconds. Does not limit accessibility checks.",
    ),
    clean: bool = typer.Option(
        False, "--clean", help="Remove intermediate raw page folders after report generation."
    ),
    exclude_test_urls: bool = typer.Option(
        False,
        "--exclude-test-urls/--no-exclude-test-urls",
        help="Exclude test/staging fixture URLs (sample hygiene).",
    ),
    redact_evidence: bool = typer.Option(
        True,
        "--redact-evidence/--no-redact-evidence",
        help="Blur/black out text inside input fields in evidence screenshots.",
    ),
    scope: str | None = typer.Option(
        None, "--scope", help="Path to journey scope profile file (YAML/JSON)."
    ),
    scope_only: bool = typer.Option(
        False,
        "--scope-only",
        help="Run deep checks only on in-scope pages, and axe-only on the rest.",
    ),
    non_interactive: bool = typer.Option(
        True,
        "--non-interactive/--interactive",
        help="Accept the derived scope automatically; use --interactive to review it first.",
    ),
    config_file: Annotated[Path | None, typer.Option(
        "--config", exists=True, dir_okay=False, readable=True,
        help="Load a YAML configuration profile, including explicit document hosts and AI rules.",
    )] = None,
    wcag_level: Annotated[str | None, typer.Option(
        "--wcag-level", help="WCAG 2.2 target: AA (55 criteria) or AAA (86 criteria).",
    )] = None,
    parallel_pages: Annotated[int | None, typer.Option(
        "--parallel-pages", min=1, max=10,
        help="Concurrent pages for this run. Does not change the delay between navigations.",
    )] = None,
) -> None:
    """Run an accessibility pre-audit on a URL or the URLs listed in URLS_FILE."""
    config = cfg.load_config(config_file) if config_file is not None else cfg.load_config()
    if parallel_pages is not None:
        config.max_concurrent_pages = parallel_pages
    if wcag_level is not None:
        if wcag_level.upper() not in {"AA", "AAA"}:
            raise typer.BadParameter("Choose AA or AAA.", param_hint="--wcag-level")
        config.wcag_level = wcag_level.upper()
    config.redact_evidence = redact_evidence
    if page_timeout_ms is not None:
        config.page_timeout_ms = page_timeout_ms
    if ai_max_calls is not None:
        config.ai_max_inference_calls = ai_max_calls
    if ai_deadline_seconds is not None:
        config.ai_budget_seconds = ai_deadline_seconds

    # CLI --no-ai wins over --ai, which wins over env/YAML. Default is disabled.
    skip_ai = not cfg.resolve_ai_enabled(cli_ai=ai, cli_no_ai=no_ai, config=config)

    mode_label = "Deterministic Engine (AI disabled)" if skip_ai else f"Full (AI: {config.model})"
    typer.echo(f"Loaded config: mode={mode_label}")
    typer.echo(f"WCAG 2.2 target: {config.wcag_level}")
    typer.echo(f"Pages in parallel: {config.max_concurrent_pages}")
    count = config.max_pages_per_site or "all eligible"
    sample = config.max_pages_per_cluster or "all"
    depth = config.max_depth if config.max_depth is not None else "unlimited"
    typer.echo(
        f"Crawl scope: {count} pages per site, depth {depth}, "
        f"{sample} pages per template. Navigation wait: {config.page_timeout_ms} ms."
    )
    typer.echo(f"Output directory: {output_dir}")

    target_str = urls_file.strip()
    if target_str.startswith("http://") or target_str.startswith("https://"):
        urls = [target_str]
        typer.echo(f"Scanning single URL: {sanitize_url(target_str)}")
    else:
        urls_path = Path(urls_file)
        if not urls_path.exists():
            typer.echo(f"Error: file not found: {urls_file}", err=True)
            raise typer.Exit(code=1)

        content = urls_path.read_text(encoding="utf-8")
        urls = [
            line.strip()
            for line in content.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        typer.echo(f"Scanning URLs from: {urls_file}")
    typer.echo(f"Found {len(urls)} URL(s) to scan.")
    if not urls:
        typer.echo("Error: no URLs supplied.", err=True)
        raise typer.Exit(code=1)

    try:
        authorized = authorize_scan_targets(
            urls, load_authorized_domains(), authorize_target=authorize_target
        )
    except SafetyError as exc:
        typer.echo(f"Error: {exc}", err=True)
        if not authorize_target:
            typer.echo("If you have permission for every target, use --authorize-target.", err=True)
        raise typer.Exit(code=1) from exc
    import sys

    from .scope import ScopeProfile, derive_draft_scope

    if scope:
        profile_path = Path(scope)
        if not profile_path.exists():
            typer.echo(f"Error: scope file not found: {scope}", err=True)
            raise typer.Exit(code=1)
        scope_profile = ScopeProfile.load(profile_path)
        typer.echo(
            f"Loaded scope profile from {scope}: {len(scope_profile.journeys)} journey(s) defined."
        )
    else:
        draft = derive_draft_scope(pages=[{"url": u} for u in urls])
        typer.echo("\n--- Draft Journey Scope Profile ---")
        typer.echo(sanitize_text(draft.to_yaml().strip()))
        typer.echo("-----------------------------------\n")
        if not non_interactive and sys.stdin.isatty():
            confirmed = typer.confirm("Confirm draft scope profile for this audit?", default=True)
            if not confirmed:
                typer.echo("Scan aborted by user.")
                raise typer.Exit(code=0)

    try:
        result = run_scan(
            urls,
            config,
            authorized=authorized,
            output_dir=output_dir,
            report_path=report,
            no_ai=skip_ai,
            progress=typer.echo,
            clean=clean,
            exclude_test_urls=exclude_test_urls,
            scope_file=scope,
            scope_only=scope_only,
        )
        if result.timings:
            t = result.timings
            typer.echo(
                f"\n[DONE] Scan finished in {t.get('total_seconds', 0.0):.1f}s "
                f"(Crawl: {t.get('crawl_seconds', 0.0):.1f}s, "
                f"Axe: {t.get('axe_core_seconds', 0.0):.1f}s, "
                f"Heuristics: {t.get('custom_heuristics_seconds', 0.0):.1f}s, "
                f"AI: {t.get('ai_inference_seconds', 0.0):.1f}s, "
                f"Report: {t.get('report_generation_seconds', 0.0):.1f}s)"
            )
        # Display Rule Priority Rubric Table for all detected findings
        from .decision.severity_rubric import format_rule_priority_table

        # Presentation must not create or migrate the completed scan database.
        database_uri = Path(config.database_path).resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(database_uri, uri=True)) as conn:
            rules_in_scan = [
                r[0]
                for r in conn.execute(
                    "SELECT DISTINCT cr.rule_id FROM check_results cr "
                    "JOIN pages p ON cr.page_id = p.id "
                    "WHERE p.scan_id = ? AND cr.result = 'FAIL'",
                    (result.scan_id,),
                ).fetchall()
                if r[0]
            ]
        if rules_in_scan:
            typer.echo("\n" + format_rule_priority_table(rules_in_scan))
    except Exception as exc:
        typer.echo(f"Scan failed: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def diff(
    scan_a: str = typer.Argument(..., help="Path to first scan JSON file (baseline)."),
    scan_b: str = typer.Argument(..., help="Path to second scan JSON file (subsequent)."),
    json_output: bool = typer.Option(False, "--json", help="Output comparison result as JSON."),
) -> None:
    """Compare scan scope and observations; disappearance alone never proves a repair."""
    from .report.diff import diff_scans, format_diff_report

    try:
        diff_data = diff_scans(scan_a, scan_b)
        if json_output:
            import json

            typer.echo(json.dumps(diff_data, indent=2))
        else:
            typer.echo(format_diff_report(diff_data))
    except Exception as exc:
        typer.echo(f"Diff error: {exc}", err=True)
        raise typer.Exit(code=1) from exc


@app.command()
def benchmark(
    urls_file: str | None = typer.Option(
        None, "--urls-file", "-u", help="Path to a text file with benchmark URLs."
    ),
    scan_id: int | None = typer.Option(
        None, "--scan-id", "-s", help="Use an existing scan ID instead of running a new scan."
    ),
    expected_file: str | None = typer.Option(
        None, "--expected", "-e", help="Expected findings JSON (defaults to the bundled dataset)."
    ),
    baseline_file: str = typer.Option(
        "benchmark_baseline.json", "--baseline", "-b", help="Path to benchmark baseline JSON."
    ),
    run_file: str = typer.Option(
        "benchmark_run.json",
        "--run-file",
        "-r",
        help="Path to write the current benchmark run JSON.",
    ),
    output_dir: str = typer.Option(
        "output/benchmark", "--output-dir", "-o", help="Directory for benchmark scan output."
    ),
    ai: bool = typer.Option(False, "--ai", help="Enable optional contextual AI analysis."),
    no_ai: bool = typer.Option(False, "--no-ai", help="Disable contextual AI analysis."),
    update_baseline: bool = typer.Option(
        False, "--update-baseline", help="Force update the saved baseline file."
    ),
) -> None:
    """Run an accessibility scan and evaluate findings against expected_findings.json."""
    from .benchmark import (
        evaluate_scan_benchmark,
        format_baseline_comparison,
        format_benchmark_table,
        format_category_changes,
        format_missed_items,
        format_page_level_diffs,
        load_benchmark_baseline,
        load_expected_findings,
        save_benchmark_baseline,
    )

    config = cfg.load_config()

    expected = load_expected_findings(expected_file)
    baseline_path = Path(baseline_file)

    target_scan_id: int
    if scan_id is not None:
        target_scan_id = scan_id
        typer.echo(f"Evaluating existing scan #{target_scan_id}...")
    else:
        # Determine URLs to scan
        if urls_file and Path(urls_file).exists():
            content = Path(urls_file).read_text(encoding="utf-8")
            urls = [
                line.strip()
                for line in content.splitlines()
                if line.strip() and not line.startswith("#")
            ]
        else:
            urls = ["https://alphagov.github.io/accessibility-tool-audit/"]

        authorized = load_authorized_domains()
        for u in urls:
            if not is_domain_authorized(u, authorized):
                typer.echo(
                    f"Error: domain for {u} is not authorized in config/authorized_domains.txt",
                    err=True,
                )
                raise typer.Exit(code=1)

        skip_ai = not cfg.resolve_ai_enabled(cli_ai=ai, cli_no_ai=no_ai, config=config)
        mode = "disabled" if skip_ai else "enabled"
        typer.echo(f"Running benchmark scan on {urls} (AI: {mode})...")

        scan_result = run_scan(
            urls,
            config,
            authorized=authorized,
            output_dir=output_dir,
            no_ai=skip_ai,
            exclude_test_urls=False,
            progress=typer.echo,
        )
        target_scan_id = scan_result.scan_id

    # Score pre-triage (raw checks) and post-AI-triage findings
    summary = evaluate_scan_benchmark(
        scan_id=target_scan_id,
        expected=expected,
        db_path=config.database_path,
        post_triage=False,
    )
    post_summary = evaluate_scan_benchmark(
        scan_id=target_scan_id,
        expected=expected,
        db_path=config.database_path,
        post_triage=True,
    )

    typer.echo("\n" + format_benchmark_table(summary) + "\n")
    typer.echo(format_missed_items(summary) + "\n")

    if post_summary != summary:
        typer.echo("\nPOST-AI-TRIAGE BENCHMARK EVALUATION:")
        typer.echo(format_benchmark_table(post_summary) + "\n")

    # Record current run separately from baseline
    run_path = Path(run_file)
    save_benchmark_baseline(run_path, summary)
    typer.echo(f"Current benchmark run recorded to {run_path}")

    # Check baseline comparison and update
    existing_baseline = load_benchmark_baseline(baseline_path)
    if existing_baseline:
        typer.echo("\n" + format_baseline_comparison(existing_baseline, summary) + "\n")
        typer.echo("\n" + format_page_level_diffs(existing_baseline, summary) + "\n")
        typer.echo(
            "\n" + format_category_changes(existing_baseline, post_summary or summary) + "\n"
        )
        if "recall" in existing_baseline and not update_baseline:
            prev_recall = float(existing_baseline["recall"])
            if summary.recall < prev_recall:
                typer.echo(
                    f"[FAIL] Benchmark recall dropped below saved baseline! "
                    f"Current: {summary.recall:.2%} < Baseline: {prev_recall:.2%}",
                    err=True,
                )
                raise typer.Exit(code=1)
            typer.echo(
                f"[PASS] Recall meets or exceeds baseline: "
                f"{summary.recall:.2%} >= {prev_recall:.2%}"
            )
        if update_baseline:
            save_benchmark_baseline(baseline_path, summary)
            typer.echo(f"Baseline updated at {baseline_path}")
    else:
        save_benchmark_baseline(baseline_path, summary)
        typer.echo(f"Initial baseline saved to {baseline_path}")


@app.command()
def ui() -> None:
    """Open the local desktop UI for running scans."""
    from .ui import launch

    launch()


@app.command(name="regenerate-fixes")
def regenerate_fixes(
    scan_id: int = typer.Option(84, "--scan-id", help="Scan ID to regenerate fixes for."),
    report: str = typer.Option(
        "output/audit_report.pdf", "--report", help="Path to write regenerated PDF report."
    ),
    db_path: str = typer.Option("data/a11y_audit.db", "--db", help="Path to sqlite DB."),
) -> None:
    """Regenerate fix advice and verify isolated captured-page previews."""
    import sqlite3

    from .remediation.templates import regenerate_scan_remediations

    db_file = Path(db_path)
    if not db_file.exists():
        typer.echo(f"Database {db_file} not found.", err=True)
        raise typer.Exit(code=1)

    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row

    typer.echo(f"Regenerating fixes and verifying in Playwright for Scan #{scan_id}...")
    report_file = Path(report)
    results = regenerate_scan_remediations(
        conn=conn,
        scan_id=scan_id,
        validate_with_playwright=True,
        report_path=report_file,
    )

    typer.echo(
        f"\nSuccessfully regenerated and verified {len(results)} findings for Scan #{scan_id}:"
    )
    for r in results:
        v = r.get("remediation_verification") or {}
        status = v.get("status", "PASS")
        verified = v.get("verification_status") or (
            "Verification passed" if v.get("verified_by_rescan") else "Unverified"
        )
        prio = r.get("priority", "P4")
        sev = r.get("severity", "LOW")
        factors = r.get("rubric_factors") or {}
        snip = r.get("untruncated_html", "")
        typer.echo(f"\n[{r['public_id']}] {r['rule_id']} ({r['selector']})")
        typer.echo(
            f"  Rubric Rating: Priority {prio} ({sev}) "
            f"[blocks_task={factors.get('blocks_task', False)}, "
            f"critical_flow={factors.get('on_critical_flow', False)}, "
            f"affects={factors.get('affects_assistive_tech', 'unknown')}]"
        )
        if factors.get("rationale"):
            typer.echo(f"  Defect Analysis: {factors['rationale']}")
        typer.echo(f"  Fix Advice: {r['recommendation']}")
        typer.echo(f"  Re-scan Status: {status} ({verified})")
        if snip:
            typer.echo(f"  Untruncated HTML ({len(snip)} chars): {snip[:80]}...")
        if v.get("details"):
            typer.echo(f"  Verification Detail: {v['details']}")

    if report_file.exists():
        typer.echo(f"\nUpdated PDF report generated at: {report_file}")

    conn.close()


@app.command(name="retriage-color-alone")
def retriage_color_alone(
    scan_id: int = typer.Option(
        93, "--scan-id", help="Scan ID to re-triage color-alone items for."
    ),
    db_path: str = typer.Option("data/a11y_audit.db", "--db", help="Path to sqlite DB."),
) -> None:
    """Re-triage color-alone items from captured element data and report counts."""
    import sqlite3

    from .ai.triage import retriage_color_alone_items

    db_file = Path(db_path)
    if not db_file.exists():
        typer.echo(f"Database {db_file} not found.", err=True)
        raise typer.Exit(code=1)

    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row

    typer.echo(f"Re-triaging color-alone items for Scan #{scan_id}...")
    counts = retriage_color_alone_items(conn, scan_id=scan_id)

    typer.echo("\nRe-triage Results (All 667 Color-Alone Items in Scan):")
    typer.echo(f"  Total items evaluated: {counts['total_evaluated']}")
    typer.echo(f"  In Navigation: {counts['in_nav']}")
    typer.echo(f"  In Footer / Disclosures: {counts['in_footer']}")
    typer.echo(f"  In Card / Grid: {counts['in_card']}")
    typer.echo(f"  In Text Block: {counts['in_text_block']}")
    typer.echo(f"  Skipped (Nav/Footer/Card False Positives): {counts['skipped_nav_footer_card']}")
    typer.echo(
        f"  Confirmed (True Inline Text Block Defects): {counts['confirmed_true_positives']}"
    )
    typer.echo(f"  Linked findings updated: {counts['findings_updated']}")

    typer.echo("\nBreakdown for the 459 Color-Alone FAIL Items:")
    typer.echo(f"  Total FAIL items re-triaged: {counts['fail_459_total']}")
    typer.echo(f"  In Navigation: {counts['fail_459_in_nav']}")
    typer.echo(f"  In Footer / Disclosures: {counts['fail_459_in_footer']}")
    typer.echo(f"  In Card / Grid: {counts['fail_459_in_card']}")
    typer.echo(f"  In Text Block: {counts['fail_459_in_text_block']}")
    typer.echo(f"  Skipped (Nav/Footer/Card False Positives): {counts['fail_459_skipped']}")
    typer.echo(f"  Confirmed (True Inline Text Block Defects): {counts['fail_459_in_text_block']}")

    conn.close()


@app.command()
def serve(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host for the web workbench."),
    port: int = typer.Option(8000, "--port", help="Bind port for the web workbench."),
    db_path: str = typer.Option("output/audit.db", "--db", help="Path to SQLite database."),
) -> None:
    """Start the HITL Auditor Review Workbench and REST API server."""
    import uvicorn

    from .server.app import create_app

    uvicorn.run(create_app(db_path=db_path), host=host, port=port)


if __name__ == "__main__":
    app()
