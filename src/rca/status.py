"""A source's state for the dashboard and `rca status`: counts, last successful sync, recent runs."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import asyncpg


@dataclass
class SourceStatus:
    source_id: str
    name: str
    pages: int = 0
    chunks: int = 0
    last_success_at: datetime | None = None
    recent_runs: list[dict[str, Any]] = field(default_factory=list)
    syncing: bool = False  # a sync started from this web process is still running

    @property
    def last_run(self) -> dict[str, Any] | None:
        """The latest full sync. Freshness checks during search only show in the history."""
        return next((run for run in self.recent_runs if run["trigger"] != "search"), None)

    @property
    def state(self) -> str:
        """never, running, succeeded, failed or blocked."""
        if self.syncing:
            return "running"
        return self.last_run["status"] if self.last_run else "never"


async def source_status(pool: asyncpg.Pool, source_id: str, name: str) -> SourceStatus:
    counts = await pool.fetchrow(
        """
        SELECT (SELECT last_success_at FROM sources WHERE id = $1) AS last_success_at,
               (SELECT count(*) FROM documents WHERE source_id = $1 AND active) AS pages,
               (SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.source_id = $1) AS chunks
        """,
        source_id,
    )
    runs = await pool.fetch("SELECT * FROM sync_runs WHERE source_id = $1 ORDER BY id DESC LIMIT 10", source_id)
    return SourceStatus(
        source_id=source_id,
        name=name,
        pages=counts["pages"],
        chunks=counts["chunks"],
        last_success_at=counts["last_success_at"],
        recent_runs=[{**dict(run), "changes": json.loads(run["changes"])} for run in runs],
    )
