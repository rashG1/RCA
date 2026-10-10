"""The dashboard's backend: a JSON API under /api, and the built React app (frontend/) at /.

`npm run build` in frontend/ writes the app into rca/web/static.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from rca.failures import gather
from rca.index.embed import EmbeddingError
from rca.runtime import Runtime, open_runtime
from rca.sources.excel import ExcelSource, GraphError
from rca.status import SourceStatus
from rca.web.schemas import (
    ColumnChoice,
    ExcelLayout,
    ExcelSourceState,
    FailureEvidenceOut,
    FailureRequest,
    Hit,
    SearchResults,
    Source,
    SpecRowOut,
    Workbook,
    WorkbookChoices,
)

STATIC_DIR = Path(__file__).parent / "static"
NOT_BUILT = "The dashboard isn't built yet. Run: cd frontend && npm install && npm run build"


async def _excel_call[T](call: Awaitable[T]) -> T:
    """Run a Graph call, turning its failures into statuses the dashboard can act on.

    409 means "sign in again" — the stored token is spent, so retrying is pointless.
    """
    try:
        return await call
    except GraphError as failure:
        raise HTTPException(409 if failure.reconnect else 502, str(failure)) from failure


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
    app.state.oauth_states = {}  # one-time state -> (source id, PKCE verifier); a callback can't be forged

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

    # Excel test specs, read live from Microsoft Graph. The dashboard drives sign-in and column choice.

    def excel_source(request: Request, source_id: str) -> ExcelSource:
        source = request.app.state.runtime.excel.get(source_id)
        if source is None:
            raise HTTPException(404, f"No excel source {source_id!r}")
        return source

    @app.get("/api/excel")
    async def list_excel_sources(request: Request) -> list[ExcelSourceState]:
        sources: dict[str, ExcelSource] = request.app.state.runtime.excel
        states = await asyncio.gather(*(source.status() for source in sources.values()))
        return [ExcelSourceState.from_status(state) for state in states]

    @app.get("/api/excel/callback")
    async def finish_sign_in(
        request: Request, state: str, code: str = "", error_description: str = ""
    ) -> RedirectResponse:
        """Where Microsoft sends the user back. One fixed path, so it can be registered in the Azure app."""
        pending = request.app.state.oauth_states.pop(state, None)
        if pending is None:
            raise HTTPException(400, "This sign-in link has expired. Start again from the dashboard.")
        source_id, verifier = pending
        if not code:
            return RedirectResponse(f"/?excel_error={error_description or 'sign-in was cancelled'}")
        try:
            await excel_source(request, source_id).graph.connect(code, verifier)
        except GraphError as failure:
            return RedirectResponse(f"/?excel_error={failure}")
        return RedirectResponse("/?excel=connected")

    @app.get("/api/excel/{source_id}/sign-in")
    async def start_sign_in(request: Request, source_id: str) -> dict[str, str]:
        """The Microsoft sign-in URL for the dashboard to send the browser to."""
        state = secrets.token_urlsafe(16)
        url, verifier = excel_source(request, source_id).graph.authorize_url(state)
        request.app.state.oauth_states[state] = (source_id, verifier)
        return {"url": url}

    @app.get("/api/excel/{source_id}/workbooks")
    async def list_workbooks(request: Request, source_id: str, q: str = "") -> WorkbookChoices:
        """Workbooks from both storages. `onedrive_error` explains an empty OneDrive half, if it failed."""
        refs, failure = await excel_source(request, source_id).available_workbooks(q)
        return WorkbookChoices(workbooks=[Workbook.from_ref(ref) for ref in refs], onedrive_error=failure)

    @app.post("/api/excel/{source_id}/workbook")
    async def choose_workbook(
        request: Request,
        source_id: str,
        item_id: Annotated[str, Query()],
        storage: Annotated[Literal["onedrive", "local"], Query()] = "onedrive",
    ) -> list[ExcelLayout]:
        """Remember the workbook and discover its sheet layouts in one step."""
        layouts = await _excel_call(excel_source(request, source_id).pick_workbook(item_id, storage))
        return [ExcelLayout.from_layout(layout) for layout in layouts]

    @app.post("/api/excel/{source_id}/discover")
    async def rediscover(request: Request, source_id: str) -> list[ExcelLayout]:
        layouts = await _excel_call(excel_source(request, source_id).discover())
        return [ExcelLayout.from_layout(layout) for layout in layouts]

    @app.put("/api/excel/{source_id}/layouts/{signature}")
    async def choose_columns(request: Request, source_id: str, signature: str, choice: ColumnChoice) -> ExcelLayout:
        source = excel_source(request, source_id)
        try:
            layout = await source.save_columns(signature, choice.selected, choice.id_column)
        except LookupError as missing:
            raise HTTPException(404, str(missing)) from missing
        except ValueError as invalid:
            raise HTTPException(422, str(invalid)) from invalid
        return ExcelLayout.from_layout(layout)

    @app.get("/api/excel/{source_id}/lookup")
    async def lookup_specs(
        request: Request, source_id: str, ids: Annotated[str, Query(min_length=1)]
    ) -> list[SpecRowOut]:
        """The spec rows for these test ids, read live. Comma-separated, as a failing test run would give them."""
        test_ids = [test_id.strip() for test_id in ids.split(",") if test_id.strip()]
        rows = await _excel_call(excel_source(request, source_id).lookup(test_ids))
        return [SpecRowOut.from_row(row) for row in rows]

    @app.post("/api/failures/evidence")
    async def failure_evidence(request: Request, failure: FailureRequest) -> FailureEvidenceOut:
        """Paste a failing test; get its spec row and the product docs it depends on. No model involved."""
        rt: Runtime = request.app.state.runtime
        return FailureEvidenceOut.from_evidence(await gather(rt, failure.text, limit=failure.limit))

    # Mounted last, so /api routes win over the app's files.
    if (static_dir / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="dashboard")
    else:

        @app.get("/", response_class=PlainTextResponse)
        async def not_built() -> str:
            return NOT_BUILT

    return app
