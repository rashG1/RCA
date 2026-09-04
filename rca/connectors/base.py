"""Connector contract and shared collection state.

Connectors are ordered, and the order carries meaning: the API catalog runs
before CloudWatch because it is what tells CloudWatch *which log groups exist*
for the route that failed. That handoff happens through
:class:`CollectionContext.shared`, which is the only coupling between
connectors — everything else about them is independent.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..core.config import Config
from ..core.events import EventBus, Stage
from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from ..core.redaction import NULL_REDACTOR, Redactor


@dataclass
class ResolvedComponent:
    """A backend service identified as the owner of a failing route."""

    name: str
    matched_route: str = ""
    log_groups: list[str] = field(default_factory=list)
    repo_paths: list[str] = field(default_factory=list)
    owner: str = ""
    confidence: float = 0.0
    notes: str = ""


@dataclass
class CollectionContext:
    config: Config
    bus: EventBus
    redactor: Redactor = field(default_factory=lambda: NULL_REDACTOR)
    #: Cross-connector handoff. Chiefly ``components: list[ResolvedComponent]``.
    shared: dict[str, Any] = field(default_factory=dict)

    def components(self) -> list[ResolvedComponent]:
        return list(self.shared.get("components") or [])

    def add_component(self, component: ResolvedComponent) -> None:
        existing = self.shared.setdefault("components", [])
        if not any(c.name == component.name for c in existing):
            existing.append(component)


class Connector(ABC):
    """One data source."""

    source: EvidenceSource
    name: str = "connector"

    #: Lower runs earlier. Sources that produce inputs for other sources go first.
    order: int = 50

    def __init__(self, config: Config) -> None:
        self.config = config

    @abstractmethod
    def available(self) -> tuple[bool, str]:
        """``(usable, status)``. Reported by ``rca doctor`` and recorded as a gap
        when False, so a reader always knows which sources were consulted."""

    @abstractmethod
    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        """Answer one planned query. Return [] rather than raising when a source
        is reachable but has nothing to say."""

    # -- helpers used by subclasses ------------------------------------- #

    def _evidence(
        self,
        context: CollectionContext,
        *,
        title: str,
        content: str,
        uri: str = "",
        score: float = 0.0,
        timestamp=None,
        **metadata: Any,
    ) -> Evidence:
        return Evidence(
            source=self.source,
            title=title,
            content=context.redactor.scrub(content),
            uri=uri,
            score=score,
            timestamp=timestamp,
            metadata=metadata,
        )

    def _log(self, context: CollectionContext, message: str) -> None:
        context.bus.info(Stage.GATHER, f"{self.name}: {message}")

    def _warn(self, context: CollectionContext, message: str) -> None:
        context.bus.warn(Stage.GATHER, f"{self.name}: {message}")
