"""The dashboard: source status ("Loaded successfully", what changed), the sync button, and search."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import FastAPI

from rca.runtime import Runtime
from rca.web.app import create_app
from tests.fakes import FakeConfluence, FakeEmbedder


@pytest.fixture
def app(runtime: Runtime) -> FastAPI:
    return create_app(runtime)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_before_the_first_sync(client: httpx.AsyncClient) -> None:
    page = (await client.get("/")).text
    assert "Confluence · FBZ" in page and "Not synced yet" in page


async def test_shows_loaded_successfully_with_counts(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    page = (await client.get("/")).text
    assert "Loaded successfully" in page
    assert "5 pages" in page and "last successful sync just now" in page
    assert "Added" in page and "Runbook" in page


async def test_lists_modified_pages(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    await runtime.sync("specs", trigger="test")
    card = (await client.get("/sources/specs")).text
    assert "Loaded successfully" in card
    assert "Modified" in card and "Runbook" in card and "v1 → v2" in card


async def test_says_when_nothing_changed(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    await runtime.sync("specs", trigger="test")
    card = (await client.get("/sources/specs")).text
    assert "No changes in the last sync" in card and "5 pages unchanged" in card


async def test_shows_a_failed_sync(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.offline = True
    await runtime.sync("specs", trigger="test")
    card = (await client.get("/sources/specs")).text
    assert "Sync failed" in card and "unreachable" in card
    assert "Search still uses the last good index" in card


async def test_shows_a_blocked_sync(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    for page_id in ("2", "3", "4", "5"):
        fake.restrict(page_id)
    await runtime.sync("specs", trigger="test")
    card = (await client.get("/sources/specs")).text
    assert "Needs attention" in card and "--allow-mass-removal" in card


async def test_sync_now_button_runs_a_sync(client: httpx.AsyncClient, app: FastAPI) -> None:
    started = (await client.post("/sources/specs/sync")).text
    assert "Syncing" in started
    await asyncio.gather(*app.state.sync_tasks.values())
    assert "Loaded successfully" in (await client.get("/sources/specs")).text


async def test_search_shows_where_each_hit_comes_from(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    results = (await client.get("/search", params={"q": "database port"})).text
    assert "Runbook" in results and "v1" in results and "5432" in results


async def test_search_with_freshness_check(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    results = (await client.get("/search", params={"q": "database port", "fresh": "true"})).text
    assert "refreshed" in results and "5433" in results


async def test_search_explains_embedding_errors(
    client: httpx.AsyncClient, runtime: Runtime, embedder: FakeEmbedder
) -> None:
    await runtime.sync("specs", trigger="test")
    embedder.down = True
    results = (await client.get("/search", params={"q": "database port"})).text
    assert "The fake embedder is down" in results


async def test_unknown_source_is_not_found(client: httpx.AsyncClient) -> None:
    assert (await client.get("/sources/nope")).status_code == 404
