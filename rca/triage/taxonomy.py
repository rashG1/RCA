"""The error taxonomy — the system's configurable brain.

Everything about *what an error means* and *where to look for its cause* lives
in ``config/taxonomy.yaml``, not in Python. A client with a different stack
edits YAML; nobody forks the engine.

Each rule declares three things:

**match**   how to recognise this category from the failure text
**route**   which sources to consult, and what to ask each one
**focus**   the sentence handed to the model telling it what to prove or refute

That third field is what stops the analysis from wandering. "Timeout" and
"assertion mismatch" need genuinely different investigations, and the taxonomy
is where that difference is written down.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from ..core.errors import ConfigError
from ..core.models import EvidenceSource, FailureRecord, FaultDomain


@dataclass
class RouteHint:
    """One planned retrieval, declared in YAML."""

    source: EvidenceSource
    query: str = ""
    reason: str = ""
    required: bool = False
    params: dict[str, Any] = field(default_factory=dict)


@dataclass
class TaxonomyRule:
    id: str
    label: str = ""
    description: str = ""
    #: Any of these matching is enough.
    any_of: list[re.Pattern[str]] = field(default_factory=list)
    #: All of these must match.
    all_of: list[re.Pattern[str]] = field(default_factory=list)
    #: None of these may match.
    none_of: list[re.Pattern[str]] = field(default_factory=list)
    #: HTTP statuses seen in the failure's API calls that imply this category.
    status_codes: list[int] = field(default_factory=list)
    confidence: float = 0.8
    #: Prior on who owns the fix. The investigator may override it with evidence.
    fault_bias: FaultDomain = FaultDomain.UNDETERMINED
    focus: str = ""
    routes: list[RouteHint] = field(default_factory=list)
    #: Higher wins when several rules match.
    priority: int = 0

    def score(self, record: FailureRecord) -> float:
        """0.0 for no match, else this rule's confidence, nudged by corroboration."""
        haystack = "\n".join(
            (record.error_type, record.error_message, record.failing_step, record.stack_trace[:2000])
        )

        if any(pattern.search(haystack) for pattern in self.none_of):
            return 0.0
        if self.all_of and not all(pattern.search(haystack) for pattern in self.all_of):
            return 0.0

        hits = sum(1 for pattern in self.any_of if pattern.search(haystack))
        status_hit = bool(self.status_codes) and any(
            call.status in self.status_codes for call in record.api_calls
        )

        if not hits and not status_hit and not self.all_of:
            return 0.0

        score = self.confidence
        # Two independent signals agreeing is meaningfully stronger than one.
        if hits > 1 or (hits and status_hit):
            score = min(0.98, score + 0.08)
        if status_hit and not hits:
            score = min(0.95, score + 0.05)
        return score


class Taxonomy:
    def __init__(self, rules: list[TaxonomyRule], default_routes: list[RouteHint] | None = None):
        self.rules = sorted(rules, key=lambda r: (-r.priority, r.id))
        self.default_routes = default_routes or []

    # ------------------------------------------------------------------ #

    @classmethod
    def load(cls, path: str | Path) -> Taxonomy:
        target = Path(path)
        if not target.exists():
            raise ConfigError(
                f"Taxonomy file not found: {target}",
                hint="Copy the shipped config/taxonomy.yaml, or point triage.taxonomy_file at yours.",
            )
        try:
            data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise ConfigError(f"Could not parse {target}: {exc}") from exc

        rules = [cls._build_rule(entry, target) for entry in (data.get("categories") or [])]
        if not rules:
            raise ConfigError(f"{target} defines no categories.")
        defaults = [cls._build_route(r, target) for r in (data.get("default_routes") or [])]
        return cls(rules, defaults)

    @staticmethod
    def _compile(patterns: Any, where: Path) -> list[re.Pattern[str]]:
        compiled = []
        for pattern in patterns or []:
            try:
                compiled.append(re.compile(pattern, re.IGNORECASE | re.MULTILINE))
            except re.error as exc:
                raise ConfigError(f"Bad regex in {where}: {pattern!r} — {exc}") from exc
        return compiled

    @staticmethod
    def _build_route(entry: Any, where: Path) -> RouteHint:
        if isinstance(entry, str):
            entry = {"source": entry}
        if not isinstance(entry, dict) or "source" not in entry:
            raise ConfigError(f"Bad route entry in {where}: {entry!r}")
        try:
            source = EvidenceSource(entry["source"])
        except ValueError as exc:
            valid = ", ".join(s.value for s in EvidenceSource)
            raise ConfigError(f"Unknown source '{entry['source']}' in {where}. Valid: {valid}") from exc
        return RouteHint(
            source=source,
            query=str(entry.get("query", "")),
            reason=str(entry.get("reason", "")),
            required=bool(entry.get("required", False)),
            params=dict(entry.get("params") or {}),
        )

    @classmethod
    def _build_rule(cls, entry: dict[str, Any], where: Path) -> TaxonomyRule:
        if not isinstance(entry, dict) or "id" not in entry:
            raise ConfigError(f"Every category in {where} needs an 'id'. Got: {entry!r}")
        match = entry.get("match") or {}
        try:
            bias = FaultDomain(entry.get("fault_bias", "undetermined"))
        except ValueError:
            valid = ", ".join(d.value for d in FaultDomain)
            raise ConfigError(
                f"Unknown fault_bias '{entry.get('fault_bias')}' in {where}. Valid: {valid}"
            ) from None

        return TaxonomyRule(
            id=str(entry["id"]),
            label=str(entry.get("label") or entry["id"].replace("_", " ").title()),
            description=str(entry.get("description", "")),
            any_of=cls._compile(match.get("any"), where),
            all_of=cls._compile(match.get("all"), where),
            none_of=cls._compile(match.get("none"), where),
            status_codes=[int(s) for s in (match.get("status_codes") or [])],
            confidence=float(entry.get("confidence", 0.8)),
            fault_bias=bias,
            focus=str(entry.get("focus", "")),
            routes=[cls._build_route(r, where) for r in (entry.get("route") or [])],
            priority=int(entry.get("priority", 0)),
        )

    # ------------------------------------------------------------------ #

    def get(self, category_id: str) -> TaxonomyRule | None:
        return next((r for r in self.rules if r.id == category_id), None)

    def ids(self) -> list[str]:
        return [r.id for r in self.rules]

    def classify(self, record: FailureRecord) -> tuple[TaxonomyRule | None, float]:
        """Best-matching rule and its score, or ``(None, 0.0)``.

        Among the rules that matched, **priority decides**, and score only
        breaks ties. That ordering matters more than it looks: a generic rule
        can easily accumulate more regex hits than a specific one — "Request
        failed with status code 401" matches two of the generic 4xx patterns
        and only one of the auth patterns — and without priority winning
        outright, the generic rule would take it and send the investigation to
        the wrong sources.

        Priority is authored deliberately in the YAML, so a client can always
        force a specific rule to win. Score still travels onward as the
        confidence, so a weak match stays visibly weak.
        """
        matches = [(rule, rule.score(record)) for rule in self.rules]
        matches = [(rule, score) for rule, score in matches if score > 0.0]
        if not matches:
            return None, 0.0
        return max(matches, key=lambda pair: (pair[0].priority, pair[1]))

    def catalogue(self) -> str:
        """Category list rendered for the classification prompt."""
        lines = []
        for rule in self.rules:
            summary = rule.description or rule.label
            lines.append(f"- {rule.id}: {summary}")
        return "\n".join(lines)
