"""Command-line interface for BlastDiff."""

from __future__ import annotations

import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from blastdiff import __version__
from blastdiff.core.models import (
    STORY_ORDER,
    DiffAnalysis,
    HazardSeverity,
    StoryBucket,
)
from blastdiff.engine import analyze_repository, run_verification
from blastdiff.export import render_agent_repair_prompt
from blastdiff.git_adapter import GitError
from blastdiff.mcp_server import run_mcp_stdio
from blastdiff.server import create_app

app = typer.Typer(
    name="blastdiff",
    help="Local-first AI diff review and blast-radius workbench.",
    add_completion=False,
    no_args_is_help=False,
    invoke_without_command=True,
)

console = Console()
err_console = Console(stderr=True)

STORY_LABELS: dict[StoryBucket, str] = {
    StoryBucket.CONTRACT: "CONTRACT & SCHEMA",
    StoryBucket.CORE: "CORE LOGIC",
    StoryBucket.TESTS: "TESTS",
    StoryBucket.CONFIG: "CONFIG",
    StoryBucket.DOCS: "DOCS",
}

SEVERITY_STYLES: dict[HazardSeverity, str] = {
    HazardSeverity.CRITICAL: "bold red",
    HazardSeverity.HIGH: "bold dark_orange",
    HazardSeverity.MEDIUM: "bold yellow",
}


