"""make_connector and open_runtime: the one place each connector and the embedder get their retry policy."""

from __future__ import annotations

from rca.config import ConfluenceSourceConfig, Settings
from rca.connectors import make_connector
from rca.connectors.confluence import ConfluenceConnector
from rca.http import RetryTransport
from rca.runtime import open_runtime


async def test_make_connector_gives_confluence_a_retry_transport(source_config: ConfluenceSourceConfig) -> None:
    connector = make_connector(source_config)
    assert isinstance(connector, ConfluenceConnector)
    assert isinstance(connector._http._transport, RetryTransport)  # type: ignore[attr-defined]
    await connector.aclose()


async def test_open_runtime_gives_the_embedder_a_retry_transport(
    database_url: str, source_config: ConfluenceSourceConfig
) -> None:
    settings = Settings(project="test", database_url=database_url, sources=[source_config])
    async with open_runtime(settings) as runtime:
        assert isinstance(runtime.embedder._http._transport, RetryTransport)  # type: ignore[attr-defined]
