"""Keep the index in step with a source.

A sync run:
1. Lists every visible document with its version. This is metadata only, so it's cheap.
2. Fetches and re-indexes only documents that are new, changed, moved or restored.
3. Removes documents that are no longer listed, but only after the complete listing succeeded, and never more
   than max_removal_ratio of them unless explicitly allowed.
Each document is swapped in its own transaction (rca.index.indexer), so search never sees half a page.
Only one sync per source runs at a time (a Postgres advisory lock).
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from rca.connectors.base import Connector, SourceItem, SourceUnavailable
from rca.index.embed import Embedder, EmbeddingError
from rca.index.indexer import IndexResult, deactivate_document, index_document

log = logging.getLogger(__name__)

REMOVED_REASON = "no longer visible in the source (deleted, archived or restricted)"
_COUNTERS = {"created": "created", "restored": "created", "updated": "updated", "removed": "removed"}


@dataclass
class SyncResult:
    status: str  # succeeded, failed, blocked or skipped
    run_id: int | None = None
    pages_seen: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    embedded: int = 0
    reused: int = 0
    changes: list[dict[str, Any]] = field(default_factory=list)
    message: str | None = None

    def record(
        self,
        action: str,
        external_id: str,
        title: str,
        from_version: int | None,
        to_version: int | None,
        indexed: IndexResult | None = None,
    ) -> None:
        counter = _COUNTERS[action]
        setattr(self, counter, getattr(self, counter) + 1)
        self.changes.append(
            {
                "action": action,
                "external_id": external_id,
                "title": title,
                "from_version": from_version,
                "to_version": to_version,
            }
        )
        if indexed:
            self.embedded += indexed.embedded
            self.reused += indexed.reused


async def sync_source(
    pool: asyncpg.Pool,
    connector: Connector,
    embedder: Embedder,
    *,
    trigger: str = "cli",
    max_removal_ratio: float = 0.5,
    allow_mass_removal: bool = False,
) -> SyncResult:
    lock_key = f"sync:{connector.source_id}"
    async with pool.acquire() as lock:
        if not await lock.fetchval("SELECT pg_try_advisory_lock(hashtext($1))", lock_key):
            return SyncResult("skipped", message="A sync of this source is already running.")
        try:
            return await _sync(pool, connector, embedder, trigger, max_removal_ratio, allow_mass_removal)
        finally:
            await lock.execute("SELECT pg_advisory_unlock(hashtext($1))", lock_key)


async def _sync(
    pool: asyncpg.Pool,
    connector: Connector,
    embedder: Embedder,
    trigger: str,
    max_removal_ratio: float,
    allow_mass_removal: bool,
) -> SyncResult:
    source_id = connector.source_id
    await _ensure_source(pool, connector)
    # We hold the lock, so a run still marked running was interrupted (the process stopped).
    await pool.execute(
        "UPDATE sync_runs SET status = 'failed', finished_at = now(), message = 'Interrupted before it finished.' "
        "WHERE source_id = $1 AND status = 'running'",
        source_id,
    )
    result = SyncResult("running", run_id=await _start_run(pool, source_id, trigger))
    try:
        items = await connector.list_items()
        result.pages_seen = len(items)
        indexed = {
            row["external_id"]: row
            for row in await pool.fetch(
                "SELECT id, external_id, title, version, path, active FROM documents WHERE source_id = $1", source_id
            )
        }
        for item in items:
            row = indexed.get(item.external_id)
            if row is not None and row["active"] and _unchanged(row, item):
                result.unchanged += 1
                continue
            doc = await connector.fetch(item)
            if doc is None:
                continue  # gone since the listing; the next sync's listing settles it
            outcome = await index_document(pool, embedder, source_id, doc)
            action = "created" if row is None else "restored" if not row["active"] else "updated"
            result.record(action, doc.external_id, doc.title, row["version"] if row else None, doc.version, outcome)

        listed = {item.external_id for item in items}
        gone = [row for row in indexed.values() if row["active"] and row["external_id"] not in listed]
        active = sum(1 for row in indexed.values() if row["active"])
        if gone and not allow_mass_removal and active >= 5 and len(gone) / active > max_removal_ratio:
            result.status = "blocked"
            result.message = (
                f"{len(gone)} of {active} pages are no longer visible, so nothing was removed in case this is a "
                f"permissions problem. If they really were deleted, run: rca sync {source_id} --allow-mass-removal"
            )
        else:
            for row in gone:
                await deactivate_document(pool, row["id"], REMOVED_REASON)
                result.record("removed", row["external_id"], row["title"], row["version"], None)
            result.status = "succeeded"
    except (SourceUnavailable, EmbeddingError) as error:
        result.status, result.message = "failed", str(error)
    except Exception as error:
        log.exception("Sync of %s failed", source_id)
        result.status, result.message = "failed", f"{type(error).__name__}: {error}"
    await _finish_run(pool, source_id, result)
    return result


async def refresh_if_changed(
    pool: asyncpg.Pool, connector: Connector, embedder: Embedder, external_ids: list[str]
) -> dict[str, str]:
    """Check documents against the source right now, and re-index any that changed since the last sync.

    Returns each document's freshness: "current", "refreshed", "removed", or "unverified" when it couldn't be
    checked (source unreachable, or re-indexing failed). Changes are recorded as a sync run with trigger "search".
    """
    rows = await pool.fetch(
        "SELECT id, external_id, title, version, path FROM documents "
        "WHERE source_id = $1 AND active AND external_id = ANY($2::text[])",
        connector.source_id,
        external_ids,
    )
    try:
        versions = await connector.current_versions([row["external_id"] for row in rows])
    except SourceUnavailable:
        return {row["external_id"]: "unverified" for row in rows}

    freshness: dict[str, str] = {}
    result = SyncResult("succeeded", pages_seen=len(rows))
    for row in rows:
        external_id = row["external_id"]
        if versions.get(external_id) == row["version"]:
            freshness[external_id] = "current"
            continue
        try:
            item = SourceItem(external_id, row["title"], row["version"], tuple(row["path"]))
            doc = await connector.fetch(item)
            if doc is None:
                await deactivate_document(pool, row["id"], REMOVED_REASON)
                result.record("removed", external_id, row["title"], row["version"], None)
                freshness[external_id] = "removed"
            elif doc.version == row["version"]:
                freshness[external_id] = "current"
            else:
                outcome = await index_document(pool, embedder, connector.source_id, doc)
                result.record("updated", external_id, doc.title, row["version"], doc.version, outcome)
                freshness[external_id] = "refreshed"
        except (SourceUnavailable, EmbeddingError):
            freshness[external_id] = "unverified"
    if result.changes:
        result.run_id = await _start_run(pool, connector.source_id, "search")
        await _finish_run(pool, connector.source_id, result, full_sync=False)
    return freshness


def _unchanged(row: asyncpg.Record, item: SourceItem) -> bool:
    """Same version, title and place in the page tree (a move changes the breadcrumb in every chunk)."""
    return row["version"] == item.version and row["title"] == item.title and tuple(row["path"]) == item.path


async def _ensure_source(pool: asyncpg.Pool, connector: Connector) -> None:
    await pool.execute(
        "INSERT INTO sources (id, type, name) VALUES ($1, $2, $3) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name",
        connector.source_id,
        connector.source_type,
        connector.display_name,
    )


async def _start_run(pool: asyncpg.Pool, source_id: str, trigger: str) -> int:
    return await pool.fetchval(
        "INSERT INTO sync_runs (source_id, trigger, status) VALUES ($1, $2, 'running') RETURNING id", source_id, trigger
    )


async def _finish_run(pool: asyncpg.Pool, source_id: str, result: SyncResult, *, full_sync: bool = True) -> None:
    await pool.execute(
        """
        UPDATE sync_runs SET status = $2, finished_at = now(), pages_seen = $3, created = $4, updated = $5,
            unchanged = $6, removed = $7, chunks_embedded = $8, chunks_reused = $9, changes = $10::jsonb, message = $11
        WHERE id = $1
        """,
        result.run_id,
        result.status,
        result.pages_seen,
        result.created,
        result.updated,
        result.unchanged,
        result.removed,
        result.embedded,
        result.reused,
        json.dumps(result.changes),
        result.message,
    )
    if not full_sync:
        return  # a freshness check saw a few pages, not the whole source
    await pool.execute(
        "UPDATE sources SET last_run_id = $2, "
        "last_success_at = CASE WHEN $3 = 'succeeded' THEN now() ELSE last_success_at END WHERE id = $1",
        source_id,
        result.run_id,
        result.status,
    )
