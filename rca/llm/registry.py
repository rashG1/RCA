"""Provider construction and discovery.

Adding a backend means writing one class and adding one line here. Nothing else
in the codebase needs to know it exists.
"""

from __future__ import annotations

from ..core.config import Config
from ..core.errors import ConfigError
from .anthropic_api import AnthropicProvider
from .base import LLMProvider
from .claude_cli import ClaudeCLIProvider
from .openai_compat import OpenAICompatProvider

PROVIDERS = {
    "claude_cli": "Claude Code CLI — uses a Claude Pro/Max subscription seat",
    "anthropic": "Anthropic API — requires an sk-ant-… key with credit",
    "openai_compat": "Any OpenAI-compatible endpoint — Ollama, vLLM, llama.cpp",
}


def available_providers() -> dict[str, str]:
    return dict(PROVIDERS)


def build_provider(config: Config) -> LLMProvider:
    llm = config.llm
    name = (llm.provider or "").strip().lower()

    if name == "claude_cli":
        cwd = llm.claude_cli.cwd or str(config.code_root)
        return ClaudeCLIProvider(
            model=llm.model,
            max_output_tokens=llm.max_output_tokens,
            binary=llm.claude_cli.binary,
            timeout_s=llm.claude_cli.timeout_s,
            extra_args=llm.claude_cli.extra_args,
            cwd=cwd,
        )

    if name == "anthropic":
        return AnthropicProvider(
            model=llm.model,
            max_output_tokens=llm.max_output_tokens,
            api_key_env=llm.anthropic.api_key_env,
            base_url=llm.anthropic.base_url,
            effort=llm.effort,
        )

    if name == "openai_compat":
        return OpenAICompatProvider(
            model=llm.model,
            max_output_tokens=llm.max_output_tokens,
            base_url=llm.openai_compat.base_url,
            api_key_env=llm.openai_compat.api_key_env,
        )

    raise ConfigError(
        f"Unknown llm.provider '{llm.provider}'.",
        hint="Choose one of: " + ", ".join(PROVIDERS),
    )


def build_all(config: Config) -> dict[str, LLMProvider]:
    """One instance of every provider, for ``rca doctor``."""
    out: dict[str, LLMProvider] = {}
    for name in PROVIDERS:
        probe = config.model_copy(deep=True)
        probe.llm.provider = name
        try:
            out[name] = build_provider(probe)
        except ConfigError:
            continue
    return out
