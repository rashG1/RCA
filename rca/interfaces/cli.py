"""Command line interface.

    rca analyze results.json      investigate a set of failures
    rca plan results.json         show what it *would* read — costs nothing
    rca doctor                    check every backend and data source
    rca index                     build the specification index
    rca history                   what has been failing, over time
    rca feedback <fp> <verdict>   record a human ruling
    rca serve                     start the HTTP API and web console

``plan`` before ``analyze`` is the intended workflow rather than a debugging
aid: it prints exactly which sources will be read for each failure, makes no
model calls, and costs nothing — so the first thing a new user does is
understand the system, not spend on it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..core.config import Config, load_config
from ..core.errors import RCAError
from ..core.events import EventBus
from ..engine.pipeline import Pipeline
from ..ingest import supported_formats
from ..knowledge.indexer import SpecIndexer
from ..llm.cache import CompletionCache
from ..llm.registry import available_providers, build_all, build_provider
from ..report.render import ReportRenderer
from ..store.history import HistoryStore
from .console import ConsoleRenderer, print_error, summary_table

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Evidence-driven root cause analysis for end-to-end test failures.",
)
console = Console()


def _load(config_path: Optional[str], overrides: dict | None = None) -> Config:
    return load_config(config_path, overrides)


def _bus(verbose: bool = False, quiet: bool = False) -> EventBus:
    bus = EventBus()
    bus.subscribe(ConsoleRenderer(console, verbose=verbose, quiet=quiet))
    return bus


# --------------------------------------------------------------------------- #


@app.command()
def analyze(
    source: str = typer.Argument(..., help="Error sheet, Playwright JSON, JUnit XML, or a directory of them."),
    config: Optional[str] = typer.Option(None, "--config", "-c", help="Path to rca.yaml."),
    provider: Optional[str] = typer.Option(None, "--provider", help="claude_cli | anthropic | openai_compat."),
    model: Optional[str] = typer.Option(None, "--model", "-m", help="Override the model id."),
    budget: Optional[float] = typer.Option(None, "--budget-usd", help="Hard spend ceiling for this run."),
    max_clusters: Optional[int] = typer.Option(None, "--max-clusters", help="Investigate at most N clusters."),
    only: Optional[str] = typer.Option(None, "--only", help="Comma-separated fingerprints to investigate."),
    formats: Optional[str] = typer.Option(None, "--format", "-f", help="markdown,html,json"),
    out: Optional[str] = typer.Option(None, "--out", "-o", help="Report output directory."),
    no_cache: bool = typer.Option(False, "--no-cache", help="Ignore the completion cache."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
    quiet: bool = typer.Option(False, "--quiet", "-q"),
) -> None:
    """Investigate a set of test failures and write a report."""
    overrides: dict = {}
    if provider or model or no_cache:
        overrides["llm"] = {}
        if provider:
            overrides["llm"]["provider"] = provider
        if model:
            overrides["llm"]["model"] = model
        if no_cache:
            overrides["llm"]["cache"] = False
    if budget is not None:
        overrides["budget"] = {"max_usd": budget}
    if formats or out:
        overrides["report"] = {}
        if formats:
            overrides["report"]["formats"] = [f.strip() for f in formats.split(",") if f.strip()]
        if out:
            overrides["report"]["out_dir"] = out

    try:
        cfg = _load(config, overrides)
        bus = _bus(verbose, quiet)
        pipeline = Pipeline(cfg, bus)

        if not quiet:
            console.print(
                Panel(
                    Text.assemble(
                        ("Model backend  ", "dim"), (f"{cfg.llm.provider} · {cfg.llm.model}\n", ""),
                        ("Budget         ", "dim"),
                        (f"${cfg.budget.max_usd:.2f} · {cfg.budget.max_llm_calls} calls · "
                         f"{cfg.budget.max_wall_clock_s}s\n", ""),
                        ("Redaction      ", "dim"),
                        ("on" if cfg.redaction.enabled else "OFF — evidence is sent unscrubbed",
                         "" if cfg.redaction.enabled else "yellow"),
                    ),
                    title=f"[bold]{cfg.project.name}[/bold]",
                    border_style="dim",
                    padding=(1, 2),
                )
            )

        result = pipeline.run(
            source,
            max_clusters=max_clusters,
            only_fingerprints=[f.strip() for f in only.split(",")] if only else None,
        )

        written = ReportRenderer(cfg).write(result)

        console.print()
        console.print(summary_table(result))
        console.print()
        for path in written:
            console.print(Text.assemble(("  report  ", "dim"), (str(path), "cyan")))
        console.print(Text(f"  spend   {pipeline.budget.summary()}", style="dim"))

        if pipeline.redactor.hits:
            console.print(
                Text(
                    f"  privacy {len(pipeline.redactor.hits)} secret(s) redacted before leaving this machine",
                    style="dim",
                )
            )

    except RCAError as exc:
        print_error(console, exc)
        raise typer.Exit(1) from exc
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted.[/yellow] Nothing was left in an inconsistent state.")
        raise typer.Exit(130) from None


@app.command()
def plan(
    source: str = typer.Argument(..., help="Failure input to plan against."),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Show which sources would be read, without calling a model. Costs nothing."""
    try:
        cfg = _load(config)
        bus = _bus(verbose)
        pipeline = Pipeline(cfg, bus)
        result = pipeline.run(source, plan_only=True)

        console.print()
        for cluster in result.clusters:
            plan_for = next(
                (p for p in result.plans if p.cluster_fingerprint == cluster.fingerprint), None
            )
            table = Table(box=None, show_header=True, header_style="dim", padding=(0, 2, 0, 0))
            table.add_column("Source")
            table.add_column("Query", overflow="fold")
            table.add_column("Why", overflow="fold", style="dim")
            for query in (plan_for.queries if plan_for else []):
                table.add_row(query.source.value, query.query[:70] or "—", query.reason)

            console.print(
                Panel(
                    table,
                    title=(
                        f"[bold]{cluster.fingerprint}[/bold] · {cluster.count} test(s) · "
                        f"{cluster.category} ({cluster.category_confidence:.0%})"
                    ),
                    subtitle=(plan_for.focus[:100] if plan_for else ""),
                    border_style="dim",
                    padding=(1, 2),
                )
            )
            for note in (plan_for.notes if plan_for else []):
                console.print(Text(f"  ! {note}", style="yellow"))
            console.print()

        console.print(
            Text(
                "No model calls were made. Run `rca analyze` on the same input to investigate.",
                style="dim",
            )
        )
    except RCAError as exc:
        print_error(console, exc)
        raise typer.Exit(1) from exc


