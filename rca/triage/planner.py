"""Turns a classified cluster into a concrete retrieval plan.

The taxonomy says *which kinds* of source a category needs. The planner fills in
the actual queries from what this specific failure carries — its route, its
correlation id, its spec file — and then adapts: a route is dropped when the
failure has nothing to address it with, and the reason is recorded so the report
can say "CloudWatch was skipped because no correlation id was captured" instead
of silently omitting it.

The plan is printable and editable before anything executes. That is deliberate:
the user sees exactly what the system is about to read, and can veto it.
"""

from __future__ import annotations

import re
from string import Template

from ..core.models import (
    EvidenceSource,
    FailureCluster,
    InvestigationPlan,
    SourceQuery,
)
from .taxonomy import RouteHint, Taxonomy

#: Sources that need something specific from the failure to be worth querying.
_PREREQUISITES: dict[EvidenceSource, str] = {
    EvidenceSource.CLOUDWATCH: "an API call or correlation id to scope the query",
    EvidenceSource.API_CATALOG: "an HTTP route observed during the failure",
    EvidenceSource.E2E: "a spec file or test title",
}


class Planner:
    def __init__(self, taxonomy: Taxonomy, *, environment: str = "") -> None:
        self.taxonomy = taxonomy
        self.environment = environment

    def plan(self, cluster: FailureCluster) -> InvestigationPlan:
        record = cluster.representative
        rule = self.taxonomy.get(cluster.category)
        routes: list[RouteHint] = list(rule.routes) if rule and rule.routes else list(
            self.taxonomy.default_routes
        )
        if not routes:
            routes = list(self.taxonomy.default_routes)

        variables = self._variables(cluster)
        plan = InvestigationPlan(
            cluster_fingerprint=cluster.fingerprint,
            category=cluster.category,
            focus=(rule.focus if rule else "") or "Identify what changed and which component owns it.",
        )

        for route in routes:
            available, missing = self._prerequisite_met(route.source, cluster)
            if not available:
                plan.notes.append(f"{route.source.value} skipped — no {missing}.")
                continue
            plan.queries.append(
                SourceQuery(
                    source=route.source,
                    query=self._render(route.query, variables) or self._default_query(route.source, variables),
                    reason=route.reason or f"Routed by taxonomy rule '{cluster.category}'.",
                    required=route.required,
                    params=dict(route.params),
                )
            )

        self._add_adaptive_routes(plan, cluster, variables)

        if cluster.category_confidence < 0.5:
            plan.notes.append(
                "Category confidence is low, so the plan is deliberately broad; "
                "expect a wider evidence sweep."
            )
        return plan

    # ------------------------------------------------------------------ #

    def _variables(self, cluster: FailureCluster) -> dict[str, str]:
        record = cluster.representative
        call = next((c for c in record.api_calls if c.status and c.status >= 400), None)
        call = call or (record.api_calls[0] if record.api_calls else None)

        return {
            "test_title": record.test_title,
            "suite": record.suite,
            "spec_file": record.spec_file,
            "error_message": record.error_message[:400],
            "error_type": record.error_type,
            "failing_step": record.failing_step,
            "signature": cluster.signature[:300],
            "environment": record.environment or self.environment,
            "endpoint": (call.path or call.url) if call else "",
            "method": call.method if call else "",
            "status": str(call.status) if call and call.status else "",
            "correlation_id": record.correlation_ids[0] if record.correlation_ids else "",
            "keywords": self._keywords(cluster),
        }

    @staticmethod
    def _keywords(cluster: FailureCluster) -> str:
        """Domain-ish terms lifted from the failure, for prose search.

        Identifiers in a test name (``dealSplitSettlement``) are the best bridge
        into prose documentation, so camelCase is split rather than dropped.
        """
        record = cluster.representative
        text = f"{record.test_title} {record.failing_step} {record.error_message[:300]}"
        words: list[str] = []
        for token in re.findall(r"[A-Za-z][A-Za-z0-9_]{2,}", text):
            parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+", token)
            words.extend(p.lower() for p in parts if len(p) > 2)
        stop = {
            "the", "and", "for", "with", "that", "this", "was", "not", "but", "expected",
            "received", "error", "failed", "test", "should", "when", "then", "given",
        }
        seen: list[str] = []
        for word in words:
            if word not in stop and word not in seen:
                seen.append(word)
        return " ".join(seen[:14])

    def _render(self, template: str, variables: dict[str, str]) -> str:
        if not template:
            return ""
        return Template(template).safe_substitute(variables).strip()

    def _default_query(self, source: EvidenceSource, variables: dict[str, str]) -> str:
        """Sensible query when the taxonomy did not specify one."""
        if source == EvidenceSource.SPEC:
            return f"{variables['test_title']} {variables['keywords']}".strip()
        if source == EvidenceSource.E2E:
            return variables["spec_file"] or variables["test_title"]
        if source == EvidenceSource.API_CATALOG:
            return f"{variables['method']} {variables['endpoint']}".strip()
        if source == EvidenceSource.CONFLUENCE:
            return f"{variables['test_title']} {variables['keywords']}".strip()
        if source == EvidenceSource.CODEBASE:
            return variables["keywords"]
        if source == EvidenceSource.CLOUDWATCH:
            return variables["correlation_id"] or variables["endpoint"]
        return variables["signature"]

    def _prerequisite_met(
        self, source: EvidenceSource, cluster: FailureCluster
    ) -> tuple[bool, str]:
        need = _PREREQUISITES.get(source)
        if need is None:
            return True, ""
        record = cluster.representative
        if source == EvidenceSource.CLOUDWATCH:
            ok = bool(record.api_calls or record.correlation_ids or record.started_at)
        elif source == EvidenceSource.API_CATALOG:
            ok = bool(record.api_calls)
        else:  # E2E
            ok = bool(record.spec_file or record.test_title)
        return (True, "") if ok else (False, need)

    def _add_adaptive_routes(
        self,
        plan: InvestigationPlan,
        cluster: FailureCluster,
        variables: dict[str, str],
    ) -> None:
        """Routes the failure's own content earns, regardless of category.

        A 5xx in the evidence means a backend component is implicated even if
        the category says 'assertion' — so resolve the component and read its
        logs whether or not the taxonomy asked for it.
        """
        planned = {q.source for q in plan.queries}
        record = cluster.representative
        server_error = any(c.status and c.status >= 500 for c in record.api_calls)

        if server_error and EvidenceSource.API_CATALOG not in planned and record.api_calls:
            plan.queries.append(
                SourceQuery(
                    source=EvidenceSource.API_CATALOG,
                    query=f"{variables['method']} {variables['endpoint']}".strip(),
                    reason="A 5xx response was observed, so the owning component must be identified.",
                )
            )
            planned.add(EvidenceSource.API_CATALOG)

        if server_error and EvidenceSource.CLOUDWATCH not in planned:
            plan.queries.append(
                SourceQuery(
                    source=EvidenceSource.CLOUDWATCH,
                    query=variables["correlation_id"] or variables["endpoint"],
                    reason="Server-side failure — the component's own logs hold the real error.",
                )
            )
            planned.add(EvidenceSource.CLOUDWATCH)

        if not record.correlation_ids and EvidenceSource.CLOUDWATCH in planned:
            plan.notes.append(
                "No correlation id was captured, so logs are matched on time window "
                "and route instead. Emitting an x-correlation-id from the test "
                "fixture would sharpen this considerably."
            )

        if EvidenceSource.HISTORY not in planned:
            plan.queries.append(
                SourceQuery(
                    source=EvidenceSource.HISTORY,
                    query=cluster.fingerprint,
                    reason="Check whether this fingerprint is a known flake or a new regression.",
                )
            )
