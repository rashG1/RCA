"""Fixtures. Tests use a real PostgreSQL with pgvector (docker compose up -d postgres), in a fresh rca_test database."""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator

import asyncpg
import httpx
import pytest

from rca.config import ConfluenceSourceConfig, ExcelSourceConfig, Settings
from rca.connectors.confluence import ConfluenceConnector
from rca.db import migrate
from rca.runtime import Runtime
from rca.sources.excel import ExcelSource
from tests.excel_fakes import FakeGraph
from tests.fakes import FakeConfluence, FakeEmbedder

ADMIN_URL = os.environ.get("RCA_TEST_ADMIN_URL", "postgresql://rca:rca@127.0.0.1:15432/rca")
TEST_DATABASE = "rca_test"


@pytest.fixture(scope="session")
def database_url() -> str:
    async def prepare() -> str:
        try:
            admin = await asyncpg.connect(ADMIN_URL)
        except (OSError, asyncpg.PostgresError) as error:
            pytest.exit(f"PostgreSQL isn't reachable at {ADMIN_URL} ({error}). Run: docker compose up -d postgres", 1)
        try:
            await admin.execute(f"DROP DATABASE IF EXISTS {TEST_DATABASE} WITH (FORCE)")
            await admin.execute(f"CREATE DATABASE {TEST_DATABASE}")
        finally:
            await admin.close()
        url = ADMIN_URL.rsplit("/", 1)[0] + f"/{TEST_DATABASE}"
        await migrate(url)
        return url

    return asyncio.run(prepare())


@pytest.fixture
async def pool(database_url: str) -> AsyncIterator[asyncpg.Pool]:
    pool = await asyncpg.create_pool(database_url, min_size=1, max_size=5)
    await pool.execute(
        "TRUNCATE sources, sync_runs, documents, document_versions, chunks, "
        "ms_credentials, excel_workbooks, excel_layouts RESTART IDENTITY CASCADE"
    )
    yield pool
    await pool.close()


@pytest.fixture
def fake() -> FakeConfluence:
    return FakeConfluence.freebyzone()


@pytest.fixture
def source_config(fake: FakeConfluence) -> ConfluenceSourceConfig:
    return ConfluenceSourceConfig.model_validate(
        {
            "id": "specs",
            "type": "confluence",
            "url": fake.base_url,
            "user": "bot@example.com",
            "token": "t",
            "spaces": ["FBZ"],
        }
    )


@pytest.fixture
async def connector(source_config: ConfluenceSourceConfig, fake: FakeConfluence) -> AsyncIterator[ConfluenceConnector]:
    # No RetryTransport here: tests want an immediate, deterministic result. RetryTransport itself is tested in
    # test_http.py, and test_connectors.py checks that production wiring (make_connector) applies it.
    connector = ConfluenceConnector(source_config, transport=httpx.MockTransport(fake.handle))
    yield connector
    await connector.aclose()


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def runtime(
    pool: asyncpg.Pool,
    connector: ConfluenceConnector,
    embedder: FakeEmbedder,
    source_config: ConfluenceSourceConfig,
    database_url: str,
) -> Runtime:
    settings = Settings(project="test", database_url=database_url, sources=[source_config])
    return Runtime(settings, pool, embedder, {"specs": connector})


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph.with_two_layouts()


@pytest.fixture
def excel_config() -> ExcelSourceConfig:
    return ExcelSourceConfig.model_validate(
        # No client_secret: a public client proving itself with PKCE, as Azure's loopback-http platform requires.
        {"id": "excel_specs", "type": "excel", "client_id": "app-id", "max_rows": 50}
    )


@pytest.fixture
async def excel(excel_config: ExcelSourceConfig, graph: FakeGraph, pool: asyncpg.Pool) -> AsyncIterator[ExcelSource]:
    source = ExcelSource(excel_config, pool, transport=httpx.MockTransport(graph.handle))
    yield source
    await source.aclose()
