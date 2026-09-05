"""HTTP API and web console.

A run takes minutes, so the API is asynchronous by design: uploading failures
returns a run id immediately, progress streams over server-sent events, and the
report is fetched when it is ready. That shape is what lets the browser show
live progress instead of a frozen tab, and it is the same shape CI wants —
POST, poll, collect.

Runs execute in a worker thread. The pipeline is synchronous and IO-bound, so
threads are the right primitive; nothing here needs an async rewrite of the
engine.
"""

from __future__ import annotations

import json
import queue
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.config import Config, load_config
from ..core.errors import RCAError
from ..core.events import Event, EventBus, Level
from ..engine.collector import Collector
from ..engine.pipeline import Pipeline
from ..llm.registry import build_all
from ..report.render import ReportRenderer

# FastAPI is an optional extra, but its types must live in *module* globals
# rather than inside the factory: this module uses postponed annotations, so
# FastAPI resolves route signatures against these globals when it builds the
# OpenAPI schema. Importing them locally leaves `BackgroundTasks` an
# unresolvable forward reference and breaks /openapi.json and /docs.
try:
    from fastapi import BackgroundTasks, FastAPI, HTTPException, UploadFile
    from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

    FASTAPI_IMPORT_ERROR: str = ""
except ImportError as exc:  # pragma: no cover - exercised only without the extra
    BackgroundTasks = FastAPI = HTTPException = UploadFile = None  # type: ignore[assignment]
    HTMLResponse = JSONResponse = StreamingResponse = None  # type: ignore[assignment]
    FASTAPI_IMPORT_ERROR = str(exc)

CONSOLE_HTML = Path(__file__).parent / "web" / "console.html"


