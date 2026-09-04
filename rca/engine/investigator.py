"""The bounded investigation loop.

This is where reasoning happens, and the shape of the loop is the design:

    gather planned evidence
      → model reads it
        → model either asks for ONE more thing, or concludes
          → repeat, up to a hard iteration ceiling

One action per turn rather than many is a deliberate constraint. It keeps each
decision traceable ("it asked for the settlement worker's logs *because* the
API contract said 500 was not a documented response"), it keeps the context from
ballooning, and it makes the ceiling meaningful — eight iterations is eight
decisions, not eight fan-outs of unknown width.

The loop always terminates with a verdict. Running out of budget produces a
low-confidence verdict that names what was missing, never an exception and never
silence.
"""

from __future__ import annotations

from typing import Any

from ..core.budget import Budget
from ..core.config import Config
from ..core.errors import BudgetExceeded, ProviderError
from ..core.events import EventBus, Stage
from ..core.models import (
    EvidenceBundle,
    FailureCluster,
    FaultDomain,
    Hypothesis,
    InvestigationPlan,
    RemediationStep,
    Verdict,
)
from ..core.redaction import Redactor
from ..llm.gateway import LLMGateway
from ..connectors.base import CollectionContext
from .collector import Collector
from .prompts import PromptLibrary
from .toolbelt import Toolbelt, render_action_request

_VERDICT_PROPERTIES = {
    "headline": {"type": "string"},
    "summary": {"type": "string"},
    "fault_domain": {
        "type": "string",
        "enum": [d.value for d in FaultDomain],
    },
    "confidence": {"type": "number"},
    "causal_chain": {"type": "array", "items": {"type": "string"}},
    "suspect_locations": {"type": "array", "items": {"type": "string"}},
    "evidence_used": {"type": "array", "items": {"type": "string"}},
    "caveats": {"type": "array", "items": {"type": "string"}},
    "remediation": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "target": {"type": "string"},
                "owner": {"type": "string"},
                "effort": {"type": "string"},
            },
            "required": ["action", "target", "owner", "effort"],
            "additionalProperties": False,
        },
    },
    "alternatives": {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {
                "statement": {"type": "string"},
                "fault_domain": {"type": "string", "enum": [d.value for d in FaultDomain]},
                "confidence": {"type": "number"},
                "reasoning": {"type": "string"},
            },
            "required": ["statement", "fault_domain", "confidence", "reasoning"],
            "additionalProperties": False,
        },
    },
}

TURN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "status": {"type": "string", "enum": ["need_more", "concluded"]},
        "reasoning": {"type": "string"},
        "action": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "arguments": {"type": "object"},
                "why": {"type": "string"},
            },
            "required": ["name", "arguments", "why"],
        },
        "verdict": {
            "type": "object",
            "properties": _VERDICT_PROPERTIES,
            "required": ["headline", "summary", "fault_domain", "confidence", "causal_chain"],
        },
    },
    "required": ["status", "reasoning"],
}

FINAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": _VERDICT_PROPERTIES,
    "required": ["headline", "summary", "fault_domain", "confidence", "causal_chain"],
    "additionalProperties": False,
}


