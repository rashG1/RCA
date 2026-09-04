"""Claude via the Claude Code CLI, in headless mode.

This is the backend to use with a **Claude Pro or Max subscription**. A Pro plan
is not an API key — there is no ``sk-ant-…`` behind it and the Anthropic API
will reject your login credentials. What Pro *does* include is a Claude Code
seat, and Claude Code has a non-interactive mode:

    claude -p --output-format json --model claude-opus-5   < prompt.txt

Calls made this way draw on the subscription's usage allowance instead of a
metered API balance, so :attr:`metered` is False and the budget reports $0.00.
The limit that actually bites is the plan's rolling usage window, which is why
the call ceiling in ``budget.max_llm_calls`` matters more here than the dollar
ceiling.

Requirements: the ``claude`` CLI on PATH and a completed ``claude login``.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..core.errors import ProviderError
from .base import LLMProvider, LLMResponse, schema_instruction


@lru_cache(maxsize=8)
def _cli_help(binary: str) -> str:
    """Cached ``--help`` text, used to feature-detect flags across CLI versions."""
    try:
        result = subprocess.run(
            [binary, "--help"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        return (result.stdout or "") + (result.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return ""


class ClaudeCLIProvider(LLMProvider):
    name = "claude_cli"
    #: The CLI returns free-form text; JSON is requested in the prompt, not enforced.
    enforces_schema = False
    #: Subscription-backed: no per-token bill.
    metered = False

    def __init__(
        self,
        model: str = "claude-opus-5",
        max_output_tokens: int = 16000,
        binary: str = "claude",
        timeout_s: int = 900,
        extra_args: list[str] | None = None,
        cwd: str | Path | None = None,
    ) -> None:
        super().__init__(model, max_output_tokens)
        self.binary = binary
        self.timeout_s = timeout_s
        self.extra_args = list(extra_args or [])
        self.cwd = Path(cwd) if cwd else None

    # ---------------------------------------------------------------- #

    def _supports(self, flag: str) -> bool:
        return flag in _cli_help(self.binary)

    def _build_command(self, system: str) -> list[str]:
        cmd = [self.binary, "-p", "--output-format", "json"]
        if self.model:
            cmd += ["--model", self.model]
        # System prompt handling differs across CLI versions; feature-detect and
        # fall back to prepending it to the user prompt.
        if system and self._supports("--append-system-prompt"):
            cmd += ["--append-system-prompt", system]
        cmd += self.extra_args
        return cmd

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        if not shutil.which(self.binary):
            raise ProviderError(
                f"The '{self.binary}' CLI is not on PATH.",
                hint="Install Claude Code, run `claude login`, then retry. "
                "Or switch to `llm.provider: anthropic` with an API key.",
            )

        command = self._build_command(system)
        body = prompt
        if schema:
            body += schema_instruction(schema)
        if system and "--append-system-prompt" not in command:
            body = f"{system}\n\n---\n\n{body}"

        try:
            result = subprocess.run(
                command,
                input=body,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout_s,
                cwd=str(self.cwd) if self.cwd else None,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ProviderError(
                f"The Claude CLI did not return within {self.timeout_s}s.",
                hint="Raise llm.claude_cli.timeout_s, or lower budget.max_tool_iterations.",
            ) from exc
        except OSError as exc:
            raise ProviderError(f"Could not run the Claude CLI: {exc}") from exc

        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "").strip()[:600]
            raise ProviderError(
                f"Claude CLI exited with code {result.returncode}: {detail}",
                hint="Run `claude login` to check your session is still valid.",
            )

        return self._parse(result.stdout)

    def _parse(self, stdout: str) -> LLMResponse:
        """Read the CLI's JSON envelope, degrading to raw text if it changes shape."""
        stdout = (stdout or "").strip()
        if not stdout:
            raise ProviderError("The Claude CLI returned no output.")

        try:
            payload = json.loads(stdout)
        except json.JSONDecodeError:
            # --output-format json unavailable or the CLI printed plain text.
            return LLMResponse(text=stdout, model=self.model)

        if isinstance(payload, list):  # stream-json: take the terminal result
            payload = next(
                (item for item in reversed(payload) if isinstance(item, dict) and "result" in item),
                payload[-1] if payload else {},
            )
        if not isinstance(payload, dict):
            return LLMResponse(text=stdout, model=self.model)

        if payload.get("is_error"):
            raise ProviderError(f"Claude CLI reported an error: {payload.get('result', '')[:400]}")

        text = payload.get("result") or payload.get("text") or payload.get("content") or ""
        if isinstance(text, list):  # content-block array
            text = "".join(
                block.get("text", "") for block in text if isinstance(block, dict)
            )

        usage = payload.get("usage") or {}
        # The CLI reports cached prefix tokens separately from fresh input. All
        # three were read by the model, so all three count towards the input
        # figure the budget and the report show.
        input_tokens = sum(
            int(usage.get(key) or 0)
            for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        )
        return LLMResponse(
            text=str(text),
            model=payload.get("model") or self.model,
            input_tokens=input_tokens,
            output_tokens=int(usage.get("output_tokens") or 0),
            stop_reason=str(payload.get("subtype") or payload.get("stop_reason") or ""),
            raw=payload,
        )

    def health(self) -> tuple[bool, str]:
        path = shutil.which(self.binary)
        if not path:
            return False, f"'{self.binary}' not found on PATH — install Claude Code"
        try:
            result = subprocess.run(
                [self.binary, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            version = (result.stdout or result.stderr or "").strip().splitlines()[:1]
            return True, f"{path} ({version[0] if version else 'version unknown'})"
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"found at {path} but could not run it: {exc}"
