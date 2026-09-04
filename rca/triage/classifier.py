"""Two-stage classification: rules first, model second.

Deterministic rules handle the overwhelming majority of real failures — a
Playwright timeout looks like a Playwright timeout every single time — and they
are free, instant, and auditable. The model is only consulted for the residue
the rules could not place confidently, and then for *all* of the residue in one
batched call rather than one call per cluster.

On a typical 200-failure sheet that is one model call for the entire triage
stage, which is what keeps a full run inside a Pro subscription's usage window.
"""

from __future__ import annotations

from ..core.events import EventBus, Stage
from ..core.models import ErrorCategory, FailureCluster
from ..llm.gateway import LLMGateway
from .taxonomy import Taxonomy

CLASSIFY_SCHEMA = {
    "type": "object",
    "properties": {
        "classifications": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "fingerprint": {"type": "string"},
                    "category": {"type": "string"},
                    "confidence": {"type": "number"},
                    "rationale": {"type": "string"},
                },
                "required": ["fingerprint", "category", "confidence", "rationale"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["classifications"],
    "additionalProperties": False,
}

SYSTEM = (
    "You classify automated end-to-end test failures into a fixed taxonomy. "
    "You are precise and conservative: when a failure genuinely does not fit a "
    "category, you say 'unknown' with low confidence rather than forcing it into "
    "the nearest label. A wrong label sends the whole investigation to the wrong "
    "data sources, which is worse than no label."
)


class Classifier:
    def __init__(
        self,
        taxonomy: Taxonomy,
        gateway: LLMGateway | None = None,
        *,
        confidence_floor: float = 0.7,
        llm_fallback: bool = True,
        bus: EventBus | None = None,
    ) -> None:
        self.taxonomy = taxonomy
        self.gateway = gateway
        self.confidence_floor = confidence_floor
        self.llm_fallback = llm_fallback
        self.bus = bus or EventBus()

    def classify(self, clusters: list[FailureCluster]) -> list[FailureCluster]:
        """Annotate each cluster in place with category, confidence and rationale."""
        undecided: list[FailureCluster] = []

        for cluster in clusters:
            rule, score = self.taxonomy.classify(cluster.representative)
            if rule is not None and score >= self.confidence_floor:
                cluster.category = rule.id
                cluster.category_confidence = score
                cluster.category_rationale = f"Matched taxonomy rule '{rule.id}'."
            elif rule is not None:
                # A weak match is still a better starting point than nothing.
                cluster.category = rule.id
                cluster.category_confidence = score
                cluster.category_rationale = f"Weak match on rule '{rule.id}'."
                undecided.append(cluster)
            else:
                cluster.category = ErrorCategory.UNKNOWN.value
                cluster.category_confidence = 0.0
                cluster.category_rationale = "No taxonomy rule matched."
                undecided.append(cluster)

        decided = len(clusters) - len(undecided)
        self.bus.info(
            Stage.TRIAGE,
            f"Rules classified {decided}/{len(clusters)} clusters",
            decided=decided,
            undecided=len(undecided),
        )

        if undecided and self.llm_fallback and self.gateway is not None:
            self._classify_with_model(undecided)

        return clusters

    # ------------------------------------------------------------------ #

    def _classify_with_model(self, clusters: list[FailureCluster]) -> None:
        prompt = self._build_prompt(clusters)
        result = self.gateway.complete_json(  # type: ignore[union-attr]
            SYSTEM,
            prompt,
            CLASSIFY_SCHEMA,
            label=f"classify {len(clusters)} unmatched cluster(s)",
            stage=Stage.TRIAGE,
            default={"classifications": []},
        )

        by_fingerprint = {c.fingerprint: c for c in clusters}
        valid_ids = set(self.taxonomy.ids()) | {ErrorCategory.UNKNOWN.value}
        applied = 0

        for entry in (result or {}).get("classifications", []):
            cluster = by_fingerprint.get(str(entry.get("fingerprint", "")))
            category = str(entry.get("category", "")).strip()
            if cluster is None or category not in valid_ids:
                continue
            confidence = float(entry.get("confidence", 0.0) or 0.0)
            # Only overwrite a rule verdict when the model is more sure than it was.
            if confidence >= cluster.category_confidence:
                cluster.category = category
                cluster.category_confidence = min(confidence, 0.9)  # never fully certain
                cluster.category_rationale = str(entry.get("rationale", ""))[:400]
                applied += 1

        self.bus.info(Stage.TRIAGE, f"Model refined {applied} cluster classification(s)")

    def _build_prompt(self, clusters: list[FailureCluster]) -> str:
        blocks = []
        for cluster in clusters:
            record = cluster.representative
            statuses = sorted({str(c.status) for c in record.api_calls if c.status})
            blocks.append(
                "\n".join(
                    filter(
                        None,
                        [
                            f"### fingerprint: {cluster.fingerprint}",
                            f"occurrences: {cluster.count}",
                            f"test: {record.test_title}" if record.test_title else "",
                            f"spec: {record.spec_file}" if record.spec_file else "",
                            f"failing step: {record.failing_step}" if record.failing_step else "",
                            f"http statuses observed: {', '.join(statuses)}" if statuses else "",
                            f"error type: {record.error_type}" if record.error_type else "",
                            "error:",
                            record.error_message[:1200],
                            ("stack (first lines):\n" + "\n".join(record.stack_trace.splitlines()[:8]))
                            if record.stack_trace
                            else "",
                        ],
                    )
                )
            )

        return (
            "Assign exactly one category to each failure below.\n\n"
            "Available categories:\n"
            f"{self.taxonomy.catalogue()}\n"
            "- unknown: genuinely does not fit any category above\n\n"
            "Confidence is your probability that the category is correct: use "
            "below 0.5 when the evidence is thin. Keep each rationale to one "
            "sentence naming the specific signal you used.\n\n"
            "Failures:\n\n" + "\n\n".join(blocks) + "\n\n"
            "Return one classification per fingerprint listed above."
        )
