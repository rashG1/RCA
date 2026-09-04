"""Data source connectors.

Each connector answers one planned query and returns citable
:class:`~rca.core.models.Evidence`. They share three rules:

1. **Never raise into the pipeline.** A source that is down degrades the
   investigation; it does not end it. Failures become recorded gaps.
2. **Never leak.** Everything returned passes through the redactor first.
3. **Always cite.** Every piece of evidence carries a URI or path a human can
   open to check the system's work.
"""

from .api_catalog import ApiCatalogConnector
from .base import CollectionContext, Connector
from .cloudwatch import CloudWatchConnector
from .codebase import CodebaseConnector
from .confluence import ConfluenceConnector
from .e2e_scenarios import E2EScenarioConnector
from .history import HistoryConnector
from .specs import SpecConnector

__all__ = [
    "Connector",
    "CollectionContext",
    "ApiCatalogConnector",
    "CloudWatchConnector",
    "CodebaseConnector",
    "ConfluenceConnector",
    "E2EScenarioConnector",
    "HistoryConnector",
    "SpecConnector",
]
