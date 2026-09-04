"""Claude via the Anthropic API.

Use this backend when you have an ``sk-ant-…`` key with credit on it. It is the
only backend that can *guarantee* schema-valid JSON (via ``output_config.format``),
which removes a whole class of parse failures from the triage and verdict steps.

If you only have a Claude Pro subscription, use the ``claude_cli`` backend
instead — a Pro login is not an API credential.
"""

from __future__ import annotations

import os
from typing import Any

from ..core.errors import ProviderError
from .base import LLMProvider, LLMResponse

#: Models that accept `output_config.effort` and adaptive thinking.
_ADAPTIVE_MODELS = ("claude-fable-5", "claude-opus-5", "claude-opus-4-8", "claude-sonnet-5")


class AnthropicProvider(LLMProvider):
    name = "anthropic"
    enforces_schema = True
    metered = True

    def __init__(
        self,
        model: str = "claude-opus-5",
        max_output_tokens: int = 16000,
        api_key_env: str = "ANTHROPIC_API_KEY",
        base_url: str = "",
        effort: str = "high",
    ) -> None:
        super().__init__(model, max_output_tokens)
        self.api_key_env = api_key_env
        self.base_url = base_url
        self.effort = effort
        self._client: Any = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        try:
            import anthropic
        except ImportError as exc:
            raise ProviderError(
                "The 'anthropic' package is not installed.",
                hint="pip install 'rca-copilot[anthropic]'",
            ) from exc

        kwargs: dict[str, Any] = {}
        key = os.environ.get(self.api_key_env)
        if key:
            kwargs["api_key"] = key
        if self.base_url:
            kwargs["base_url"] = self.base_url
        # With no key set, the SDK still resolves an `ant auth login` profile,
        # so a bare client is the right fallback rather than an error.
        self._client = anthropic.Anthropic(**kwargs)
        return self._client

    def _output_config(self, schema: dict[str, Any] | None) -> dict[str, Any] | None:
        config: dict[str, Any] = {}
        if self.model.startswith(_ADAPTIVE_MODELS) and self.effort:
            config["effort"] = self.effort
        if schema:
            config["format"] = {"type": "json_schema", "schema": schema}
        return config or None

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        import anthropic

        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens or self.max_output_tokens,
            "messages": [{"role": "user", "content": prompt}],
        }
        if system:
            # Cached: the system prompt is stable across every call in a run,
            # so this is the cheapest possible large prefix.
            kwargs["system"] = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]
        output_config = self._output_config(schema)
        if output_config:
            kwargs["output_config"] = output_config
        if self.model.startswith(_ADAPTIVE_MODELS):
            kwargs["thinking"] = {"type": "adaptive"}

        try:
            message = client.messages.create(**kwargs)
        except anthropic.AuthenticationError as exc:
            raise ProviderError(
                f"Anthropic rejected the credentials in ${self.api_key_env}.",
                hint="A Claude Pro subscription is not an API key — switch to "
                "`llm.provider: claude_cli` to use your subscription instead.",
            ) from exc
        except anthropic.RateLimitError as exc:
            raise ProviderError("Anthropic rate limit hit.", hint="Retry shortly, or lower budget.max_llm_calls.") from exc
        except anthropic.APIStatusError as exc:
            raise ProviderError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise ProviderError(f"Could not reach the Anthropic API: {exc}") from exc

        if message.stop_reason == "refusal":
            detail = getattr(message, "stop_details", None)
            raise ProviderError(
                "Claude declined this request"
                + (f" ({detail.category})" if detail and getattr(detail, "category", None) else "")
                + ". The evidence may contain content the safety system flagged.",
                hint="Enable redaction (it is on by default) or narrow the evidence window.",
            )

        text = "".join(block.text for block in message.content if block.type == "text")
        return LLMResponse(
            text=text,
            model=message.model,
            input_tokens=message.usage.input_tokens,
            output_tokens=message.usage.output_tokens,
            stop_reason=str(message.stop_reason or ""),
        )

    def health(self) -> tuple[bool, str]:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "the 'anthropic' package is not installed"
        if not os.environ.get(self.api_key_env):
            return False, f"${self.api_key_env} is not set"
        try:
            self._get_client().models.retrieve(self.model)
            return True, f"API reachable, {self.model} available"
        except Exception as exc:  # noqa: BLE001 — health checks report, never raise
            return False, f"{type(exc).__name__}: {exc}"
