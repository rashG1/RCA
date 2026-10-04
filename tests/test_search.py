"""Search, and the freshness check that re-reads a hit's page from the source before it is used."""

from __future__ import annotations

from rca.index.search import search
from rca.runtime import Runtime
from tests.fakes import FakeConfluence


async def test_keyword_search_finds_an_exact_rule_id(runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    hits = await search(runtime.pool, runtime.embedder, "BR-03")
    assert hits[0].title == "Business rules" and hits[0].keyword_rank == 1


async def test_a_hit_says_where_it_comes_from(runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    hit = (await runtime.search("giver confirms the claim"))[0]
    assert (hit.title, hit.heading, hit.version) == ("Freebies", "Claiming", 1)
    assert hit.url == f"{fake.base_url}/spaces/FBZ/pages/3"
    assert hit.indexed_at is not None and hit.freshness == "not checked"
    assert hit.body.startswith("A verified member can claim")


async def test_fresh_search_confirms_unchanged_pages(runtime: Runtime) -> None:
    await runtime.sync("specs", trigger="test")
    hits = await runtime.search("database port", fresh=True)
    assert hits and all(hit.freshness == "current" and hit.checked_at for hit in hits)


async def test_fresh_search_refreshes_a_page_changed_since_the_last_sync(
    runtime: Runtime, fake: FakeConfluence
) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    hit = (await runtime.search("database port", fresh=True))[0]
    assert (hit.title, hit.version, hit.freshness) == ("Runbook", 2, "refreshed")
    assert "5433" in hit.text


async def test_fresh_search_drops_a_deleted_page(runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.delete("5")
    hits = await runtime.search("database port", fresh=True)
    assert all(hit.title != "Runbook" for hit in hits)


async def test_fresh_search_marks_hits_unverified_when_the_source_is_down(
    runtime: Runtime, fake: FakeConfluence
) -> None:
    await runtime.sync("specs", trigger="test")
    fake.offline = True
    hits = await runtime.search("database port", fresh=True)
    assert hits and all(hit.freshness == "unverified" for hit in hits)
    assert hits[0].title == "Runbook"  # the indexed copy is still returned, marked as unverified


async def test_a_refresh_shows_in_history_but_not_as_a_full_sync(runtime: Runtime, fake: FakeConfluence) -> None:
    await runtime.sync("specs", trigger="test")
    fake.edit("5", body="<h2>Database</h2><p>The database port is 5433.</p>")
    await runtime.search("database port", fresh=True)
    status = await runtime.status("specs")
    assert status.recent_runs[0]["trigger"] == "search"
    assert status.recent_runs[0]["changes"][0]["title"] == "Runbook"
    assert status.last_run is not None and status.last_run["trigger"] == "test"