@app.command()
def doctor(
    config: Optional[str] = typer.Option(None, "--config", "-c"),
) -> None:
    """Check every model backend and data source, and say how to fix what is broken."""
    try:
        cfg = _load(config)
    except RCAError as exc:
        print_error(console, exc)
        raise typer.Exit(1) from exc

    console.print()
    console.print(Text("Model backends", style="bold"))
    providers = build_all(cfg)
    for name, description in available_providers().items():
        instance = providers.get(name)
        if instance is None:
            continue
        ok, status = instance.health()
        active = " (active)" if name == cfg.llm.provider else ""
        console.print(
            Text.assemble(
                ("  ✓ " if ok else "  ✗ ", "green" if ok else "red"),
                (f"{name}{active}", "bold" if active else ""),
                (f" — {status}", "dim"),
            )
        )
        if not ok:
            console.print(Text(f"      {description}", style="dim"))

    console.print()
    console.print(Text("Data sources", style="bold"))
    from ..engine.collector import Collector

    collector = Collector(cfg, EventBus())
    for source, (ok, status) in collector.availability().items():
        console.print(
            Text.assemble(
                ("  ✓ " if ok else "  · ", "green" if ok else "yellow"),
                (source.value, ""),
                (f" — {status}", "dim"),
            )
        )

    console.print()
    console.print(Text("Configuration", style="bold"))
    console.print(Text(f"  config file   {cfg.source_path or '(defaults — no rca.yaml found)'}", style="dim"))
    console.print(Text(f"  code root     {cfg.code_root}", style="dim"))
    console.print(Text(f"  redaction     {'enabled' if cfg.redaction.enabled else 'DISABLED'}", style="dim"))

    from ..engine.prompts import PromptLibrary

    customised = PromptLibrary(cfg.resolve(cfg.triage.prompts_dir)).customised()
    console.print(
        Text(f"  prompts       {', '.join(customised) if customised else 'built-in defaults'}", style="dim")
    )
    console.print()


@app.command(name="index")
def index_specs(
    config: Optional[str] = typer.Option(None, "--config", "-c"),
    force: bool = typer.Option(False, "--force", help="Rebuild even if nothing changed."),
    verbose: bool = typer.Option(False, "--verbose", "-v"),
) -> None:
    """Build the product-specification index used for semantic retrieval."""
    try:
        cfg = _load(config)
        bus = _bus(verbose)
        store = SpecIndexer(cfg, bus).build(force=force)
        console.print()
        console.print(Text.assemble(("  ✓ ", "green"), (store.describe(), "")))
        for note in store.notes:
            console.print(Text(f"    {note}", style="yellow"))
    except RCAError as exc:
        print_error(console, exc)
        raise typer.Exit(1) from exc


