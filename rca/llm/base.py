"""Provider interface and JSON-response handling.

The engine drives every backend through a single call shape: a system prompt, a
user prompt, and an optional JSON schema. Backends that can *enforce* the schema
do so; the rest are asked politely and their output is parsed leniently. That
one decision is why a local 8B model and Claude Opus can run the same pipeline.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..core.errors import ProviderError


@dataclass
class LLMResponse:
    text: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str = ""
    cached: bool = False
    raw: dict[str, Any] = field(default_factory=dict)

    def json(self, default: Any = None) -> Any:
        """Parse the response as JSON, tolerating prose and code fences."""
        parsed = extract_json(self.text)
        return default if parsed is None else parsed


class LLMProvider(ABC):
    """Minimal contract every backend implements."""

    name: str = "base"

    #: True when the backend can guarantee schema-valid JSON rather than merely
    #: being asked for it. The engine relaxes its parsing when this is False.
    enforces_schema: bool = False

    #: True when calls are billed per token. Subscription-backed backends set
    #: this False so the budget shows $0.00 instead of a misleading estimate.
    metered: bool = True

    def __init__(self, model: str, max_output_tokens: int = 16000) -> None:
        self.model = model
        self.max_output_tokens = max_output_tokens

    @abstractmethod
    def complete(
        self,
        system: str,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Single-shot completion. Implementations must raise ProviderError on
        failure rather than returning empty text, so the caller can distinguish
        "the model said nothing" from "the backend is down"."""

    @abstractmethod
    def health(self) -> tuple[bool, str]:
        """(reachable, human-readable status). Used by ``rca doctor``."""

    def describe(self) -> str:
        return f"{self.name} · {self.model}"


# --------------------------------------------------------------------------- #
# Lenient JSON extraction
# --------------------------------------------------------------------------- #

_FENCE = re.compile(r"```(?:json)?\s*(.+?)\s*```", re.DOTALL)


def extract_json(text: str) -> Any | None:
    """Pull a JSON value out of model output.

    Handles the four things models actually do: clean JSON, JSON in a code
    fence, JSON with a sentence in front of it, and JSON with a trailing comma.
    Returns None when nothing parseable is found — callers decide whether that
    is fatal.
    """
    if not text:
        return None

    candidates: list[str] = []
    stripped = text.strip()
    candidates.append(stripped)
    candidates.extend(match.group(1) for match in _FENCE.finditer(text))

    # Widest balanced object/array in the raw text.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])

    for candidate in candidates:
        for attempt in (candidate, _strip_trailing_commas(candidate)):
            try:
                return json.loads(attempt)
            except (json.JSONDecodeError, TypeError):
                continue
    return None


def _strip_trailing_commas(text: str) -> str:
    return re.sub(r",\s*([}\]])", r"\1", text)


def require_json(response: LLMResponse, context: str = "model response") -> Any:
    parsed = extract_json(response.text)
    if parsed is None:
        preview = response.text[:300].replace("\n", " ")
        raise ProviderError(
            f"Expected JSON in the {context} but could not parse one. Got: {preview!r}",
            hint="A smaller local model may need `llm.provider: anthropic` for this step.",
        )
    return parsed


def schema_instruction(schema: dict[str, Any]) -> str:
    """Appended to prompts for backends that cannot enforce a schema."""
    return (
        "\n\nRespond with a single JSON object and nothing else — no prose, no "
        "code fence, no explanation before or after. It must validate against "
        "this JSON Schema:\n"
        + json.dumps(schema, indent=2)
    )
