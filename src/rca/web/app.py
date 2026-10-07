"""The dashboard's backend: a JSON API under /api, and the built React app (frontend/) at /.

`npm run build` in frontend/ writes the app into rca/web/static.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from rca.index.embed import EmbeddingError
from rca.runtime import Runtime, open_runtime
from rca.status import SourceStatus
from rca.web.schemas import Hit, SearchResults, Source

STATIC_DIR = Path(__file__).parent / "static"
NOT_BUILT = "The dashboard isn't built yet. Run: cd frontend && npm install && npm run build"


def create_app(runtime: Runtime | None = None, static_dir: Path = STATIC_DIR) -> FastAPI:
    """Pass a runtime in tests; otherwise one is opened from rca.yaml at start-up."""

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

    def start_sync_task(request: Request, source_id: str) -> None:
        """Run the sync in the background; the dashboard polls the source until it finishes."""
        rt: Runtime = request.app.state.runtime
        if source_id not in rt.connectors:
            raise HTTPException(404, f"No source {source_id!r}")
        tasks: dict[str, asyncio.Task[object]] = request.app.state.sync_tasks
        if source_id not in tasks or tasks[source_id].done():
            tasks[source_id] = asyncio.create_task(rt.sync(source_id, trigger="dashboard"))

    @app.get("/api/sources")
    async def list_sources(request: Request) -> list[Source]:
        source_ids = request.app.state.runtime.connectors
        return [Source.from_status(await status_of(request, source_id)) for source_id in source_ids]

    @app.get("/api/sources/{source_id}")
    async def get_source(request: Request, source_id: str) -> Source:
        return Source.from_status(await status_of(request, source_id))

    @app.post("/api/sources/{source_id}/sync", status_code=202)
    async def sync_source(request: Request, source_id: str) -> Source:
        start_sync_task(request, source_id)
        return Source.from_status(await status_of(request, source_id))

    @app.get("/api/search")
    async def search(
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

    # Mounted last, so /api routes win over the app's files.
    if (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    else:

        @app.get("/", response_class=PlainTextResponse)
        async def not_built() -> str:
            return NOT_BUILT

    return app
