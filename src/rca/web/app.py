"""Dashboard: each source's sync status and history, a "Sync now" button, and search over the index.

Server-rendered with Jinja2; HTMX swaps in the parts that change. No JavaScript build step.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from rca.index.embed import EmbeddingError
from rca.runtime import Runtime, open_runtime
from rca.status import SourceStatus
from rca.web.schemas import Hit, SearchResults, Source

ACTION_LABELS = {"created": "Added", "restored": "Restored", "updated": "Modified", "removed": "Removed"}


def ago(when: datetime | None) -> str:
    if when is None:
        return "never"
    seconds = int((datetime.now(UTC) - when).total_seconds())
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


templates = Jinja2Templates(directory=Path(__file__).parent / "templates")
templates.env.filters["ago"] = ago
templates.env.globals["action_labels"] = ACTION_LABELS


def create_app(runtime: Runtime | None = None) -> FastAPI:
    """The dashboard app. Pass a runtime in tests; otherwise one is opened from rca.yaml at start-up."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if runtime is not None:
            yield
            return
        async with open_runtime() as opened:
            app.state.runtime = opened
            yield

    app = FastAPI(title="RCA bot", lifespan=lifespan)
    app.state.runtime = runtime
    app.state.sync_tasks = {}

    async def status_of(request: Request, source_id: str) -> SourceStatus:
        rt: Runtime = request.app.state.runtime
        if source_id not in rt.connectors:
            raise HTTPException(404, f"No source {source_id!r}")
        status = await rt.status(source_id)
        task = request.app.state.sync_tasks.get(source_id)
        status.syncing = task is not None and not task.done()
        return status

    @app.get("/", response_class=HTMLResponse)
    async def dashboard(request: Request) -> HTMLResponse:
        sources = [await status_of(request, source_id) for source_id in request.app.state.runtime.connectors]
        return templates.TemplateResponse(request, "dashboard.html", {"sources": sources})

    @app.get("/sources/{source_id}", response_class=HTMLResponse)
    async def source_card(request: Request, source_id: str) -> HTMLResponse:
        return templates.TemplateResponse(request, "_source_card.html", {"s": await status_of(request, source_id)})

    def start_sync_task(request: Request, source_id: str) -> None:
        """Run the sync in the background; the dashboard polls the source until it finishes."""
        rt: Runtime = request.app.state.runtime
        if source_id not in rt.connectors:
            raise HTTPException(404, f"No source {source_id!r}")
        tasks: dict[str, asyncio.Task[object]] = request.app.state.sync_tasks
        if source_id not in tasks or tasks[source_id].done():
            tasks[source_id] = asyncio.create_task(rt.sync(source_id, trigger="dashboard"))

    @app.post("/sources/{source_id}/sync", response_class=HTMLResponse)
    async def start_sync(request: Request, source_id: str) -> HTMLResponse:
        start_sync_task(request, source_id)
        return await source_card(request, source_id)

    @app.get("/search", response_class=HTMLResponse)
    async def search(request: Request, q: str = "", fresh: bool = False) -> HTMLResponse:
        rt: Runtime = request.app.state.runtime
        hits, error = [], None
        try:
            hits = await rt.search(q, fresh=fresh)
        except EmbeddingError as exc:
            error = str(exc)
        return templates.TemplateResponse(request, "_search_results.html", {"hits": hits, "error": error, "q": q})

    # JSON API used by the React dashboard (frontend/).

    @app.get("/api/sources")
    async def api_sources(request: Request) -> list[Source]:
        source_ids = request.app.state.runtime.connectors
        return [Source.from_status(await status_of(request, source_id)) for source_id in source_ids]

    @app.get("/api/sources/{source_id}")
    async def api_source(request: Request, source_id: str) -> Source:
        return Source.from_status(await status_of(request, source_id))

    @app.post("/api/sources/{source_id}/sync", status_code=202)
    async def api_start_sync(request: Request, source_id: str) -> Source:
        start_sync_task(request, source_id)
        return Source.from_status(await status_of(request, source_id))

    @app.get("/api/search")
    async def api_search(
        request: Request,
        q: Annotated[str, Query(min_length=1)],
        fresh: bool = False,
        limit: Annotated[int, Query(ge=1, le=20)] = 5,
    ) -> SearchResults:
        rt: Runtime = request.app.state.runtime
        try:
            hits = await rt.search(q, limit=limit, fresh=fresh)
        except EmbeddingError as error:
            raise HTTPException(503, str(error)) from error
        return SearchResults(query=q, fresh=fresh, hits=[Hit.from_hit(hit) for hit in hits])

    return app
