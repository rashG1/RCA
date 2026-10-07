"""One test per change a Confluence editor can make, plus the failure cases the sync must survive."""

from __future__ import annotations

import asyncio

import asyncpg
import httpx

from rca.config import ConfluenceApi, ConfluenceSourceConfig
from rca.connectors.confluence import ConfluenceConnector
from rca.index.search import search
from rca.sync import sync_source
from tests.fakes import CLAIMING_SECTION, FakeConfluence, FakeEmbedder


async def titles(pool: asyncpg.Pool) -> set[str]:
    return {row["title"] for row in await pool.fetch("SELECT title FROM documents WHERE active")}


async def indexed_text(pool: asyncpg.Pool) -> str:
    return "\n".join(row["text"] for row in await pool.fetch("SELECT text FROM chunks"))


async def test_first_sync_loads_every_page(pool, connector, embedder) -> None:
    result = await sync_source(pool, connector, embedder)
    assert result.status == "succeeded"
    assert (result.pages_seen, result.created, result.updated, result.removed) == (5, 5, 0, 0)
    assert await titles(pool) == {"FreebyZone", "Business rules", "Freebies", "Deals", "Runbook"}
    hits = await search(pool, embedder, "database port")
    assert hits[0].title == "Runbook" and "5432" in hits[0].text