class RunRecord:
    """One in-flight or finished analysis."""

    def __init__(self, run_id: str, filename: str) -> None:
        self.id = run_id
        self.filename = filename
        self.status = "queued"          # queued | running | complete | failed
        self.created_at = datetime.now(timezone.utc)
        self.events: list[dict[str, Any]] = []
        self.result: Any = None
        self.report_html: str = ""
        self.report_markdown: str = ""
        self.error: str = ""
        self.hint: str = ""
        # Live subscribers for the SSE stream.
        self.listeners: list[queue.Queue] = []
        self._lock = threading.Lock()

    def publish(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.events.append(payload)
            for listener in list(self.listeners):
                listener.put(payload)

    def subscribe(self) -> queue.Queue:
        listener: queue.Queue = queue.Queue()
        with self._lock:
            # Replay history so a late subscriber sees the whole run.
            for event in self.events:
                listener.put(event)
            self.listeners.append(listener)
        return listener

    def unsubscribe(self, listener: queue.Queue) -> None:
        with self._lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def summary(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "filename": self.filename,
            "status": self.status,
            "created_at": self.created_at.isoformat(),
            "event_count": len(self.events),
        }
        if self.error:
            data["error"] = self.error
            data["hint"] = self.hint
        if self.result is not None:
            data["stats"] = self.result.stats.model_dump(mode="json")
            data["findings"] = [
                {
                    "fingerprint": v.cluster_fingerprint,
                    "headline": v.headline,
                    "fault_domain": v.fault_domain.value,
                    "confidence": v.confidence,
                    "confidence_label": v.confidence_label,
                    "tests": next(
                        (c.count for c in self.result.clusters if c.fingerprint == v.cluster_fingerprint),
                        0,
                    ),
                }
                for v in self.result.verdicts
            ]
        return data


def create_app(config: Config | None = None):
    if FastAPI is None:
        raise RCAError(
            f"The server extras are not installed ({FASTAPI_IMPORT_ERROR}).",
            hint="pip install 'rca-copilot[server]'",
        )

    cfg = config or load_config()
    app = FastAPI(
        title="RCA Copilot",
        version="0.1.0",
        description="Evidence-driven root cause analysis for end-to-end test failures.",
    )
    runs: dict[str, RunRecord] = {}
    upload_dir = cfg.resolve(".rca/uploads")
    upload_dir.mkdir(parents=True, exist_ok=True)

    # -- console ---------------------------------------------------------- #

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def console() -> str:
        if CONSOLE_HTML.exists():
            return CONSOLE_HTML.read_text(encoding="utf-8")
        return "<h1>RCA Copilot</h1><p>API is running. See <a href='/docs'>/docs</a>.</p>"

    # -- health ----------------------------------------------------------- #

    @app.get("/api/health", tags=["status"])
    def health() -> dict[str, Any]:
        """Backend and data-source readiness — the API form of ``rca doctor``."""
        providers = {}
        for name, provider in build_all(cfg).items():
            ok, status = provider.health()
            providers[name] = {"ok": ok, "status": status, "active": name == cfg.llm.provider}

        collector = Collector(cfg, EventBus())
        sources = {
            source.value: {"ok": ok, "status": status}
            for source, (ok, status) in collector.availability().items()
        }
        return {
            "project": cfg.project.name,
            "environment": cfg.project.environment,
            "model": {"provider": cfg.llm.provider, "model": cfg.llm.model},
            "providers": providers,
            "sources": sources,
            "redaction": cfg.redaction.enabled,
        }

    # -- runs ------------------------------------------------------------- #

    @app.post("/api/runs", tags=["runs"], status_code=202)
    async def create_run(background: BackgroundTasks, file: UploadFile) -> dict[str, Any]:
        """Upload failures and start an investigation. Returns immediately."""
        run_id = f"web-{uuid.uuid4().hex[:12]}"
        safe_name = Path(file.filename or "failures.csv").name
        stored = upload_dir / f"{run_id}-{safe_name}"
        stored.write_bytes(await file.read())

        record = RunRecord(run_id, safe_name)
        runs[run_id] = record
        background.add_task(_execute, cfg, record, stored)
        return {"id": run_id, "status": record.status}

    @app.get("/api/runs", tags=["runs"])
    def list_runs() -> list[dict[str, Any]]:
        return [r.summary() for r in sorted(runs.values(), key=lambda r: r.created_at, reverse=True)]

    @app.get("/api/runs/{run_id}", tags=["runs"])
    def get_run(run_id: str) -> dict[str, Any]:
        record = runs.get(run_id)
        if record is None:
            raise HTTPException(404, "No such run")
        return record.summary()

    @app.get("/api/runs/{run_id}/events", tags=["runs"])
    def stream_events(run_id: str):
        """Server-sent events: live progress for the console."""
        record = runs.get(run_id)
        if record is None:
            raise HTTPException(404, "No such run")

        def generate():
            listener = record.subscribe()
            try:
                while True:
                    try:
                        payload = listener.get(timeout=20)
                    except queue.Empty:
                        yield ": keep-alive\n\n"  # stop proxies closing the stream
                        if record.status in {"complete", "failed"}:
                            break
                        continue
                    yield f"data: {json.dumps(payload)}\n\n"
                    if payload.get("terminal"):
                        break
            finally:
                record.unsubscribe(listener)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/runs/{run_id}/report", tags=["runs"])
    def get_report(run_id: str, format: str = "html"):
        record = runs.get(run_id)
        if record is None:
            raise HTTPException(404, "No such run")
        if record.result is None:
            raise HTTPException(409, f"Run is {record.status}; no report yet")

        if format == "html":
            return HTMLResponse(record.report_html)
        if format in {"md", "markdown"}:
            return HTMLResponse(f"<pre>{record.report_markdown}</pre>")
        return JSONResponse(record.result.model_dump(mode="json"))

    # -- feedback --------------------------------------------------------- #

    @app.post("/api/feedback/{fingerprint}", tags=["feedback"])
    def submit_feedback(fingerprint: str, payload: dict[str, Any]) -> dict[str, str]:
        """Record a human ruling. Future runs lead with it."""
        from ..store.history import HistoryStore

        store = HistoryStore(cfg.resolve(cfg.sources.history.db))
        store.record_feedback(
            fingerprint,
            str(payload.get("verdict", "")),
            fault_domain=str(payload.get("fault_domain", "")),
            note=str(payload.get("note", "")),
            reviewer=str(payload.get("reviewer", "")),
        )
        return {"status": "recorded", "fingerprint": fingerprint}

    return app


def _execute(config: Config, record: RunRecord, source: Path) -> None:
    """Run one investigation in a worker thread, publishing progress."""
    record.status = "running"
    bus = EventBus()

    def relay(event: Event) -> None:
        record.publish(
            {
                "stage": event.stage.value,
                "level": event.level.value,
                "message": event.message,
                "at": event.at.isoformat(),
            }
        )

    bus.subscribe(relay)

    try:
        pipeline = Pipeline(config, bus)
        result = pipeline.run(source)
        renderer = ReportRenderer(config)
        record.result = result
        record.report_html = renderer.render(result, "html")
        record.report_markdown = renderer.render(result, "markdown")
        renderer.write(result)
        record.status = "complete"
        record.publish(
            {
                "stage": "report",
                "level": Level.SUCCESS.value,
                "message": f"Complete — {len(result.verdicts)} finding(s)",
                "terminal": True,
            }
        )
    except RCAError as exc:
        record.status = "failed"
        record.error = exc.message
        record.hint = exc.hint
        record.publish(
            {"stage": "report", "level": Level.ERROR.value, "message": exc.message, "terminal": True}
        )
    except Exception as exc:  # noqa: BLE001
        record.status = "failed"
        record.error = f"{type(exc).__name__}: {exc}"
        record.publish(
            {"stage": "report", "level": Level.ERROR.value, "message": record.error, "terminal": True}
        )
