"""Terminal rendering of pipeline events.

Applied interaction principles, and why each one is here rather than being a
nicety:

**Visibility of system status.** An investigation makes network calls that can
take a minute. A silent spinner tells the user nothing and makes a slow run
indistinguishable from a hung one, so every stage announces what it is doing and
what it found.

**Progressive disclosure.** The default stream is one line per meaningful step.
``--verbose`` adds the detail; ``--quiet`` reduces it to the outcome. The same
run is legible to someone watching it and to a CI log nobody reads.

**Speak the user's language.** No stage codes, no internal identifiers in the
default view. "Reading failures from results.json" rather than "STAGE_INGEST
init".

**Errors are recoverable.** Every error prints what went wrong *and* the next
action, because an error message that does not say what to do next is an
interruption rather than help.
"""

from __future__ import annotations

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from ..core.errors import RCAError
from ..core.events import Event, Level, Stage

STAGE_LABELS = {
    Stage.INGEST: "read",
    Stage.CLUSTER: "group",
    Stage.TRIAGE: "triage",
    Stage.PLAN: "plan",
    Stage.GATHER: "gather",
    Stage.INVESTIGATE: "analyse",
    Stage.VERDICT: "verdict",
    Stage.REPORT: "report",
}

LEVEL_STYLES = {
    Level.DEBUG: "dim",
    Level.INFO: "",
    Level.WARN: "yellow",
    Level.ERROR: "red",
    Level.SUCCESS: "green",
}

LEVEL_MARKS = {
    Level.DEBUG: "·",
    Level.INFO: "→",
    Level.WARN: "!",
    Level.ERROR: "✗",
    Level.SUCCESS: "✓",
}


class ConsoleRenderer:
    """Streams events to the terminal at the requested verbosity."""

    def __init__(self, console: Console, *, verbose: bool = False, quiet: bool = False) -> None:
        self.console = console
        self.verbose = verbose
        self.quiet = quiet
        self._last_stage: Stage | None = None

    def __call__(self, event: Event) -> None:
        if self.quiet and event.level in {Level.DEBUG, Level.INFO}:
            return
        if event.level is Level.DEBUG and not self.verbose:
            return

        stage = STAGE_LABELS.get(event.stage, event.stage.value)
        style = LEVEL_STYLES[event.level]
        mark = LEVEL_MARKS[event.level]

        line = Text()
        line.append(f"  {mark} ", style=style or "dim")
        line.append(f"{stage:<8} ", style="dim")
        line.append(event.message, style=style)
        self.console.print(line)

        if self.verbose and event.detail:
            detail = " ".join(f"{k}={v}" for k, v in event.detail.items() if v not in (None, ""))
            if detail:
                self.console.print(Text(f"            {detail}", style="dim"))


def print_error(console: Console, error: Exception) -> None:
    """Render an error with its remedy, not just its message."""
    if isinstance(error, RCAError):
        body = Text(error.message)
        if error.hint:
            body.append("\n\n")
            body.append(error.hint, style="dim")
        console.print(Panel(body, title="[red]Problem[/red]", border_style="red", padding=(1, 2)))
    else:
        console.print(
            Panel(
                Text(f"{type(error).__name__}: {error}"),
                title="[red]Unexpected error[/red]",
                border_style="red",
                padding=(1, 2),
            )
        )


def summary_table(result) -> Table:
    """The at-a-glance answer, printed when a run finishes."""
    table = Table(
        show_header=True,
        header_style="dim",
        box=None,
        padding=(0, 2, 0, 0),
        title="Findings",
        title_style="bold",
        title_justify="left",
    )
    table.add_column("Tests", justify="right", style="dim")
    table.add_column("Fault domain")
    table.add_column("Confidence")
    table.add_column("Root cause", overflow="fold")

    band_colours = {
        "confirmed": "green",
        "likely": "cyan",
        "possible": "yellow",
        "speculative": "yellow",
        "unknown": "dim",
    }
    clusters = {c.fingerprint: c for c in result.clusters}

    ordered = sorted(
        result.verdicts,
        key=lambda v: -(clusters[v.cluster_fingerprint].count if v.cluster_fingerprint in clusters else 0),
    )
    for verdict in ordered:
        cluster = clusters.get(verdict.cluster_fingerprint)
        colour = band_colours.get(verdict.confidence_label, "dim")
        table.add_row(
            str(cluster.count if cluster else "?"),
            verdict.fault_domain.value.replace("_", " "),
            f"[{colour}]{verdict.confidence_label}[/{colour}]",
            verdict.headline,
        )
    return table
