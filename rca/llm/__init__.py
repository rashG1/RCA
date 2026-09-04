"""Language model backends.

Three interchangeable providers behind one interface:

``claude_cli``     Claude Code CLI in headless mode. Billed against a Claude
                   Pro/Max *subscription* seat, not the API — this is the path
                   to use if you have Pro and no API credit.
``anthropic``      The Anthropic API with an ``sk-ant-…`` key. Best quality and
                   the only backend with schema-guaranteed JSON output.
``openai_compat``  Any OpenAI-compatible endpoint — Ollama, llama.cpp, vLLM.
                   Fully local, fully free, works with no network at all.

The engine only ever calls :class:`LLMGateway`, so swapping backends is a
one-line config change.
"""

from .base import LLMProvider, LLMResponse, extract_json, require_json
from .cache import CompletionCache
from .gateway import LLMGateway
from .registry import available_providers, build_all, build_provider

__all__ = [
    "LLMProvider",
    "LLMResponse",
    "LLMGateway",
    "CompletionCache",
    "extract_json",
    "require_json",
    "build_provider",
    "build_all",
    "available_providers",
]
