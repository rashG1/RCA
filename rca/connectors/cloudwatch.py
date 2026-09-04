"""CloudWatch Logs — the server-side truth behind a client-side symptom.

A Playwright assertion tells you the response was wrong. It never tells you why.
The why is in the service's own logs, and the whole point of the API catalog
step is that by the time this connector runs it already knows *which* log groups
to read rather than having to search all of them.

Queries are scoped three ways, strongest first:

1. **Correlation id** — an exact match on the identifier the test observed.
   One query, a handful of lines, the actual stack trace that caused the 500.
2. **Route + time window** — when no correlation id was captured, filter on the
   request path within a window centred on the failure.
3. **Error level + time window** — last resort, and flagged as such in the
   evidence so nobody mistakes a coincidence for a cause.

Two transports are supported: an MCP server (works with the AWS Labs CloudWatch
server, or any equivalent a client already runs) and boto3 Logs Insights.
``mode: auto`` prefers MCP and falls back.
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from typing import Any

from ..core.models import Evidence, EvidenceSource, FailureCluster, SourceQuery
from .base import CollectionContext, Connector, ResolvedComponent
from .mcp_client import MCPClient, MCPServerSpec

#: Tool names the AWS Labs CloudWatch MCP server and its variants expose.
_MCP_QUERY_TOOLS = (
    "execute_log_insights_query",
    "start_query",
    "run_log_insights_query",
    "query_logs",
    "cloudwatch_logs_query",
)


def escape_insights_literal(value: str) -> str:
    """Escape a value for embedding in a Logs Insights ``like`` pattern."""
    return value.replace("\\", "\\\\").replace('"', '\\"')


class CloudWatchConnector(Connector):
    source = EvidenceSource.CLOUDWATCH
    name = "cloudwatch"
    #: After the API catalog, which supplies the log groups.
    order = 60

    def __init__(self, config) -> None:
        super().__init__(config)
        self.settings = config.sources.cloudwatch
        self._mcp: MCPClient | None = None

    # -- availability --------------------------------------------------- #

    def available(self) -> tuple[bool, str]:
        if not self.settings.enabled:
            return False, "disabled in config (set sources.cloudwatch.enabled: true)"
        mode = self.settings.mode
        if mode in {"mcp", "auto"}:
            client = self._mcp_client()
            if client is not None:
                ok, status = client.check()
                if ok:
                    return True, f"via MCP server '{self.settings.mcp_server}' — {status}"
                if mode == "mcp":
                    return False, f"MCP server '{self.settings.mcp_server}': {status}"
        if mode in {"boto3", "auto"}:
            return self._boto3_health()
        return False, f"unknown mode '{mode}'"

    def _boto3_health(self) -> tuple[bool, str]:
        try:
            import boto3
        except ImportError:
            return False, "boto3 is not installed (pip install 'rca-copilot[connectors]')"
        try:
            client = self._boto3_client()
            client.describe_log_groups(limit=1)
            return True, f"boto3 Logs Insights in {self.settings.region}"
        except Exception as exc:  # noqa: BLE001
            return False, f"AWS credentials or permissions problem: {type(exc).__name__}: {exc}"

    def _mcp_client(self) -> MCPClient | None:
        if self._mcp is not None:
            return self._mcp
        servers = getattr(self.config, "mcp", None)
        spec_data = (getattr(servers, "servers", {}) or {}).get(self.settings.mcp_server)
        if not spec_data:
            return None
        spec = MCPServerSpec.from_dict(
            self.settings.mcp_server,
            spec_data if isinstance(spec_data, dict) else spec_data.model_dump(),
        )
        self._mcp = MCPClient(spec)
        return self._mcp

    def _boto3_client(self):
        import boto3

        session_args: dict[str, Any] = {"region_name": self.settings.region}
        if self.settings.profile:
            session_args["profile_name"] = self.settings.profile
        return boto3.Session(**session_args).client("logs")

    # -- collection ----------------------------------------------------- #

    def collect(
        self,
        query: SourceQuery,
        cluster: FailureCluster,
        context: CollectionContext,
    ) -> list[Evidence]:
        record = cluster.representative
        components = context.components()
        log_groups = self._log_groups(components, query)

        if not log_groups:
            self._warn(
                context,
                "no log groups resolved — add log_groups to the owning component "
                "in config/component_map.yaml",
            )
            return []

        start, end = record.window(self.settings.window_before_s, self.settings.window_after_s)
        insights_query, scope, precision = self._build_query(record, query)
        self._log(
            context,
            f"querying {len(log_groups)} log group(s) by {scope} "
            f"({start:%H:%M:%S}–{end:%H:%M:%S})",
        )

        try:
            rows = self._execute(log_groups, insights_query, start, end)
        except Exception as exc:  # noqa: BLE001 — a dead source is a gap, not a crash
            self._warn(context, f"query failed: {type(exc).__name__}: {exc}")
            return []

        if not rows:
            return [
                self._evidence(
                    context,
                    title=f"CloudWatch: no matching entries ({scope})",
                    content=(
                        f"Searched {', '.join(log_groups)} between {start.isoformat()} and "
                        f"{end.isoformat()} using:\n\n{insights_query}\n\n"
                        "Nothing matched. That is itself informative: either the request never "
                        "reached this component, or the failure happened before any logging."
                    ),
                    uri=self._console_url(log_groups[0], start, end),
                    score=0.3,
                    scope=scope,
                    empty=True,
                )
            ]

        component_names = ", ".join(c.name for c in components) or "unresolved component"
        return [
            self._evidence(
                context,
                title=f"CloudWatch logs for {component_names} ({scope})",
                content=self._render_rows(rows, insights_query, log_groups, precision),
                uri=self._console_url(log_groups[0], start, end),
                score=precision,
                timestamp=record.started_at,
                scope=scope,
                log_groups=log_groups,
                event_count=len(rows),
            )
        ]

    # -- query construction --------------------------------------------- #

    def _log_groups(self, components: list[ResolvedComponent], query: SourceQuery) -> list[str]:
        groups: list[str] = []
        for component in components:
            groups.extend(component.log_groups)
        groups.extend(str(g) for g in (query.params.get("log_groups") or []))
        groups.extend(str(g) for g in (getattr(self.settings, "default_log_groups", None) or []))
        # Preserve order, drop duplicates.
        return list(dict.fromkeys(g for g in groups if g))

    def _build_query(self, record, query: SourceQuery) -> tuple[str, str, float]:
        """Return ``(insights_query, scope_label, precision)``.

        Precision doubles as the evidence score, so weakly-scoped log evidence
        automatically carries less weight in the verdict than an exact
        correlation-id match.
        """
        limit = self.settings.max_events
        extra = f"\n| filter {self.settings.extra_filter}" if self.settings.extra_filter else ""
        base = "fields @timestamp, @logStream, @message"

        correlation = record.correlation_ids[0] if record.correlation_ids else ""
        if correlation:
            literal = escape_insights_literal(correlation)
            return (
                f'{base}\n| filter @message like "{literal}"{extra}'
                f"\n| sort @timestamp asc\n| limit {limit}",
                f"correlation id {correlation}",
                0.95,
            )

        path = ""
        for call in record.api_calls:
            path = call.path or call.url
            if path:
                break
        if path:
            literal = escape_insights_literal(path.split("?")[0])
            return (
                f'{base}\n| filter @message like "{literal}"{extra}'
                f"\n| sort @timestamp asc\n| limit {limit}",
                f"route {path}",
                0.6,
            )

        return (
            f"{base}\n| filter @message like /(?i)(error|exception|fail|fatal|timeout)/{extra}"
            f"\n| sort @timestamp asc\n| limit {limit}",
            "error level within the failure window",
            0.35,
        )

    # -- execution ------------------------------------------------------ #

    def _execute(
        self, log_groups: list[str], insights_query: str, start: datetime, end: datetime
    ) -> list[dict[str, str]]:
        mode = self.settings.mode
        if mode in {"mcp", "auto"}:
            client = self._mcp_client()
            if client is not None:
                try:
                    return self._execute_mcp(client, log_groups, insights_query, start, end)
                except Exception:
                    if mode == "mcp":
                        raise
        return self._execute_boto3(log_groups, insights_query, start, end)

    def _execute_mcp(
        self,
        client: MCPClient,
        log_groups: list[str],
        insights_query: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, str]]:
        tools = client.list_tools()
        tool = next((t for t in _MCP_QUERY_TOOLS if t in tools), None)
        if tool is None:
            raise RuntimeError(
                f"MCP server '{client.spec.name}' exposes no known query tool "
                f"(has: {', '.join(tools[:8])})"
            )
        payload = client.call_tool(
            tool,
            {
                "logGroupNames": log_groups,
                "log_group_names": log_groups,
                "queryString": insights_query,
                "query_string": insights_query,
                "startTime": int(start.timestamp()),
                "start_time": start.isoformat(),
                "endTime": int(end.timestamp()),
                "end_time": end.isoformat(),
                "limit": self.settings.max_events,
                "region": self.settings.region,
            },
        )
        return self._parse_mcp_payload(payload)

    @staticmethod
    def _parse_mcp_payload(payload: str) -> list[dict[str, str]]:
        """MCP servers return JSON when they can and prose when they cannot."""
        text = (payload or "").strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return [{"@message": line} for line in text.splitlines() if line.strip()][:200]

        if isinstance(data, dict):
            for key in ("results", "events", "records", "data", "logs"):
                if isinstance(data.get(key), list):
                    data = data[key]
                    break
            else:
                return [{"@message": json.dumps(data, default=str)}]

        rows: list[dict[str, str]] = []
        for item in data if isinstance(data, list) else []:
            if isinstance(item, dict):
                rows.append({str(k): str(v) for k, v in item.items()})
            elif isinstance(item, list):  # Insights' [{field,value}] shape
                rows.append(
                    {
                        str(f.get("field", "")): str(f.get("value", ""))
                        for f in item
                        if isinstance(f, dict)
                    }
                )
            else:
                rows.append({"@message": str(item)})
        return rows

    def _execute_boto3(
        self, log_groups: list[str], insights_query: str, start: datetime, end: datetime
    ) -> list[dict[str, str]]:
        client = self._boto3_client()
        response = client.start_query(
            logGroupNames=log_groups[:20],  # Insights caps the group count
            startTime=int(start.timestamp()),
            endTime=int(end.timestamp()),
            queryString=insights_query,
            limit=self.settings.max_events,
        )
        query_id = response["queryId"]
        deadline = time.monotonic() + self.settings.query_timeout_s

        while time.monotonic() < deadline:
            result = client.get_query_results(queryId=query_id)
            status = result.get("status")
            if status == "Complete":
                return [
                    {str(f.get("field", "")): str(f.get("value", "")) for f in row}
                    for row in result.get("results", [])
                ]
            if status in {"Failed", "Cancelled", "Timeout"}:
                raise RuntimeError(f"Logs Insights query {status.lower()}")
            time.sleep(1.0)

        try:
            client.stop_query(queryId=query_id)
        except Exception:  # noqa: BLE001 — best-effort cleanup
            pass
        raise TimeoutError(f"Logs Insights query exceeded {self.settings.query_timeout_s}s")

    # -- rendering ------------------------------------------------------ #

    def _render_rows(
        self,
        rows: list[dict[str, str]],
        insights_query: str,
        log_groups: list[str],
        precision: float,
    ) -> str:
        header = [
            f"Log groups: {', '.join(log_groups)}",
            f"Query:\n{insights_query}",
        ]
        if precision < 0.5:
            header.append(
                "NOTE: these entries are correlated by time window only. Treat any "
                "connection to the failure as unproven until a shared identifier confirms it."
            )
        header.append(f"\n{len(rows)} entries:")

        lines = []
        for row in rows:
            timestamp = row.get("@timestamp", "")
            stream = row.get("@logStream", "")
            message = row.get("@message", "") or json.dumps(
                {k: v for k, v in row.items() if not k.startswith("@")}, default=str
            )
            prefix = " ".join(p for p in (timestamp, f"[{stream}]" if stream else "") if p)
            lines.append(f"{prefix} {message}".strip())

        return "\n".join(header) + "\n" + "\n".join(lines)

    def _console_url(self, log_group: str, start: datetime, end: datetime) -> str:
        """A link a human can click to see the same data themselves."""
        from urllib.parse import quote

        region = self.settings.region
        encoded = quote(quote(log_group, safe=""), safe="")
        return (
            f"https://{region}.console.aws.amazon.com/cloudwatch/home?region={region}"
            f"#logsV2:log-groups/log-group/{encoded}"
            f"?start={int(start.timestamp() * 1000)}&end={int(end.timestamp() * 1000)}"
        )