@app.command()
def history(
    config: Optional[str] = typer.Option(None, "--config", "-c"),
    limit: int = typer.Option(10, "--limit", "-n"),
) -> None:
    """Show recurring failures and recent runs."""
    cfg = _load(config)
    store = HistoryStore(cfg.resolve(cfg.sources.history.db))

    offenders = store.top_offenders(limit)
    if offenders:
        table = Table(title="Most persistent failures", box=None, header_style="dim", title_justify="left")
        table.add_column("Fingerprint")
        table.add_column("Failures", justify="right")
        table.add_column("Days", justify="right")
        table.add_column("Category")
        table.add_column("Signature", overflow="fold", style="dim")
        for row in offenders:
            table.add_row(
                row["fingerprint"],
                str(row["total"]),
                str(row["days"]),
                row["category"] or "—",
                (row["signature"] or "")[:70],
            )
        console.print()
        console.print(table)

    runs = store.recent_runs(limit)
    if runs:
        table = Table(title="Recent runs", box=None, header_style="dim", title_justify="left")
        table.add_column("Run")
        table.add_column("When", style="dim")
        table.add_column("Failures", justify="right")
        table.add_column("Clusters", justify="right")
        table.add_column("Cost", justify="right")
        for run in runs:
            table.add_row(
                run["run_id"],
                str(run["started_at"])[:19],
                str(run["records"]),
                str(run["clusters"]),
                f"${run['cost_usd']:.3f}",
            )
        console.print()
        console.print(table)

    if not offenders and not runs:
        console.print("\n[dim]No history yet. Run `rca analyze` first.[/dim]")
    console.print()


@app.command()
def feedback(
    fingerprint: str = typer.Argument(..., help="Cluster fingerprint from a report."),
    verdict: str = typer.Argument(..., help="Your ruling, e.g. 'confirmed product bug' or 'known flake'."),
    config: Optional[str] = typer.Option(None, "--config", "-c"),
    domain: Optional[str] = typer.Option(None, "--domain", help="product_defect | test_defect | test_data | environment | infrastructure | flake"),
    note: str = typer.Option("", "--note", help="Anything a future reader should know."),
    reviewer: str = typer.Option("", "--reviewer"),
) -> None:
    """Record a human ruling on a fingerprint.

    Future runs surface this ahead of their own reasoning and defer to it, which
    is how the system stops re-litigating a question your team already settled.
    """
    cfg = _load(config)
    store = HistoryStore(cfg.resolve(cfg.sources.history.db))
    store.record_feedback(
        fingerprint, verdict, fault_domain=domain or "", note=note, reviewer=reviewer
    )
    console.print(
        f"\n  [green]✓[/green] Recorded. Future investigations of [bold]{fingerprint}[/bold] "
        f"will lead with your ruling.\n"
    )


@app.command()
def formats() -> None:
    """List the failure formats that can be ingested."""
    table = Table(box=None, header_style="dim", title="Supported inputs", title_justify="left")
    table.add_column("Format")
    table.add_column("Description", style="dim")
    for name, description in supported_formats().items():
        table.add_row(name, description)
    console.print()
    console.print(table)
    console.print(
        "\n[dim]Detection is by content, not extension. Point `rca analyze` at a "
        "directory to merge every recognised file in it.[/dim]\n"
    )


@app.command(name="clear-cache")
def clear_cache(config: Optional[str] = typer.Option(None, "--config", "-c")) -> None:
    """Empty the model completion cache."""
    cfg = _load(config)
    removed = CompletionCache(cfg.resolve(cfg.llm.cache_dir)).clear()
    console.print(f"\n  [green]✓[/green] Cleared {removed} cached completion(s).\n")


@app.command()
def serve(
    config: Optional[str] = typer.Option(None, "--config", "-c"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Start the HTTP API and web console."""
    try:
        import uvicorn
    except ImportError:
        console.print(
            "\n[red]The server extras are not installed.[/red]\n"
            "  pip install 'rca-copilot[server]'\n"
        )
        raise typer.Exit(1) from None

    from .api import create_app

    cfg = _load(config)
    console.print(f"\n  Web console → [cyan]http://{host}:{port}/[/cyan]")
    console.print(f"  API docs    → [cyan]http://{host}:{port}/docs[/cyan]\n")
    uvicorn.run(create_app(cfg), host=host, port=port, log_level="warning")


@app.command(name="init")
def init_project(
    directory: str = typer.Argument(".", help="Where to write the starter configuration."),
    force: bool = typer.Option(False, "--force", help="Overwrite existing files."),
) -> None:
    """Write a starter config/ directory into a project."""
    from ..scaffold import scaffold

    target = Path(directory).expanduser().resolve()
    written, skipped = scaffold(target, force=force)

    console.print()
    for path in written:
        console.print(Text.assemble(("  created  ", "green"), (str(path.relative_to(target)), "")))
    for path in skipped:
        console.print(
            Text.assemble(("  exists   ", "yellow"), (f"{path.relative_to(target)} (use --force)", "dim"))
        )
    console.print(
        "\n[dim]Next: edit config/rca.yaml, then run `rca doctor` to check your setup.[/dim]\n"
    )


def main() -> None:
    app()


if __name__ == "__main__":
    main()