async def test_unchanged_pages_are_not_fetched_or_embedded_again(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.body_fetches.clear()
    embedder.embedded.clear()
    result = await sync_source(pool, connector, embedder)
    assert (result.unchanged, result.created, result.updated) == (5, 0, 0)
    assert fake.body_fetches == [] and embedder.embedded == []


async def test_created_page_is_loaded(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.add("6", "Events", "<h2>RSVP</h2><p>Members can RSVP to an event.</p>")
    result = await sync_source(pool, connector, embedder)
    assert result.changes == [
        {"action": "created", "external_id": "6", "title": "Events", "from_version": None, "to_version": 1}
    ]
    assert (await search(pool, embedder, "RSVP to an event"))[0].title == "Events"


async def test_added_section_embeds_only_the_new_section(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    embedder.embedded.clear()
    fake.edit("3", body=fake.pages["3"].body + "<h2>Cancelling</h2><p>A member can cancel a claim before pickup.</p>")
    result = await sync_source(pool, connector, embedder)
    assert result.updated == 1
    assert len(embedder.embedded) == 1 and "cancel a claim" in embedder.embedded[0]
    assert result.reused == 2  # Claiming and Pickup kept their embeddings


async def test_edited_text_replaces_only_the_changed_chunk(pool, connector, embedder, fake) -> None:
    # Port 5432 -> 5433, Troubleshooting removed, Timeouts added. Login API is untouched.
    await sync_source(pool, connector, embedder)
    fake.edit(
        "5",
        body="<h2>Login API</h2><p>Sign in with POST /api/v1/auth/login.</p>"
        "<h2>Database</h2><p>The database port is 5433.</p>"
        "<h2>Timeouts</h2><p>Requests time out after 30 seconds.</p>",
    )
    result = await sync_source(pool, connector, embedder)
    assert result.changes == [
        {"action": "updated", "external_id": "5", "title": "Runbook", "from_version": 1, "to_version": 2}
    ]
    assert (result.embedded, result.reused) == (2, 1)  # Database and Timeouts are new; Login API is reused
    text = await indexed_text(pool)
    assert "5433" in text and "time out after 30 seconds" in text
    assert "5432" not in text and "Restart the worker" not in text


async def test_removed_section_is_no_longer_searchable(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.edit("3", body=CLAIMING_SECTION)  # the Pickup section is gone
    result = await sync_source(pool, connector, embedder)
    assert (result.updated, result.embedded) == (1, 0)
    assert "48 hours" not in await indexed_text(pool)


async def test_deleted_page_leaves_search_but_keeps_its_history(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.delete("4")
    result = await sync_source(pool, connector, embedder)
    assert result.changes == [
        {"action": "removed", "external_id": "4", "title": "Deals", "from_version": 1, "to_version": None}
    ]
    assert all(hit.title != "Deals" for hit in await search(pool, embedder, "discount rounded down"))
    document = await pool.fetchrow("SELECT id, active, inactive_reason FROM documents WHERE external_id = '4'")
    assert document["active"] is False and "no longer visible" in document["inactive_reason"]
    assert await pool.fetchval("SELECT count(*) FROM document_versions WHERE document_id = $1", document["id"]) == 1


async def test_restricted_page_is_excluded(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.restrict("2")
    result = await sync_source(pool, connector, embedder)
    assert result.removed == 1
    assert all(hit.title != "Business rules" for hit in await search(pool, embedder, "BR-01 claims per day"))


async def test_page_visible_again_is_restored(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.restrict("2")
    await sync_source(pool, connector, embedder)
    fake.pages["2"].visible = True
    result = await sync_source(pool, connector, embedder)
    assert [change["action"] for change in result.changes] == ["restored"]
    assert "Business rules" in await titles(pool)


async def test_moved_page_gets_a_new_breadcrumb(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.move("4", parent_id="3")
    result = await sync_source(pool, connector, embedder)
    assert result.updated == 1
    hits = await search(pool, embedder, "discount rounded down")
    assert hits[0].text.startswith("FreebyZone › Freebies › Deals › Discount")


async def test_every_version_is_kept_for_later_diffs(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.edit("4", body="<h2>Discount</h2><p>The discount is rounded to the nearest percent.</p>")
    await sync_source(pool, connector, embedder)
    versions = await pool.fetch(
        "SELECT v.version, v.markdown FROM document_versions v JOIN documents d ON d.id = v.document_id "
        "WHERE d.external_id = '4' ORDER BY v.version"
    )
    assert [v["version"] for v in versions] == [1, 2]
    assert "rounded down" in versions[0]["markdown"] and "nearest percent" in versions[1]["markdown"]


async def test_failed_listing_removes_nothing(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.delete("5")
    fake.fail_listing_after_first_page = True
    result = await sync_source(pool, connector, embedder)
    assert result.status == "failed" and "HTTP 500" in (result.message or "")
    assert "Runbook" in await titles(pool)  # the listing was incomplete, so nothing may be removed


async def test_unreachable_source_fails_and_keeps_the_index(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    last_success_query = "SELECT last_success_at FROM sources WHERE id = 'specs'"
    last_success = await pool.fetchval(last_success_query)
    fake.offline = True
    result = await sync_source(pool, connector, embedder)
    assert result.status == "failed" and "unreachable" in (result.message or "")
    assert len(await titles(pool)) == 5
    assert await pool.fetchval(last_success_query) == last_success  # a failed run doesn't count as a success
    assert await pool.fetchval("SELECT status FROM sync_runs ORDER BY id DESC LIMIT 1") == "failed"


async def test_embedding_failure_keeps_the_previous_version(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.edit("5", body="<h2>Database</h2><p>The database port is 6543.</p>")
    embedder.down = True
    result = await sync_source(pool, connector, embedder)
    assert result.status == "failed"
    text = await indexed_text(pool)
    assert "5432" in text and "6543" not in text
    assert await pool.fetchval("SELECT version FROM documents WHERE external_id = '5'") == 1
    embedder.down = False
    assert (await sync_source(pool, connector, embedder)).updated == 1  # the next sync catches up


async def test_mass_removal_is_blocked_until_allowed(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    for page_id in ("2", "3", "4", "5"):
        fake.restrict(page_id)
    blocked = await sync_source(pool, connector, embedder)
    assert blocked.status == "blocked" and blocked.removed == 0
    assert "--allow-mass-removal" in (blocked.message or "")
    assert len(await titles(pool)) == 5
    allowed = await sync_source(pool, connector, embedder, allow_mass_removal=True)
    assert (allowed.status, allowed.removed) == ("succeeded", 4)


async def test_only_one_sync_of_a_source_runs_at_a_time(
    pool: asyncpg.Pool, connector: ConfluenceConnector, embedder: FakeEmbedder, fake: FakeConfluence
) -> None:
    fake.delay = 0.05
    first, second = await asyncio.gather(sync_source(pool, connector, embedder), sync_source(pool, connector, embedder))
    assert sorted([first.status, second.status]) == ["skipped", "succeeded"]


async def test_api_endpoints_come_from_the_config(
    pool: asyncpg.Pool, embedder: FakeEmbedder, fake: FakeConfluence, source_config: ConfluenceSourceConfig
) -> None:
    fake.api_prefix = "/api/v3"  # Atlassian moved the API
    moved = {name: path.replace("/api/v2", "/api/v3") for name, path in ConfluenceApi().model_dump().items()}
    config = source_config.model_copy(update={"api": ConfluenceApi(**moved)})
    connector = ConfluenceConnector(config, transport=httpx.MockTransport(fake.handle))
    try:
        result = await sync_source(pool, connector, embedder)
    finally:
        await connector.aclose()
    assert (result.status, result.created) == ("succeeded", 5)


async def test_a_moved_api_fails_with_a_hint_to_update_rca_yaml(pool, connector, embedder, fake) -> None:
    await sync_source(pool, connector, embedder)
    fake.api_prefix = "/api/v3"  # the config still points at v2
    result = await sync_source(pool, connector, embedder)
    assert result.status == "failed" and "update `api:`" in (result.message or "")
    assert len(await titles(pool)) == 5  # nothing removed
