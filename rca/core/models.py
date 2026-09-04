"""Domain model.

These types are the contract between every layer. Ingestion produces
`FailureRecord`s, triage groups them into `FailureCluster`s and attaches an
`InvestigationPlan`, collectors produce `Evidence`, and the investigator turns
evidence into `Hypothesis` objects and finally a `Verdict`.

Everything is a pydantic model so the whole pipeline can be serialised to JSON
at any stage — that is what makes runs reproducible and diffable.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


# --------------------------------------------------------------------------- #
# Failures
# --------------------------------------------------------------------------- #


class ErrorCategory(str, Enum):
    """Top level taxonomy. Extend it in config/taxonomy.yaml, not here —
    unknown categories are accepted and carried through as strings."""

    ASSERTION = "assertion"
    TIMEOUT = "timeout"
    LOCATOR = "locator"
    NETWORK = "network"
    HTTP_SERVER_ERROR = "http_5xx"
    HTTP_CLIENT_ERROR = "http_4xx"
    AUTH = "auth"
    DATA_SETUP = "data_setup"
    ENVIRONMENT = "environment"
    RACE_CONDITION = "race_condition"
    BROWSER_CRASH = "browser_crash"
    UNKNOWN = "unknown"


class FaultDomain(str, Enum):
    """Who owns the fix. This is the single most useful field in the report:
    it routes the ticket."""

    PRODUCT_DEFECT = "product_defect"
    TEST_DEFECT = "test_defect"
    TEST_DATA = "test_data"
    ENVIRONMENT = "environment"
    INFRASTRUCTURE = "infrastructure"
    FLAKE = "flake"
    UNDETERMINED = "undetermined"


class ApiCall(Base):
    """An HTTP call observed during the failing test.

    Populated from Playwright API-request fixtures, HAR attachments, or explicit
    columns in the error sheet. This is the bridge from a test failure to a
    backend component: the route resolves to an owning service, which resolves
    to CloudWatch log groups.
    """

    method: str = "GET"
    url: str = ""
    path: str = ""
    status: int | None = None
    request_id: str | None = None
    correlation_id: str | None = None
    duration_ms: float | None = None
    request_body: str | None = None
    response_body: str | None = None
    timestamp: datetime | None = None


class FailureRecord(Base):
    """One failing test occurrence, normalised from whatever format it arrived in."""

    id: str
    test_title: str = ""
    suite: str = ""
    spec_file: str = ""
    project: str = ""
    environment: str = ""

    error_message: str = ""
    error_type: str = ""
    stack_trace: str = ""
    failing_step: str = ""

    started_at: datetime | None = None
    duration_ms: float | None = None
    retry_count: int = 0
    status: str = "failed"

    api_calls: list[ApiCall] = Field(default_factory=list)
    correlation_ids: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)

    #: Anything the source format carried that we did not model explicitly.
    raw: dict[str, Any] = Field(default_factory=dict)

    @property
    def signature_text(self) -> str:
        """The text used for fingerprinting and for semantic retrieval."""
        return "\n".join(
            part for part in (self.error_type, self.error_message, self.failing_step) if part
        )

    def window(self, before_s: int, after_s: int) -> tuple[datetime, datetime]:
        """Time window to query logs over, centred on the failure."""
        anchor = self.started_at or _utcnow()
        from datetime import timedelta

        return anchor - timedelta(seconds=before_s), anchor + timedelta(seconds=after_s)


class FailureCluster(Base):
    """A group of failures that share a fingerprint.

    Clustering is what turns "200 red tests" into "6 things are actually broken".
    An investigation runs once per cluster, not once per record.
    """

    fingerprint: str
    signature: str
    category: str = ErrorCategory.UNKNOWN.value
    category_confidence: float = 0.0
    category_rationale: str = ""
    records: list[FailureRecord] = Field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.records)

    @property
    def representative(self) -> FailureRecord:
        """The record an investigation actually reads.

        Prefer the one carrying the most context (API calls, correlation ids,
        a stack trace) — a richer exemplar produces a better analysis.
        """
        return max(
            self.records,
            key=lambda r: (
                len(r.api_calls),
                len(r.correlation_ids),
                len(r.stack_trace),
                len(r.error_message),
            ),
        )

    @property
    def affected_specs(self) -> list[str]:
        return sorted({r.spec_file for r in self.records if r.spec_file})

    @property
    def affected_tests(self) -> list[str]:
        return sorted({r.test_title for r in self.records if r.test_title})


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #


class EvidenceSource(str, Enum):
    FAILURE = "failure"
    SPEC = "product_spec"
    E2E = "e2e_scenario"
    API_CATALOG = "api_catalog"
    CLOUDWATCH = "cloudwatch"
    CONFLUENCE = "confluence"
    CODEBASE = "codebase"
    HISTORY = "history"


class Evidence(Base):
    """One retrieved fact, always citable.

    Every claim in a verdict must point at evidence ids. That constraint is what
    keeps the output auditable rather than plausible-sounding.
    """

    id: str = ""
    source: EvidenceSource
    title: str
    content: str
    uri: str = ""
    #: Retrieval score, comparable only within a single source.
    score: float = 0.0
    timestamp: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    def model_post_init(self, _context: Any) -> None:
        if not self.id:
            digest = hashlib.sha1(
                f"{self.source.value}|{self.uri}|{self.title}|{self.content[:512]}".encode()
            ).hexdigest()[:10]
            self.id = f"{self.source.value[:4].upper()}-{digest}"

    def render(self, max_chars: int = 2000) -> str:
        body = self.content if len(self.content) <= max_chars else self.content[:max_chars] + "\n…[truncated]"
        head = f"[{self.id}] {self.source.value} :: {self.title}"
        if self.uri:
            head += f"  <{self.uri}>"
        return f"{head}\n{body}"


class EvidenceBundle(Base):
    """Everything gathered for one cluster, plus what could not be gathered."""

    items: list[Evidence] = Field(default_factory=list)
    #: source -> reason, for sources that were planned but did not answer.
    gaps: dict[str, str] = Field(default_factory=dict)

    def add(self, *evidence: Evidence) -> None:
        seen = {e.id for e in self.items}
        for item in evidence:
            if item.id not in seen:
                self.items.append(item)
                seen.add(item.id)

    def by_source(self, source: EvidenceSource) -> list[Evidence]:
        return [e for e in self.items if e.source == source]

    def index(self) -> dict[str, Evidence]:
        return {e.id: e for e in self.items}

    def render(self, max_chars_each: int = 2000) -> str:
        if not self.items:
            return "(no evidence collected)"
        return "\n\n".join(e.render(max_chars_each) for e in self.items)


# --------------------------------------------------------------------------- #
# Planning
# --------------------------------------------------------------------------- #


class SourceQuery(Base):
    """A single planned retrieval against one source."""

    source: EvidenceSource
    query: str = ""
    reason: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    required: bool = False


class InvestigationPlan(Base):
    """Which sources to pull for this cluster, and why.

    Produced by the taxonomy (deterministic rules) and optionally refined by the
    model. Printing this before execution is the system's "show your work" step —
    the user can see and edit the plan before any paid call is made.
    """

    cluster_fingerprint: str
    category: str
    queries: list[SourceQuery] = Field(default_factory=list)
    focus: str = ""
    notes: list[str] = Field(default_factory=list)

    def sources(self) -> list[EvidenceSource]:
        seen: list[EvidenceSource] = []
        for q in self.queries:
            if q.source not in seen:
                seen.append(q.source)
        return seen


# --------------------------------------------------------------------------- #
# Conclusions
# --------------------------------------------------------------------------- #


class Hypothesis(Base):
    statement: str
    fault_domain: FaultDomain = FaultDomain.UNDETERMINED
    confidence: float = 0.0
    supporting_evidence: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)
    reasoning: str = ""


class RemediationStep(Base):
    action: str
    target: str = ""
    owner: str = ""
    effort: str = ""


class Verdict(Base):
    """The deliverable for one cluster."""

    cluster_fingerprint: str
    headline: str
    summary: str = ""
    fault_domain: FaultDomain = FaultDomain.UNDETERMINED
    confidence: float = 0.0
    confidence_label: str = "unknown"

    primary: Hypothesis | None = None
    alternatives: list[Hypothesis] = Field(default_factory=list)

    causal_chain: list[str] = Field(default_factory=list)
    remediation: list[RemediationStep] = Field(default_factory=list)
    suspect_locations: list[str] = Field(default_factory=list)

    evidence_used: list[str] = Field(default_factory=list)
    gaps: dict[str, str] = Field(default_factory=dict)
    caveats: list[str] = Field(default_factory=list)

    @staticmethod
    def label_for(confidence: float) -> str:
        """Named confidence bands.

        Bands beat bare numbers for trust calibration: a reader can act on
        "likely" but cannot meaningfully act on the difference between 0.62 and
        0.67.
        """
        if confidence >= 0.85:
            return "confirmed"
        if confidence >= 0.65:
            return "likely"
        if confidence >= 0.40:
            return "possible"
        if confidence > 0.0:
            return "speculative"
        return "unknown"


class RunStats(Base):
    started_at: datetime = Field(default_factory=_utcnow)
    finished_at: datetime | None = None
    records_ingested: int = 0
    clusters: int = 0
    evidence_items: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    provider: str = ""
    model: str = ""

    @property
    def duration_s(self) -> float:
        end = self.finished_at or _utcnow()
        return (end - self.started_at).total_seconds()


class RunResult(Base):
    """The complete output of one `rca analyze` invocation."""

    run_id: str
    verdicts: list[Verdict] = Field(default_factory=list)
    clusters: list[FailureCluster] = Field(default_factory=list)
    plans: list[InvestigationPlan] = Field(default_factory=list)
    bundles: dict[str, EvidenceBundle] = Field(default_factory=dict)
    stats: RunStats = Field(default_factory=RunStats)
