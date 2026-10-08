"""Source connectors. make_connector builds the right one for a source in rca.yaml."""

from __future__ import annotations

from rca.config import ConfluenceSourceConfig
from rca.connectors.base import Connector
from rca.http import RetryTransport


def make_connector(config: ConfluenceSourceConfig) -> Connector:
    match config.type:
        case "confluence":
            from rca.connectors.confluence import ConfluenceConnector

            return ConfluenceConnector(config, transport=RetryTransport())
