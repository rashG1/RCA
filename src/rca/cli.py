"""Command line: rca sync, rca search, rca status and rca serve."""

from __future__ import annotations

import asyncio
import sys
from typing import Annotated

import typer

from rca.runtime import open_runtime

app = typer.Typer(help="RCA bot", no_args_is_help=True)


@app.callback()
def _setup() -> None:
    # Windows consoles may not encode every character in page titles; print a "?" rather than crash.
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # type: ignore[union-attr]


@app.command()
def sync(
    source: Annotated[str | None, typer.Argument(help="Source id from rca.yaml. Default: every source.")] = None,
    allow_mass_removal: Annotated[bool, typer.Option(help="Remove pages even if most of them disappeared.")] = False,
) -> None:
    """Load new and changed pages into the index, and remove deleted ones."""
    if not asyncio.run(_sync(source, allow_mass_removal)):
        raise typer.Exit(1)


async def _sync(source: str | None, allow_mass_removal: bool) -> bool:
    ok = True
    async with open_runtime() as runtime:
        for source_id in [source] if source else list(runtime.connectors):
            result = await runtime.sync(source_id, trigger="cli", allow_mass_removal=allow_mass_removal)
            typer.echo(
                f"{source_id}: {result.status}. {result.pages_seen} pages listed: {result.created} added, "
                f"{result.updated} modified, {result.removed} removed, {result.unchanged} unchanged. "
                f"Chunks: {result.embedded} embedded, {result.reused} reused."
            )
            for change in result.changes:
                versions = f"v{change['from_version'] or '-'} -> v{change['to_version'] or '-'}"
                typer.echo(f"  {change['action']:<9} {change['title']} ({versions})")
            if result.message:
                typer.echo(f"  {result.message}")
            ok = ok and result.status in ("succeeded", "skipped")
    return ok


@app.command()
def search(
    query: str,
    limit: Annotated[int, typer.Option(help="Number of results.")] = 5,
    fresh: Annotated[bool, typer.Option(help="Check each result's page against the source first.")] = False,
) -> None:
    """Search the index, to check what was loaded."""
    asyncio.run(_search(query, limit, fresh))


async def _search(query: str, limit: int, fresh: bool) -> None:
    async with open_runtime() as runtime:
        hits = await runtime.search(query, limit=limit, fresh=fresh)
        if not hits:
            typer.echo("No matches.")
        for number, hit in enumerate(hits, start=1):
            ranks = f"meaning #{hit.vector_rank or '-'}, keywords #{hit.keyword_rank or '-'}"
            typer.echo(f"{number}. {hit.title} > {hit.heading}  (v{hit.version}, {hit.freshness}, {ranks})")
            typer.echo(f"   {hit.url}")
            typer.echo("   " + hit.body[:300].replace("\n", "\n   "))


@app.command()
def status() -> None:
    """Show each source's last sync and what is indexed."""
    asyncio.run(_status())


async def _status() -> None:
    async with open_runtime() as runtime:
        for source_id in runtime.connectors:
            state = await runtime.status(source_id)
            last = state.last_success_at.isoformat(timespec="seconds") if state.last_success_at else "never"
            typer.echo(f"{source_id} ({state.name}): {state.state}. {state.pages} pages, {state.chunks} chunks.")
            typer.echo(f"  Last successful sync: {last}")
            if state.last_run and state.last_run["message"]:
                typer.echo(f"  {state.last_run['message']}")


@app.command()
def serve(
    host: Annotated[str, typer.Option()] = "127.0.0.1",
    port: Annotated[int, typer.Option()] = 8000,
) -> None:
    """Start the dashboard."""
    import uvicorn

    uvicorn.run("rca.web.app:create_app", factory=True, host=host, port=port)
