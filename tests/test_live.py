"""Against the real FreebyZone Confluence space and the local Ollama. Run with: uv run pytest -m live

Uses rca.yaml and .env for the Confluence login, and the rca_test database.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from rca.config import load_settings
from rca.runtime import Runtime, open_runtime

pytestmark = pytest.mark.live

FREEBYZONE_PAGES = 25


@pytest.fixture
async def live(database_url: str) -> AsyncIterator[Runtime]:
    settings = load_settings()
    settings.database_url = database_url
    async with open_runtime(settings) as runtime:
        await runtime.pool.execute(
            "TRUNCATE sources, sync_runs, documents, document_versions, chunks RESTART IDENTITY CASCADE"
        )
        yield runtime


async def test_loads_the_space_and_answers_questions_from_it(live: Runtime) -> None:
    result = await live.sync("specs", trigger="test")
    assert result.status == "succeeded", result.message
    assert result.pages_seen == result.created == FREEBYZONE_PAGES

    claim_limit = await live.search("How many freebies can a member claim in one day?")
    assert any("BR-01" in hit.text for hit in claim_limit[:3])

    queue = await live.search("Which message broker does the worker read alert events from?")
    assert any("RabbitMQ" in hit.text for hit in queue[:3])

    again = await live.sync("specs", trigger="test")
    assert (again.unchanged, again.embedded) == (FREEBYZONE_PAGES, 0)


async def test_fresh_search_confirms_pages_are_current(live: Runtime) -> None:
    await live.sync("specs", trigger="test")
    hits = await live.search("minimum discount for the Huge offer badge", fresh=True)
    assert hits and all(hit.freshness == "current" for hit in hits)
