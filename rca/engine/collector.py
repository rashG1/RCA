"""Executes an investigation plan against the configured sources.

Two properties matter here and both are load-bearing.

**Ordering with parallelism.** Connectors declare an ``order``; the collector
runs them in ascending order, and everything sharing an order runs concurrently.
That is what lets the API catalog resolve a component *before* CloudWatch needs
its log groups, while still fetching specs, scenarios and Confluence at the same
time as each other. A serial implementation would be three times slower for no
benefit; a fully parallel one would break the handoff.

**Failure is data.** A source that is unconfigured, unreachable, or simply has
nothing to say produces a recorded gap rather than an exception. The gaps end up
in the report, so a reader can see that a conclusion was reached without server
logs and weigh it accordingly. Silently omitting that is how automated analysis
loses people's trust.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from ..core.config import Config
from ..core.events import EventBus, Stage
from ..core.models import (
    EvidenceBundle,
    EvidenceSource,
    FailureCluster,
    InvestigationPlan,
    SourceQuery,
)
from ..core.redaction import Redactor
from ..connectors.api_catalog import ApiCatalogConnector
from ..connectors.base import CollectionContext, Connector
from ..connectors.cloudwatch import CloudWatchConnector
from ..connectors.codebase import CodebaseConnector
from ..connectors.confluence import ConfluenceConnector
from ..connectors.e2e_scenarios import E2EScenarioConnector
from ..connectors.history import HistoryConnector
from ..connectors.specs import SpecConnector

CONNECTOR_CLASSES: list[type[Connector]] = [
    HistoryConnector,
    ApiCatalogConnector,
    SpecConnector,
    E2EScenarioConnector,
    ConfluenceConnector,
    CloudWatchConnector,
    CodebaseConnector,
]


class Collector:
    def __init__(
        self,
        config: Config,
        bus: EventBus | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self.config = config
        self.bus = bus or EventBus()
        self.redactor = redactor or Redactor(enabled=False)
        self.connectors: dict[EvidenceSource, Connector] = {
            cls.source: cls(config) for cls in CONNECTOR_CLASSES
        }
        self._availability: dict[EvidenceSource, tuple[bool, str]] = {}

    # ------------------------------------------------------------------ #

    def availability(self, refresh: bool = False) -> dict[EvidenceSource, tuple[bool, str]]:
        """Cached per-source health. Used by ``rca doctor`` and by planning."""
        if refresh or not self._availability:
            self._availability = {}
            for source, connector in self.connectors.items():
                try:
                    self._availability[source] = connector.available()
                except Exception as exc:  # noqa: BLE001
                    self._availability[source] = (False, f"{type(exc).__name__}: {exc}")
        return self._availability

    def get(self, source: EvidenceSource) -> Connector | None:
        return self.connectors.get(source)

    # ------------------------------------------------------------------ #

    def collect(self, plan: InvestigationPlan, cluster: FailureCluster) -> EvidenceBundle:
        bundle = EvidenceBundle()
        context = CollectionContext(config=self.config, bus=self.bus, redactor=self.redactor)
        availability = self.availability()

        runnable: list[SourceQuery] = []
        for query in plan.queries:
            connector = self.connectors.get(query.source)
            if connector is None:
                bundle.gaps[query.source.value] = "no connector implements this source"
                continue
            ok, status = availability.get(query.source, (False, "not checked"))
            if not ok:
                bundle.gaps[query.source.value] = status
                self.bus.warn(
                    Stage.GATHER, f"{query.source.value} unavailable — {status}", source=query.source.value
                )
                continue
            runnable.append(query)

        for note in plan.notes:
            self.bus.info(Stage.PLAN, note)

        # Group by connector order; run each group concurrently.
        groups: dict[int, list[SourceQuery]] = {}
        for query in runnable:
            order = self.connectors[query.source].order
            groups.setdefault(order, []).append(query)

        for order in sorted(groups):
            self._run_group(groups[order], cluster, context, bundle)

        self.bus.success(
            Stage.GATHER,
            f"Collected {len(bundle.items)} evidence item(s) from "
            f"{len({e.source for e in bundle.items})} source(s)"
            + (f"; {len(bundle.gaps)} gap(s)" if bundle.gaps else ""),
            evidence=len(bundle.items),
            gaps=len(bundle.gaps),
        )
        return bundle

    def _run_group(
        self,
        queries: list[SourceQuery],
        cluster: FailureCluster,
        context: CollectionContext,
        bundle: EvidenceBundle,
    ) -> None:
        if len(queries) == 1:
            self._run_one(queries[0], cluster, context, bundle)
            return

        with ThreadPoolExecutor(max_workers=min(len(queries), 6)) as pool:
            futures = {
                pool.submit(self._safe_collect, query, cluster, context): query
                for query in queries
            }
            for future in as_completed(futures):
                query = futures[future]
                evidence, error = future.result()
                self._apply(query, evidence, error, bundle)

    def _run_one(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
        bundle: EvidenceBundle,
    ) -> None:
        evidence, error = self._safe_collect(query, cluster, context)
        self._apply(query, evidence, error, bundle)

    def _safe_collect(self, query: SourceQuery, cluster: FailureCluster, context: CollectionContext):
        connector = self.connectors[query.source]
        try:
            return connector.collect(query, cluster, context), ""
        except Exception as exc:  # noqa: BLE001 — a source failing is never fatal
            return [], f"{type(exc).__name__}: {exc}"

    def _apply(self, query: SourceQuery, evidence, error: str, bundle: EvidenceBundle) -> None:
        if error:
            bundle.gaps[query.source.value] = error
            self.bus.warn(Stage.GATHER, f"{query.source.value} failed — {error}")
            return
        if not evidence:
            bundle.gaps.setdefault(query.source.value, "queried, but nothing matched")
            return
        bundle.add(*evidence)
