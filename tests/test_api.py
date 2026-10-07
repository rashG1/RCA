"""The dashboard's backend: the JSON API (source status, starting a sync, search) and serving the React app."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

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


async def specs(client: httpx.AsyncClient) -> dict:
    response = await client.get("/api/sources/specs")
    assert response.status_code == 200
    return response.json()


async def test_lists_sources_before_the_first_sync(client: httpx.AsyncClient) -> None:
    sources = (await client.get("/api/sources")).json()
    assert [(s["id"], s["name"], s["state"]) for s in sources] == [("specs", "Confluence · FBZ", "never")]
    assert sources[0]["last_run"] is None and sources[0]["recent_runs"] == []


async def test_reports_a_successful_sync_with_counts_and_changes(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    source = await specs(client)
    assert (source["state"], source["pages"]) == ("succeeded", 5)
    assert source["chunks"] > 0 and source["last_success_at"] is not None
    assert {change["action"] for change in source["last_run"]["changes"]} == {"created"}


async def test_reports_modified_pages_with_versions(
    client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence
) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    await runtime.sync("specs", trigger="test")
    changes = (await specs(client))["last_run"]["changes"]
    assert changes == [
        {"action": "updated", "external_id": "5", "title": "Runbook", "from_version": 1, "to_version": 2}
    ]


async def test_reports_a_failed_sync(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.offline = True
    await runtime.sync("specs", trigger="test")
    source = await specs(client)
    assert source["state"] == "failed" and "unreachable" in source["last_run"]["message"]
    assert source["pages"] == 5  # the last good index is still there


async def test_reports_a_blocked_sync(client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    for page_id in ("2", "3", "4", "5"):
        fake.restrict(page_id)
    await runtime.sync("specs", trigger="test")
    source = await specs(client)
    assert source["state"] == "blocked" and "--allow-mass-removal" in source["last_run"]["message"]


async def test_starting_a_sync_runs_it_in_the_background(client: httpx.AsyncClient, app: FastAPI) -> None:
    response = await client.post("/api/sources/specs/sync")
    assert response.status_code == 202 and response.json()["state"] == "running"
    await asyncio.gather(*app.state.sync_tasks.values())
    assert (await specs(client))["state"] == "succeeded"


async def test_search_returns_hits_with_where_they_come_from(client: httpx.AsyncClient, runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    results = (await client.get("/api/search", params={"q": "database port"})).json()
    hit = results["hits"][0]
    assert (results["query"], results["fresh"]) == ("database port", False)
    assert (hit["title"], hit["heading"], hit["version"], hit["freshness"]) == ("Runbook", "Database", 1, "not checked")
    assert hit["body"] == "The database port is 5432." and hit["url"].endswith("/pages/5")


async def test_fresh_search_refreshes_a_changed_page(
    client: httpx.AsyncClient, runtime: Runtime, fake: FakeConfluence
) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    hit = (await client.get("/api/search", params={"q": "database port", "fresh": "true"})).json()["hits"][0]
    assert (hit["freshness"], hit["version"]) == ("refreshed", 2) and "5433" in hit["body"]


async def test_search_reports_embedding_errors(
    client: httpx.AsyncClient, runtime: Runtime, embedder: FakeEmbedder
) -> None:
    await runtime.sync("specs", trigger="test")
    embedder.down = True
    response = await client.get("/api/search", params={"q": "database port"})
    assert response.status_code == 503 and response.json()["detail"] == "The fake embedder is down"


async def test_search_needs_a_question(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/search", params={"q": ""})).status_code == 422


async def test_unknown_source_is_not_found(client: httpx.AsyncClient) -> None:
    assert (await client.get("/api/sources/nope")).status_code == 404
    assert (await client.post("/api/sources/nope/sync")).status_code == 404


async def test_serves_the_built_dashboard_next_to_the_api(runtime: Runtime, tmp_path: Path) -> None:
    (tmp_path / "index.html").write_text('<div id="root"></div>')
    app = create_app(runtime, static_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        page = await client.get("/")
        assert page.status_code == 200 and '<div id="root">' in page.text
        assert (await client.get("/api/sources")).status_code == 200


async def test_explains_how_to_build_a_missing_dashboard(runtime: Runtime, tmp_path: Path) -> None:
    app = create_app(runtime, static_dir=tmp_path)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert "npm run build" in (await client.get("/")).text
