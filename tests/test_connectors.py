"""make_connector: the one place a connector gets its retry policy."""

from __future__ import annotations

from rca.config import ConfluenceSourceConfig
from rca.connectors import make_connector
from rca.connectors.confluence import ConfluenceConnector
from rca.http import RetryTransport


async def test_make_connector_gives_confluence_a_retry_transport(source_config: ConfluenceSourceConfig) -> None:
    connector = make_connector(source_config)
    assert isinstance(connector, ConfluenceConnector)
    assert isinstance(connector._http._transport, RetryTransport)  # type: ignore[attr-defined]
    await connector.aclose()