class Investigator:
    def __init__(
        self,
        config: Config,
        gateway: LLMGateway,
        collector: Collector,
        budget: Budget,
        *,
        bus: EventBus | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self.config = config
        self.gateway = gateway
        self.collector = collector
        self.budget = budget
        self.bus = bus or EventBus()
        self.redactor = redactor or Redactor(enabled=False)
        self.prompts = PromptLibrary(config.resolve(config.triage.prompts_dir))
        self.toolbelt = Toolbelt(config, collector, self.bus, self.redactor)

    # ------------------------------------------------------------------ #

    def investigate(
        self,
        cluster: FailureCluster,
        plan: InvestigationPlan,
        bundle: EvidenceBundle,
    ) -> Verdict:
        context = CollectionContext(config=self.config, bus=self.bus, redactor=self.redactor)
        system = self.prompts.render(
            "investigator_system", domain_brief=self.config.project.domain_brief
        )
        max_iterations = self.config.budget.max_tool_iterations
        trail: list[str] = []

        for iteration in range(max_iterations):
            remaining = max_iterations - iteration - 1
            self.bus.info(
                Stage.INVESTIGATE,
                f"Reasoning pass {iteration + 1}/{max_iterations} "
                f"({len(bundle.items)} evidence items)",
                iteration=iteration + 1,
                evidence=len(bundle.items),
            )

            try:
                turn = self._turn(cluster, plan, bundle, system, remaining, trail)
            except BudgetExceeded as exc:
                self.bus.warn(Stage.INVESTIGATE, str(exc))
                return self._forced_verdict(cluster, bundle, str(exc))
            except ProviderError as exc:
                self.bus.error(Stage.INVESTIGATE, f"Model backend failed: {exc.message}")
                return self._forced_verdict(cluster, bundle, f"model backend failed: {exc.message}")

            if turn is None:
                return self._forced_verdict(cluster, bundle, "the model returned no usable response")

            if turn.get("status") == "concluded" and isinstance(turn.get("verdict"), dict):
                return self._build_verdict(cluster, bundle, turn["verdict"], trail)

            action = turn.get("action") if isinstance(turn.get("action"), dict) else None
            if not action or not action.get("name"):
                # Said "need_more" without naming an action — treat as done.
                if isinstance(turn.get("verdict"), dict):
                    return self._build_verdict(cluster, bundle, turn["verdict"], trail)
                self.bus.warn(Stage.INVESTIGATE, "No action requested; concluding")
                break

            name = str(action["name"])
            arguments = action.get("arguments") or {}
            if not isinstance(arguments, dict):
                arguments = {}
            why = str(action.get("why", ""))[:200]

            self.bus.info(
                Stage.INVESTIGATE,
                f"Follow-up: {render_action_request(name, arguments)}"
                + (f" — {why}" if why else ""),
                action=name,
            )
            evidence, error = self.toolbelt.execute(name, arguments, cluster, context)

            if error:
                trail.append(f"Requested {render_action_request(name, arguments)} → {error}")
                self.bus.warn(Stage.INVESTIGATE, error)
            else:
                before = len(bundle.items)
                bundle.add(*evidence)
                added = len(bundle.items) - before
                trail.append(
                    f"Requested {render_action_request(name, arguments)} → "
                    f"{added} new evidence item(s)"
                    + (" (all already collected)" if added == 0 else "")
                )
                self.bus.success(Stage.INVESTIGATE, f"{name} returned {added} new item(s)")

            if self.budget.exhausted:
                break

        return self._conclude(cluster, bundle, system, trail)

    # ------------------------------------------------------------------ #

    def _turn(
        self,
        cluster: FailureCluster,
        plan: InvestigationPlan,
        bundle: EvidenceBundle,
        system: str,
        remaining: int,
        trail: list[str],
    ) -> dict[str, Any] | None:
        prompt = self.prompts.render(
            "investigator_turn",
            fingerprint=cluster.fingerprint,
            category=cluster.category,
            category_confidence=f"{cluster.category_confidence:.0%}",
            occurrences=cluster.count,
            affected_specs=", ".join(cluster.affected_specs[:6]) or "unknown",
            failure=self._render_failure(cluster),
            focus=plan.focus,
            evidence=bundle.render(),
            gaps=self._render_gaps(bundle),
            actions=self.toolbelt.catalogue(),
            remaining=remaining,
            history_note=(
                "Follow-ups so far:\n" + "\n".join(f"- {t}" for t in trail) if trail else ""
            ),
        )
        return self.gateway.complete_json(
            system,
            prompt,
            TURN_SCHEMA,
            label=f"investigate {cluster.fingerprint}",
            stage=Stage.INVESTIGATE,
        )

    def _conclude(
        self,
        cluster: FailureCluster,
        bundle: EvidenceBundle,
        system: str,
        trail: list[str],
    ) -> Verdict:
        if self.budget.exhausted:
            return self._forced_verdict(cluster, bundle, self.budget.reason())

        prompt = (
            self.prompts.render(
                "investigator_turn",
                fingerprint=cluster.fingerprint,
                category=cluster.category,
                category_confidence=f"{cluster.category_confidence:.0%}",
                occurrences=cluster.count,
                affected_specs=", ".join(cluster.affected_specs[:6]) or "unknown",
                failure=self._render_failure(cluster),
                focus="Produce the final verdict.",
                evidence=bundle.render(),
                gaps=self._render_gaps(bundle),
                actions="(none — the follow-up budget is spent)",
                remaining=0,
                history_note=(
                    "Follow-ups performed:\n" + "\n".join(f"- {t}" for t in trail) if trail else ""
                ),
            )
            + "\n\n"
            + self.prompts.raw("final_turn")
        )

        try:
            payload = self.gateway.complete_json(
                system,
                prompt,
                FINAL_SCHEMA,
                label=f"conclude {cluster.fingerprint}",
                stage=Stage.VERDICT,
            )
        except (BudgetExceeded, ProviderError) as exc:
            return self._forced_verdict(cluster, bundle, str(getattr(exc, "message", exc)))

        if not isinstance(payload, dict):
            return self._forced_verdict(cluster, bundle, "the final response was not usable")
        return self._build_verdict(cluster, bundle, payload, trail)

    # -- verdict assembly ------------------------------------------------ #

    def _build_verdict(
        self,
        cluster: FailureCluster,
        bundle: EvidenceBundle,
        payload: dict[str, Any],
        trail: list[str],
    ) -> Verdict:
        known_ids = set(bundle.index())

        # Drop citations that point at evidence which does not exist. A
        # fabricated citation is worse than none, because it looks checkable.
        cited = [str(e) for e in (payload.get("evidence_used") or []) if str(e) in known_ids]
        invented = [
            str(e) for e in (payload.get("evidence_used") or []) if str(e) not in known_ids
        ]

        confidence = self._clamp(payload.get("confidence"))
        caveats = [str(c) for c in (payload.get("caveats") or [])][:6]

        if invented:
            caveats.append(
                f"{len(invented)} citation(s) in the original answer referenced evidence "
                "that was never collected and have been removed."
            )
            confidence = min(confidence, 0.5)
        if bundle.gaps:
            caveats.append(
                "Sources not consulted: "
                + ", ".join(f"{k} ({v})" for k, v in list(bundle.gaps.items())[:4])
            )

        verdict = Verdict(
            cluster_fingerprint=cluster.fingerprint,
            headline=str(payload.get("headline", "")).strip() or "Root cause undetermined",
            summary=str(payload.get("summary", "")).strip(),
            fault_domain=self._fault_domain(payload.get("fault_domain")),
            confidence=confidence,
            confidence_label=Verdict.label_for(confidence),
            causal_chain=[str(s) for s in (payload.get("causal_chain") or [])][:10],
            suspect_locations=[str(s) for s in (payload.get("suspect_locations") or [])][:10],
            evidence_used=cited,
            gaps=dict(bundle.gaps),
            caveats=caveats,
            remediation=[
                RemediationStep(
                    action=str(step.get("action", "")),
                    target=str(step.get("target", "")),
                    owner=str(step.get("owner", "")),
                    effort=str(step.get("effort", "")),
                )
                for step in (payload.get("remediation") or [])
                if isinstance(step, dict) and step.get("action")
            ][:6],
            alternatives=[
                Hypothesis(
                    statement=str(alt.get("statement", "")),
                    fault_domain=self._fault_domain(alt.get("fault_domain")),
                    confidence=self._clamp(alt.get("confidence")),
                    reasoning=str(alt.get("reasoning", "")),
                )
                for alt in (payload.get("alternatives") or [])
                if isinstance(alt, dict) and alt.get("statement")
            ][:4],
        )
        verdict.primary = Hypothesis(
            statement=verdict.headline,
            fault_domain=verdict.fault_domain,
            confidence=verdict.confidence,
            supporting_evidence=cited,
            reasoning=verdict.summary,
        )
        if trail:
            # Verdict allows extra fields, so the audit trail rides along into
            # the JSON report without needing a place in the schema.
            verdict.investigation_trail = trail

        self.bus.success(
            Stage.VERDICT,
            f"{cluster.fingerprint}: {verdict.headline} "
            f"({verdict.fault_domain.value}, {verdict.confidence_label})",
        )
        return verdict

    def _forced_verdict(
        self, cluster: FailureCluster, bundle: EvidenceBundle, reason: str
    ) -> Verdict:
        """Verdict produced when the run was cut short.

        Reporting an honest partial result is a first-class outcome, not an
        error path — the evidence that was collected is still on the page and
        still useful to whoever picks it up.
        """
        sources = sorted({e.source.value for e in bundle.items})
        return Verdict(
            cluster_fingerprint=cluster.fingerprint,
            headline=f"Analysis incomplete — {reason}",
            summary=(
                f"The investigation stopped before reaching a conclusion ({reason}). "
                f"{len(bundle.items)} evidence item(s) were collected from "
                f"{', '.join(sources) or 'no sources'} and are included below, so the "
                "work is not lost — re-run with a higher budget to complete it."
            ),
            fault_domain=FaultDomain.UNDETERMINED,
            confidence=0.0,
            confidence_label="unknown",
            evidence_used=[e.id for e in bundle.items][:20],
            gaps=dict(bundle.gaps),
            caveats=[f"Run terminated early: {reason}"],
        )

    @staticmethod
    def _clamp(value: Any) -> float:
        try:
            return max(0.0, min(1.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _fault_domain(value: Any) -> FaultDomain:
        try:
            return FaultDomain(str(value))
        except ValueError:
            return FaultDomain.UNDETERMINED

    # -- rendering ------------------------------------------------------- #

    def _render_failure(self, cluster: FailureCluster) -> str:
        record = cluster.representative
        lines = [
            f"test: {record.test_title}",
            f"suite: {record.suite}" if record.suite else "",
            f"spec: {record.spec_file}" if record.spec_file else "",
            f"project/browser: {record.project}" if record.project else "",
            f"environment: {record.environment}" if record.environment else "",
            f"failing step: {record.failing_step}" if record.failing_step else "",
            f"retries: {record.retry_count}" if record.retry_count else "",
            f"when: {record.started_at.isoformat()}" if record.started_at else "",
            "",
            f"{record.error_type + ': ' if record.error_type else ''}{record.error_message}",
        ]
        if record.api_calls:
            lines.append("\nHTTP calls observed:")
            for call in record.api_calls[:5]:
                status = f" → {call.status}" if call.status else ""
                lines.append(f"  {call.method} {call.path or call.url}{status}")
        if record.correlation_ids:
            lines.append(f"\ncorrelation ids: {', '.join(record.correlation_ids[:5])}")
        if record.stack_trace:
            frames = record.stack_trace.splitlines()[:12]
            lines.append("\nstack trace:\n" + "\n".join(frames))

        return self.redactor.scrub("\n".join(line for line in lines if line != ""))

    @staticmethod
    def _render_gaps(bundle: EvidenceBundle) -> str:
        if not bundle.gaps:
            return "(none — every planned source answered)"
        return "\n".join(f"- {source}: {reason}" for source, reason in bundle.gaps.items())