def _configure_utf8_stdout() -> None:
    """Ensure stdout handles UTF-8 user repository data cleanly on Windows."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _format_coverage_pct(analysis: DiffAnalysis) -> str:
    proof = analysis.proof
    if proof.coverage_pct is not None:
        return f"{proof.coverage_pct:.1f}% ({proof.covered_added_lines}/{proof.added_lines_total} lines)"
    if proof.added_lines_total > 0:
        return f"N/A (0/{proof.added_lines_total} measured)"
    return "N/A (no executable additions)"


def _print_compact_banner(analysis: DiffAnalysis, url: str | None = None) -> None:
    """Print a concise mission summary to the terminal."""
    critical_high = sum(
        1 for h in analysis.hazards if h.severity in (HazardSeverity.CRITICAL, HazardSeverity.HIGH)
    )
    open_threads = sum(1 for t in analysis.threads if t.status == "open")

    lines = [
        f"[bold cyan]{analysis.repo_name}[/bold cyan]  "
        f"[white]{analysis.branch}[/white] vs [dim]{analysis.base_ref}[/dim]  "
        f"[dim]({analysis.analysis_ms} ms, Round {analysis.current_round})[/dim]",
        (
            f"Files: [bold]{len(analysis.files)}[/bold]  |  "
            f"Hazards: [{'bold red' if critical_high else 'bold green'}]{len(analysis.hazards)}[/]  |  "
            f"Untouched Callers: [{'bold red' if analysis.blast_radius.unmodified_callers_total else 'bold green'}]"
            f"{analysis.blast_radius.unmodified_callers_total}[/]  |  "
            f"Diff Coverage: [bold]{_format_coverage_pct(analysis)}[/bold]  |  "
            f"Open Threads: [bold]{open_threads}[/bold]"
        ),
    ]
    if url:
        lines.append(f"Workbench URL: [bold underline blue]{url}[/bold underline blue]  [dim](Ctrl+C to stop)[/dim]")

    console.print(Panel("\n".join(lines), title=f"BlastDiff v{__version__}", border_style="bright_blue"))


def _render_check_report(analysis: DiffAnalysis) -> None:
    """Render full Rich check tables for story buckets, blast radius, proof, and hazards."""
    _print_compact_banner(analysis)

    # Story Buckets table
    story_table = Table(title="Review Story Buckets", show_header=True, header_style="bold cyan")
    story_table.add_column("Bucket", style="bold")
    story_table.add_column("Files", justify="right")
    story_table.add_column("Additions", justify="right", style="green")
    story_table.add_column("Deletions", justify="right", style="red")
    story_table.add_column("Hazards", justify="right")

    for bucket in sorted(StoryBucket, key=lambda b: STORY_ORDER[b]):
        bucket_files = [f for f in analysis.files if f.story_bucket == bucket]
        if not bucket_files:
            continue
        adds = sum(f.additions for f in bucket_files)
        dels = sum(f.deletions for f in bucket_files)
        hz = sum(len(f.hazards) for f in bucket_files)
        story_table.add_row(
            STORY_LABELS[bucket],
            str(len(bucket_files)),
            f"+{adds}",
            f"-{dels}",
            f"[red]{hz}[/red]" if hz else "0",
        )

    if story_table.row_count == 0:
        console.print("[green]Working tree is clean. No diff changes detected.[/green]")
    else:
        console.print(story_table)

    # Blast Radius & Coverage Proof summary table
    br = analysis.blast_radius
    proof = analysis.proof
    metrics_table = Table(title="Blast Radius & Verification Proof", show_header=True, header_style="bold cyan")
    metrics_table.add_column("Signal", style="bold")
    metrics_table.add_column("Value")

    metrics_table.add_row("Changed Symbols", str(br.total_symbol_changes))
    metrics_table.add_row(
        "Signature Breaks",
        f"[bold red]{br.signature_breaks}[/bold red]" if br.signature_breaks else "[green]0[/green]",
    )
    metrics_table.add_row(
        "Removed Symbols",
        f"[bold red]{br.removed_symbols}[/bold red]" if br.removed_symbols else "[green]0[/green]",
    )
    metrics_table.add_row(
        "Untouched External Callers",
        f"[bold red]{br.unmodified_callers_total}[/bold red]" if br.unmodified_callers_total else "[green]0[/green]",
    )
    metrics_table.add_row("Coverage Source", proof.coverage_source or "None detected")
    metrics_table.add_row("Diff Line Coverage", _format_coverage_pct(analysis))
    metrics_table.add_row(
        "Static Test Reachability",
        f"{proof.statically_reached_symbols} reached / {proof.unreached_symbols} unreached symbols",
    )
    if proof.last_verify_command:
        status_label = "[bold green]PASS[/bold green]" if proof.last_verify_passed else "[bold red]FAIL[/bold red]"
        metrics_table.add_row("Last Verify Command", f"{status_label}  {proof.last_verify_command}")
    console.print(metrics_table)

    # Hazards table
    if analysis.hazards:
        hazard_table = Table(title="Detected Hazards", show_header=True, header_style="bold cyan")
        hazard_table.add_column("Severity", width=10)
        hazard_table.add_column("Location", style="cyan")
        hazard_table.add_column("Finding")
        hazard_table.add_column("Evidence", style="dim")

        severity_rank = {
            HazardSeverity.CRITICAL: 0,
            HazardSeverity.HIGH: 1,
            HazardSeverity.MEDIUM: 2,
        }
        for hazard in sorted(analysis.hazards, key=lambda h: (severity_rank[h.severity], h.file_path, h.line)):
            style = SEVERITY_STYLES[hazard.severity]
            sev_text = Text(hazard.severity.value.upper(), style=style)
            hazard_table.add_row(
                sev_text,
                f"{hazard.file_path}:{hazard.line}",
                hazard.title,
                hazard.evidence,
            )
        console.print(hazard_table)
    else:
        console.print("[bold green]No hazards detected.[/bold green]")


def _launch_workbench(
    repo: Path,
    base: str | None,
    staged: bool,
    coverage: Path | None,
    host: str,
    port: int,
    no_open: bool,
) -> None:
    """Analyze the repository, print a terminal summary, and start the local web workbench."""
    try:
        analysis = analyze_repository(
            repo_path=repo,
            base_ref=base,
            staged=staged,
            coverage_path=coverage,
            record_round=True,
        )
    except GitError as exc:
        err_console.print(f"[bold red]Git error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    url = f"http://{host}:{port}"
    _print_compact_banner(analysis, url=url)

    fastapi_app = create_app(
        repo_path=repo,
        base_ref=base,
        staged=staged,
        coverage_path=coverage,
    )

    if not no_open:
        timer = threading.Timer(0.6, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()

    uvicorn.run(fastapi_app, host=host, port=port, log_level="warning")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
    base: str | None = typer.Option(None, "--base", "-b", help="Base Git ref to diff against."),
    staged: bool = typer.Option(False, "--staged", help="Analyze staged changes only."),
    coverage: Path | None = typer.Option(None, "--coverage", "-c", help="Path to coverage XML or LCOV file."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host for the local web server."),
    port: int = typer.Option(4173, "--port", "-p", help="Bind port for the local web server."),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the browser automatically."),
    version: bool = typer.Option(False, "--version", "-V", is_eager=True, help="Show BlastDiff version and exit."),
) -> None:
    """Launch the local BlastDiff Web Review Workbench when no subcommand is specified."""
    if version:
        typer.echo(f"blastdiff {__version__}")
        raise typer.Exit(code=0)

    if ctx.invoked_subcommand is None:
        _launch_workbench(
            repo=repo,
            base=base,
            staged=staged,
            coverage=coverage,
            host=host,
            port=port,
            no_open=no_open,
        )


@app.command("open")
def open_workbench(
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
    base: str | None = typer.Option(None, "--base", "-b", help="Base Git ref to diff against."),
    staged: bool = typer.Option(False, "--staged", help="Analyze staged changes only."),
    coverage: Path | None = typer.Option(None, "--coverage", "-c", help="Path to coverage XML or LCOV file."),
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host for the local web server."),
    port: int = typer.Option(4173, "--port", "-p", help="Bind port for the local web server."),
    no_open: bool = typer.Option(False, "--no-open", help="Do not open the browser automatically."),
) -> None:
    """Analyze the repository and start the local BlastDiff Web Review Workbench."""
    _launch_workbench(
        repo=repo,
        base=base,
        staged=staged,
        coverage=coverage,
        host=host,
        port=port,
        no_open=no_open,
    )


@app.command("check")
def check_repo(
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
    base: str | None = typer.Option(None, "--base", "-b", help="Base Git ref to diff against."),
    staged: bool = typer.Option(False, "--staged", help="Analyze staged changes only."),
    coverage: Path | None = typer.Option(None, "--coverage", "-c", help="Path to coverage XML or LCOV file."),
    json_output: bool = typer.Option(False, "--json", help="Emit full DiffAnalysis JSON to stdout."),
    fail_on_hazard: bool = typer.Option(
        False,
        "--fail-on-hazard",
        help="Exit with code 1 if any CRITICAL or HIGH hazard is detected.",
    ),
) -> None:
    """Run deterministic diff, blast-radius, and coverage checks in the terminal."""
    try:
        analysis = analyze_repository(
            repo_path=repo,
            base_ref=base,
            staged=staged,
            coverage_path=coverage,
            record_round=True,
        )
    except GitError as exc:
        err_console.print(f"[bold red]Git error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_output:
        _configure_utf8_stdout()
        typer.echo(analysis.model_dump_json(indent=2))
    else:
        _render_check_report(analysis)

    if fail_on_hazard:
        has_blocking = any(
            h.severity in (HazardSeverity.CRITICAL, HazardSeverity.HIGH) for h in analysis.hazards
        )
        if has_blocking:
            raise typer.Exit(code=1)


@app.command(
    "verify",
    context_settings={"allow_extra_args": True, "ignore_unknown_options": True},
)
def verify_repo(
    ctx: typer.Context,
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
    base: str | None = typer.Option(None, "--base", "-b", help="Base Git ref to diff against."),
    staged: bool = typer.Option(False, "--staged", help="Analyze staged changes only."),
) -> None:
    """Run a verification/test command and update diff coverage proof.

    Example: blastdiff verify -- pytest --cov=src --cov-report=xml
    """
    cmd_args = list(ctx.args)
    if cmd_args and cmd_args[0] == "--":
        cmd_args = cmd_args[1:]

    if not cmd_args:
        err_console.print(
            "[bold red]Error:[/bold red] Provide a command to run, e.g. "
            "`blastdiff verify -- pytest --cov=src --cov-report=xml`"
        )
        raise typer.Exit(code=2)

    try:
        result: dict[str, Any] = run_verification(
            repo_path=repo,
            command=cmd_args,
            base_ref=base,
            staged=staged,
        )
    except GitError as exc:
        err_console.print(f"[bold red]Git error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    passed = bool(result.get("passed", result.get("returncode", result.get("exit_code", 1)) == 0))
    returncode = int(result.get("returncode", result.get("exit_code", 0 if passed else 1)))
    command_display = result.get("command") or " ".join(cmd_args)
    output_text = str(result.get("output") or result.get("stdout") or "").strip()
    stderr_text = str(result.get("stderr") or "").strip()

    status_badge = "[bold green]PASSED[/bold green]" if passed else "[bold red]FAILED[/bold red]"
    console.print(f"Verification {status_badge} (exit {returncode}): [cyan]{command_display}[/cyan]")

    if output_text:
        tail = "\n".join(output_text.splitlines()[-20:])
        console.print(Panel(tail, title="Command Output (tail)", border_style="dim"))
    if stderr_text and stderr_text not in output_text:
        tail_err = "\n".join(stderr_text.splitlines()[-15:])
        err_console.print(Panel(tail_err, title="Stderr (tail)", border_style="red"))

    # Display updated diff coverage proof
    analysis_obj = result.get("analysis")
    updated_analysis: DiffAnalysis | None = None
    if isinstance(analysis_obj, DiffAnalysis):
        updated_analysis = analysis_obj
    elif isinstance(analysis_obj, dict):
        try:
            updated_analysis = DiffAnalysis.model_validate(analysis_obj)
        except Exception:
            updated_analysis = None

    if updated_analysis is None:
        try:
            updated_analysis = analyze_repository(
                repo_path=repo,
                base_ref=base,
                staged=staged,
                record_round=False,
            )
        except GitError:
            updated_analysis = None

    if updated_analysis is not None:
        proof_table = Table(title="Updated Diff Coverage Proof", show_header=True, header_style="bold cyan")
        proof_table.add_column("Metric", style="bold")
        proof_table.add_column("Value")
        proof_table.add_row("Coverage Source", updated_analysis.proof.coverage_source or "None detected")
        proof_table.add_row("Diff Line Coverage", _format_coverage_pct(updated_analysis))
        proof_table.add_row("Covered Added Lines", str(updated_analysis.proof.covered_added_lines))
        proof_table.add_row("Uncovered Added Lines", str(updated_analysis.proof.uncovered_added_lines))
        console.print(proof_table)
    else:
        cov_pct = result.get("coverage_pct")
        if cov_pct is not None:
            console.print(f"Updated Diff Coverage: [bold]{cov_pct}%[/bold]")

    if not passed:
        raise typer.Exit(code=returncode if returncode != 0 else 1)


@app.command("export")
def export_prompt(
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
    base: str | None = typer.Option(None, "--base", "-b", help="Base Git ref to diff against."),
    staged: bool = typer.Option(False, "--staged", help="Analyze staged changes only."),
    include_hazards: bool = typer.Option(
        True,
        "--include-hazards/--no-hazards",
        help="Include automated deterministic hazards in the Agent Repair Prompt.",
    ),
) -> None:
    """Print the Agent Repair Prompt Markdown to stdout."""
    try:
        analysis = analyze_repository(
            repo_path=repo,
            base_ref=base,
            staged=staged,
            record_round=False,
        )
    except GitError as exc:
        err_console.print(f"[bold red]Git error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    markdown = render_agent_repair_prompt(analysis, include_hazards=include_hazards)
    _configure_utf8_stdout()
    typer.echo(markdown)


@app.command("mcp")
def start_mcp(
    repo: Path = typer.Option(Path("."), "--repo", "-r", help="Path to the Git repository."),
) -> None:
    """Start the BlastDiff MCP server over stdio."""
    run_mcp_stdio(str(repo))
