"""End-to-end orchestration.

The whole system in one readable sequence. Every stage is a separate object with
its own tests, and this is the only place that knows the order they go in:

    ingest → cluster → classify → plan → gather → investigate → record

Two things are worth noticing about the shape.

The expensive stages run **per cluster**, not per failure, so a sheet with 240
red tests and six real problems costs six investigations. And the pipeline can
stop cleanly after any stage: ``plan_only`` produces the retrieval plan without
spending a token, which is what lets a user see what the system intends to read
before authorising it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..core.budget import Budget
from ..core.config import Config
from ..core.errors import IngestError
from ..core.events import EventBus, Stage
from ..core.models import (
    EvidenceBundle,
    FailureCluster,
    InvestigationPlan,
    RunResult,
    RunStats,
    Verdict,
)
from ..core.redaction import Redactor
from ..ingest import load_failures
from ..llm.cache import CompletionCache
from ..llm.gateway import LLMGateway
from ..llm.registry import build_provider
from ..store.history import HistoryStore
from ..triage.classifier import Classifier
from ..triage.fingerprint import cluster_failures
from ..triage.planner import Planner
from ..triage.taxonomy import Taxonomy
from .collector import Collector
from .investigator import Investigator


class Pipeline:
    def __init__(self, config: Config, bus: EventBus | None = None) -> None:
        self.config = config
        self.bus = bus or EventBus()

        self.redactor = Redactor(
            enabled=config.redaction.enabled,
            extra_patterns=config.redaction.extra_patterns,
            keep_last=config.redaction.keep_last,
        )
        self.budget = Budget(
            max_usd=config.budget.max_usd,
            max_llm_calls=config.budget.max_llm_calls,
            max_tool_iterations=config.budget.max_tool_iterations,
            max_wall_clock_s=config.budget.max_wall_clock_s,
        )
        self.taxonomy = Taxonomy.load(config.resolve(config.triage.taxonomy_file))
        self.collector = Collector(config, self.bus, self.redactor)
        self.planner = Planner(self.taxonomy, environment=config.project.environment)
        self.history = (
            HistoryStore(config.resolve(config.sources.history.db))
            if config.sources.history.enabled
            else None
        )

        self._gateway: LLMGateway | None = None

    # ------------------------------------------------------------------ #

    @property
    def gateway(self) -> LLMGateway:
        """Built lazily so ``plan_only`` never touches a model backend."""
        if self._gateway is None:
            provider = build_provider(self.config)
            cache = (
                CompletionCache(self.config.resolve(self.config.llm.cache_dir))
                if self.config.llm.cache
                else None
            )
            self._gateway = LLMGateway(
                provider,
                self.budget,
                cache=cache,
                redactor=self.redactor,
                bus=self.bus,
            )
        return self._gateway

    # ------------------------------------------------------------------ #

    def run(
        self,
        source: str | Path,
        *,
        plan_only: bool = False,
        max_clusters: int | None = None,
        only_fingerprints: list[str] | None = None,
    ) -> RunResult:
        run_id = f"run-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        stats = RunStats()
        result = RunResult(run_id=run_id, stats=stats)

        # 1. Ingest ------------------------------------------------------ #
        self.bus.info(Stage.INGEST, f"Reading failures from {source}")
        loaded = load_failures(source, self.config.ingest.extra_aliases)
        stats.records_ingested = len(loaded.records)
        self.bus.success(
            Stage.INGEST,
            f"Loaded {len(loaded.records)} failure(s) via the {loaded.format_name} reader",
        )
        for warning in loaded.warnings[:10]:
            self.bus.warn(Stage.INGEST, warning)
        if loaded.unmapped_columns:
            self.bus.info(
                Stage.INGEST,
                "Columns not mapped to a known field: "
                + ", ".join(loaded.unmapped_columns[:8])
                + " — add aliases under ingest.extra_aliases if any of them matter.",
            )

        # 2. Cluster ----------------------------------------------------- #
        clusters = cluster_failures(loaded.records)
        stats.clusters = len(clusters)
        reduction = (
            f" — {len(loaded.records)} failures collapse to {len(clusters)} distinct problem(s)"
            if len(clusters) < len(loaded.records)
            else ""
        )
        self.bus.success(Stage.CLUSTER, f"{len(clusters)} cluster(s){reduction}")

        if only_fingerprints:
            wanted = set(only_fingerprints)
            clusters = [c for c in clusters if c.fingerprint in wanted]
            if not clusters:
                raise IngestError(
                    f"No cluster matched {', '.join(only_fingerprints)}.",
                    hint="Run without --only to list the fingerprints in this sheet.",
                )

        limit = max_clusters or self.config.triage.max_clusters
        if len(clusters) > limit:
            self.bus.warn(
                Stage.CLUSTER,
                f"Investigating the {limit} largest cluster(s) of {len(clusters)}; "
                f"raise triage.max_clusters or use --max-clusters to widen this.",
            )
            clusters = clusters[:limit]
        result.clusters = clusters

        # 3. Classify ---------------------------------------------------- #
        classifier = Classifier(
            self.taxonomy,
            None if plan_only else self.gateway,
            confidence_floor=self.config.triage.rule_confidence_floor,
            llm_fallback=self.config.triage.llm_fallback and not plan_only,
            bus=self.bus,
        )
        classifier.classify(clusters)

        # 4. Plan -------------------------------------------------------- #
        plans: dict[str, InvestigationPlan] = {}
        for cluster in clusters:
            plan = self.planner.plan(cluster)
            plans[cluster.fingerprint] = plan
            result.plans.append(plan)
            self.bus.info(
                Stage.PLAN,
                f"{cluster.fingerprint} [{cluster.category}] → "
                + ", ".join(s.value for s in plan.sources()),
                fingerprint=cluster.fingerprint,
            )

        if plan_only:
            stats.finished_at = datetime.now(timezone.utc)
            self.bus.success(Stage.PLAN, "Plan complete — no model calls were made.")
            return result

        stats.provider = self.gateway.provider.name
        stats.model = self.gateway.model

        # 5. Gather + investigate, per cluster --------------------------- #
        for index, cluster in enumerate(clusters, start=1):
            self.bus.info(
                Stage.GATHER,
                f"[{index}/{len(clusters)}] {cluster.fingerprint} — "
                f"{cluster.count} failure(s), category '{cluster.category}'",
            )
            bundle = self.collector.collect(plans[cluster.fingerprint], cluster)
            result.bundles[cluster.fingerprint] = bundle

            verdict = self._investigate(cluster, plans[cluster.fingerprint], bundle)
            result.verdicts.append(verdict)

            if self.history is not None:
                self.history.record_cluster(run_id, cluster)
                self.history.record_verdict(run_id, verdict)

            if self.budget.exhausted:
                remaining = len(clusters) - index
                if remaining:
                    self.bus.warn(
                        Stage.INVESTIGATE,
                        f"Budget spent ({self.budget.reason()}). {remaining} cluster(s) "
                        "were not investigated; their evidence plans are still in the report.",
                    )
                break

        # 6. Finalise ---------------------------------------------------- #
        stats.finished_at = datetime.now(timezone.utc)
        stats.evidence_items = sum(len(b.items) for b in result.bundles.values())
        stats.llm_calls = self.budget.calls
        stats.input_tokens = self.budget.input_tokens
        stats.output_tokens = self.budget.output_tokens
        stats.estimated_cost_usd = self.budget.spent_usd

        if self.history is not None:
            self.history.record_run(
                run_id,
                started_at=stats.started_at.isoformat(),
                source=str(source),
                records=stats.records_ingested,
                clusters=stats.clusters,
                provider=stats.provider,
                model=stats.model,
                cost_usd=stats.estimated_cost_usd,
            )

        self.bus.success(
            Stage.REPORT,
            f"Run complete: {len(result.verdicts)} verdict(s) · {self.budget.summary()}",
        )
        return result

    # ------------------------------------------------------------------ #

    def _investigate(
        self,
        cluster: FailureCluster,
        plan: InvestigationPlan,
        bundle: EvidenceBundle,
    ) -> Verdict:
        investigator = Investigator(
            self.config,
            self.gateway,
            self.collector,
            self.budget,
            bus=self.bus,
            redactor=self.redactor,
        )
        return investigator.investigate(cluster, plan, bundle)
