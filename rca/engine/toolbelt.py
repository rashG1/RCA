"""Follow-up actions the investigator can request.

The initial evidence sweep is planned by the taxonomy, which is deterministic
and therefore blind to anything specific about this failure. The toolbelt is the
escape hatch: after reading the first round, the model can ask for one more
thing — the file a stack frame pointed at, the spec clause a log line
contradicts, the logs for a correlation id it just discovered.

Actions are a closed set with validated arguments. The model never gets to run a
command, name a shell, or reach a path outside the configured roots. That is
what makes it safe to let it steer.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..core.config import Config
from ..core.events import EventBus, Stage
from ..core.models import (
    Evidence,
    EvidenceSource,
    FailureCluster,
    SourceQuery,
)
from ..core.redaction import Redactor
from ..connectors.base import CollectionContext
from .collector import Collector


class Action:
    def __init__(self, name: str, description: str, arguments: dict[str, str]) -> None:
        self.name = name
        self.description = description
        self.arguments = arguments

    def render(self) -> str:
        args = ", ".join(f"{k} ({v})" for k, v in self.arguments.items())
        return f"- {self.name}({args}): {self.description}"


ACTIONS: dict[str, Action] = {
    "search_specs": Action(
        "search_specs",
        "Search product and function specifications for the documented, intended behaviour.",
        {"query": "what to look for, in plain words"},
    ),
    "search_code": Action(
        "search_code",
        "Search the application source for identifiers, functions or constants.",
        {"terms": "space-separated identifiers"},
    ),
    "read_file": Action(
        "read_file",
        "Read a source file, or a window around one line of it.",
        {"path": "path relative to the code root", "line": "optional line number to centre on"},
    ),
    "read_scenario": Action(
        "read_scenario",
        "Read an E2E test's body and the helpers it imports.",
        {"spec_file": "spec path", "test_title": "optional exact test title"},
    ),
    "query_logs": Action(
        "query_logs",
        "Query the owning component's CloudWatch logs for a specific string.",
        {"filter": "a correlation id, route or error string to match"},
    ),
    "search_confluence": Action(
        "search_confluence",
        "Search Confluence for runbooks, release notes and known issues.",
        {"query": "search words"},
    ),
}


class Toolbelt:
    def __init__(
        self,
        config: Config,
        collector: Collector,
        bus: EventBus | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        self.config = config
        self.collector = collector
        self.bus = bus or EventBus()
        self.redactor = redactor or Redactor(enabled=False)
        self.code_root = config.code_root

    # ------------------------------------------------------------------ #

    def catalogue(self) -> str:
        available = self.collector.availability()

        def usable(source: EvidenceSource) -> bool:
            return available.get(source, (False, ""))[0]

        lines = []
        for name, action in ACTIONS.items():
            source = _ACTION_SOURCE.get(name)
            if source is not None and not usable(source):
                continue
            lines.append(action.render())
        return "\n".join(lines)

    def enabled_actions(self) -> list[str]:
        available = self.collector.availability()
        return [
            name
            for name in ACTIONS
            if _ACTION_SOURCE.get(name) is None
            or available.get(_ACTION_SOURCE[name], (False, ""))[0]
        ]

    # ------------------------------------------------------------------ #

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> tuple[list[Evidence], str]:
        """Run one action. Returns ``(evidence, error_message)``.

        An unknown action or a bad argument comes back as an error string the
        model can read and correct, not as an exception — a wrong guess should
        cost one iteration, not the whole investigation.
        """
        if name not in ACTIONS:
            return [], f"Unknown action '{name}'. Available: {', '.join(self.enabled_actions())}."
        if name not in self.enabled_actions():
            return [], f"Action '{name}' is unavailable because its data source is not configured."

        handler = getattr(self, f"_do_{name}")
        try:
            return handler(arguments, cluster, context)
        except Exception as exc:  # noqa: BLE001
            return [], f"{name} failed: {type(exc).__name__}: {exc}"

    # -- handlers -------------------------------------------------------- #

    def _via_connector(
        self,
        source: EvidenceSource,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> tuple[list[Evidence], str]:
        connector = self.collector.get(source)
        if connector is None:
            return [], f"No connector for {source.value}."
        evidence = connector.collect(query, cluster, context)
        if not evidence:
            return [], f"{source.value} returned nothing for that query."
        return evidence, ""

    def _do_search_specs(self, arguments, cluster, context):
        query = str(arguments.get("query", "")).strip()
        if not query:
            return [], "search_specs needs a 'query'."
        return self._via_connector(
            EvidenceSource.SPEC,
            SourceQuery(source=EvidenceSource.SPEC, query=query, reason="follow-up"),
            cluster,
            context,
        )

    def _do_search_code(self, arguments, cluster, context):
        terms = str(arguments.get("terms", "")).strip()
        if not terms:
            return [], "search_code needs 'terms'."
        return self._via_connector(
            EvidenceSource.CODEBASE,
            SourceQuery(source=EvidenceSource.CODEBASE, query=terms, reason="follow-up"),
            cluster,
            context,
        )

    def _do_read_scenario(self, arguments, cluster, context):
        spec_file = str(arguments.get("spec_file", "")).strip()
        title = str(arguments.get("test_title", "")).strip()
        if not spec_file and not title:
            return [], "read_scenario needs 'spec_file' or 'test_title'."

        # Retarget a copy of the cluster so the connector's own lookup logic
        # applies to the file the model asked about, not the original failure's.
        probe = cluster.model_copy(deep=True)
        record = probe.representative
        if spec_file:
            record.spec_file = spec_file
        if title:
            record.test_title = title
        probe.records = [record]
        return self._via_connector(
            EvidenceSource.E2E,
            SourceQuery(source=EvidenceSource.E2E, query=spec_file or title, reason="follow-up"),
            probe,
            context,
        )

    def _do_query_logs(self, arguments, cluster, context):
        filter_text = str(arguments.get("filter", "")).strip()
        if not filter_text:
            return [], "query_logs needs a 'filter'."
        probe = cluster.model_copy(deep=True)
        # Route the requested string through the correlation-id path, which is
        # the connector's most precise query shape.
        probe.records[0].correlation_ids = [filter_text]
        return self._via_connector(
            EvidenceSource.CLOUDWATCH,
            SourceQuery(source=EvidenceSource.CLOUDWATCH, query=filter_text, reason="follow-up"),
            probe,
            context,
        )

    def _do_search_confluence(self, arguments, cluster, context):
        query = str(arguments.get("query", "")).strip()
        if not query:
            return [], "search_confluence needs a 'query'."
        return self._via_connector(
            EvidenceSource.CONFLUENCE,
            SourceQuery(source=EvidenceSource.CONFLUENCE, query=query, reason="follow-up"),
            cluster,
            context,
        )

    def _do_read_file(self, arguments, cluster, context):
        raw = str(arguments.get("path", "")).strip()
        if not raw:
            return [], "read_file needs a 'path'."

        target = self._safe_path(raw)
        if target is None:
            return [], (
                f"'{raw}' is outside the configured code root, or does not exist. "
                "Use a path relative to the project root."
            )

        try:
            text = target.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return [], f"Could not read {raw}: {exc}"

        line = arguments.get("line")
        display = self._display(target)
        if line:
            try:
                centre = int(line)
            except (TypeError, ValueError):
                centre = 0
            if centre > 0:
                lines = text.splitlines()
                start = max(0, centre - 40)
                end = min(len(lines), centre + 40)
                width = len(str(end))
                body = "\n".join(
                    f"{'>' if i + 1 == centre else ' '} {str(i + 1).rjust(width)} | {lines[i]}"
                    for i in range(start, end)
                )
                return [
                    Evidence(
                        source=EvidenceSource.CODEBASE,
                        title=f"{display} around line {centre}",
                        content=self.redactor.scrub(body),
                        uri=f"{display}#L{centre}",
                        score=0.8,
                        metadata={"file": display, "line": centre},
                    )
                ], ""

        truncated = len(text) > 20000
        return [
            Evidence(
                source=EvidenceSource.CODEBASE,
                title=f"File: {display}",
                content=self.redactor.scrub(text[:20000] + ("\n… [truncated]" if truncated else "")),
                uri=display,
                score=0.8,
                metadata={"file": display, "truncated": truncated},
            )
        ], ""

    # -- path safety ------------------------------------------------------ #

    def _safe_path(self, raw: str) -> Path | None:
        """Resolve a model-supplied path, refusing anything outside the roots.

        Path traversal here would let a prompt injection in a log line read
        arbitrary files, so resolution is strict: candidates are resolved to
        absolute form and must sit under an allowed root.
        """
        roots = [self.code_root, self.config.base_dir]
        for source in (
            self.config.sources.e2e.root,
            self.config.sources.codebase.root,
            *self.config.sources.product_specs.paths,
        ):
            if source:
                roots.append(self.config.resolve(source))

        cleaned = raw.replace("\\", "/").lstrip("/")
        for root in roots:
            try:
                candidate = (root / cleaned).resolve()
                candidate.relative_to(root.resolve())
            except (ValueError, OSError):
                continue
            if candidate.is_file():
                return candidate

        # Fall back to a filename search inside the code root only.
        name = Path(cleaned).name
        if name and name != cleaned:
            matches = [
                p
                for p in self.code_root.rglob(name)
                if p.is_file() and "node_modules" not in p.parts
            ][:2]
            if len(matches) == 1:
                return matches[0]
        return None

    def _display(self, path: Path) -> str:
        for base in (self.code_root, self.config.base_dir):
            try:
                return str(path.relative_to(base)).replace("\\", "/")
            except ValueError:
                continue
        return path.name


_ACTION_SOURCE: dict[str, EvidenceSource | None] = {
    "search_specs": EvidenceSource.SPEC,
    "search_code": EvidenceSource.CODEBASE,
    "read_file": None,  # plain filesystem read, always available
    "read_scenario": EvidenceSource.E2E,
    "query_logs": EvidenceSource.CLOUDWATCH,
    "search_confluence": EvidenceSource.CONFLUENCE,
}


def render_action_request(name: str, arguments: dict[str, Any]) -> str:
    return f"{name}({json.dumps(arguments, ensure_ascii=False)})"
