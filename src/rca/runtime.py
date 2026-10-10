"""What the CLI and the web app share: settings, database pool, embedder and connectors, plus the actions on them."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime

import asyncpg

from rca.config import ConfluenceSourceConfig, ExcelSourceConfig, Settings, load_settings
from rca.connectors import make_connector
from rca.connectors.base import Connector
from rca.db import open_pool
from rca.http import RetryTransport
from rca.index.embed import Embedder, OllamaEmbedder
from rca.index.search import SearchHit, search
from rca.sources.excel import ExcelSource
from rca.status import SourceStatus, source_status
from rca.sync import SyncResult, refresh_if_changed, sync_source


@dataclass
class Runtime:
    settings: Settings
    pool: asyncpg.Pool
    embedder: Embedder
    connectors: dict[str, Connector]  # indexed sources, synced into Postgres
    excel: dict[str, ExcelSource] = field(default_factory=dict)  # live sources, read during an investigation

    async def sync(self, source_id: str, *, trigger: str, allow_mass_removal: bool = False) -> SyncResult:
        return await sync_source(
            self.pool,
            self.connectors[source_id],
            self.embedder,
            trigger=trigger,
            max_removal_ratio=self.settings.source(source_id, ConfluenceSourceConfig).max_removal_ratio,
            allow_mass_removal=allow_mass_removal,
        )

    async def status(self, source_id: str) -> SourceStatus:
        return await source_status(self.pool, source_id, self.connectors[source_id].display_name)

    async def search(self, query: str, *, limit: int = 5, fresh: bool = False) -> list[SearchHit]:
        """Search the index. With fresh=True, first check each hit's page against the source and refresh it."""
        hits = await search(self.pool, self.embedder, query, limit)
        if not fresh or not hits:
            return hits
        checked_at = datetime.now(UTC)
        freshness: dict[tuple[str, str], str] = {}
        for source_id in {hit.source_id for hit in hits}:
            ids = list({hit.external_id for hit in hits if hit.source_id == source_id})
            connector = self.connectors.get(source_id)
            states = (
                await refresh_if_changed(self.pool, connector, self.embedder, ids)
                if connector
                else dict.fromkeys(ids, "unverified")
            )
            freshness.update({(source_id, external_id): state for external_id, state in states.items()})
        if any(state in ("refreshed", "removed") for state in freshness.values()):
            hits = await search(self.pool, self.embedder, query, limit)
        for hit in hits:
            state = freshness.get((hit.source_id, hit.external_id))
            if state:
                hit.freshness, hit.checked_at = state, checked_at
        return hits


@asynccontextmanager
async def open_runtime(settings: Settings | None = None) -> AsyncIterator[Runtime]:
    settings = settings or load_settings()
    pool = await open_pool(settings.database_url)
    embedder = OllamaEmbedder(settings.llm, transport=RetryTransport())
    connectors = {source.id: make_connector(source) for source in settings.sources_of(ConfluenceSourceConfig)}
    excel = {
        source.id: ExcelSource(source, pool, transport=RetryTransport())
        for source in settings.sources_of(ExcelSourceConfig)
    }
    try:
        yield Runtime(settings, pool, embedder, connectors, excel)
    finally:
        for closeable in (*connectors.values(), *excel.values()):
            await closeable.aclose()
        await embedder.aclose()
        await pool.close()
