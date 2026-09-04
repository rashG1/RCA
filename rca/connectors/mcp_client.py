"""Minimal MCP (Model Context Protocol) client.

MCP is how this system talks to tooling it does not own — the AWS Labs
CloudWatch server, an Atlassian server, whatever a client already runs. Speaking
the protocol rather than wrapping each vendor's SDK means a client can point the
system at their existing MCP fleet and get those sources for free.

The client is deliberately small: spawn a stdio server, list its tools, call
one, read the text back. Each call gets its own session, which costs a process
spawn but removes every class of stale-connection bug — and the system makes
single-digit numbers of MCP calls per investigation, so the tradeoff is free.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from dataclasses import dataclass, field
from typing import Any


@dataclass
class MCPServerSpec:
    name: str
    command: str
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    timeout_s: int = 120

    @classmethod
    def from_dict(cls, name: str, data: dict[str, Any]) -> MCPServerSpec:
        return cls(
            name=name,
            command=str(data.get("command", "")),
            args=[str(a) for a in (data.get("args") or [])],
            env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
            timeout_s=int(data.get("timeout_s", 120)),
        )


class MCPUnavailable(RuntimeError):
    pass


class MCPClient:
    def __init__(self, spec: MCPServerSpec) -> None:
        self.spec = spec
        self._tools: list[str] | None = None

    # ------------------------------------------------------------------ #

    def check(self) -> tuple[bool, str]:
        try:
            import mcp  # noqa: F401
        except ImportError:
            return False, "the 'mcp' package is not installed (pip install 'rca-copilot[connectors]')"
        if not self.spec.command:
            return False, "no command configured"
        if not shutil.which(self.spec.command):
            return False, f"'{self.spec.command}' is not on PATH"
        try:
            tools = self.list_tools()
        except Exception as exc:  # noqa: BLE001
            return False, f"server did not start: {exc}"
        return True, f"{len(tools)} tool(s): {', '.join(tools[:6])}"

    def list_tools(self) -> list[str]:
        if self._tools is None:
            self._tools = self._run(self._list_tools())
        return self._tools

    def call_tool(self, tool: str, arguments: dict[str, Any]) -> str:
        return self._run(self._call_tool(tool, arguments))

    # ------------------------------------------------------------------ #

    def _run(self, coroutine):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coroutine)
        # Called from inside a running loop (e.g. the FastAPI server): run the
        # coroutine on its own loop in a worker thread.
        import concurrent.futures

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coroutine).result(timeout=self.spec.timeout_s + 30)

    def _server_params(self):
        try:
            from mcp import StdioServerParameters
        except ImportError as exc:
            raise MCPUnavailable(
                "the 'mcp' package is not installed — pip install 'rca-copilot[connectors]'"
            ) from exc
        environment = dict(os.environ)
        environment.update(self.spec.env)
        return StdioServerParameters(
            command=self.spec.command, args=self.spec.args, env=environment
        )

    async def _list_tools(self) -> list[str]:
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        async with stdio_client(self._server_params()) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.list_tools()
                return [tool.name for tool in result.tools]

    async def _call_tool(self, tool: str, arguments: dict[str, Any]) -> str:
        from mcp import ClientSession
        from mcp.client.stdio import stdio_client

        async with stdio_client(self._server_params()) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await asyncio.wait_for(
                    session.call_tool(tool, arguments), timeout=self.spec.timeout_s
                )
                return _render_content(result)


def _render_content(result: Any) -> str:
    """Flatten an MCP tool result into text."""
    parts: list[str] = []
    for block in getattr(result, "content", None) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(str(text))
            continue
        data = getattr(block, "data", None)
        if data:
            parts.append(f"[{getattr(block, 'mimeType', 'binary')} content omitted]")
    if not parts and getattr(result, "structuredContent", None):
        import json

        parts.append(json.dumps(result.structuredContent, indent=2, default=str))
    return "\n".join(parts)
