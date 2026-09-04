"""The single door every model call goes through.

The gateway is where cross-cutting policy lives, so no caller has to remember
it: redaction on the way out, cache lookup, budget accounting, progress events,
and one bounded retry when a model returns unparseable JSON. Providers stay
dumb transports; this is the part that makes them safe to use.
"""

from __future__ import annotations

from typing import Any

from ..core.budget import Budget
from ..core.errors import ProviderError
from ..core.events import EventBus, Stage
from ..core.redaction import NULL_REDACTOR, Redactor
from .base import LLMProvider, LLMResponse, extract_json
from .cache import CompletionCache


class LLMGateway:
    def __init__(
        self,
        provider: LLMProvider,
        budget: Budget,
        *,
        cache: CompletionCache | None = None,
        redactor: Redactor | None = None,
        bus: EventBus | None = None,
    ) -> None:
        self.provider = provider
        self.budget = budget
        self.cache = cache
        self.redactor = redactor or NULL_REDACTOR
        self.bus = bus or EventBus()
        self.budget.metered = provider.metered

    @property
    def model(self) -> str:
        return self.provider.model

    def describe(self) -> str:
        return self.provider.describe()

    # ------------------------------------------------------------------ #

    def complete(
        self,
        system: str,
        prompt: str,
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
        label: str = "model call",
        stage: Stage = Stage.INVESTIGATE,
    ) -> LLMResponse:
        self.budget.check()

        system = self.redactor.scrub(system)
        prompt = self.redactor.scrub(prompt)

        key = ""
        if self.cache is not None:
            key = CompletionCache.key(self.provider.name, self.provider.model, system, prompt, schema)
            hit = self.cache.get(key)
            if hit is not None:
                self.bus.info(stage, f"{label} — cache hit", cached=True)
                return hit

        self.bus.info(stage, f"{label} — asking {self.provider.describe()}")
        response = self.provider.complete(system, prompt, schema=schema, max_tokens=max_tokens)

        cost = self.budget.charge(self.provider.model, response.input_tokens, response.output_tokens)
        self.bus.info(
            stage,
            f"{label} — done ({response.output_tokens or '?'} out tokens"
            + (f", ${cost:.4f}" if self.budget.metered and cost else "")
            + ")",
            tokens_in=response.input_tokens,
            tokens_out=response.output_tokens,
            cost_usd=cost,
        )

        if self.cache is not None and key:
            self.cache.put(key, self.provider.name, response)
        return response

    def complete_json(
        self,
        system: str,
        prompt: str,
        schema: dict[str, Any],
        *,
        label: str = "structured call",
        stage: Stage = Stage.INVESTIGATE,
        default: Any = None,
    ) -> Any:
        """Ask for JSON and get JSON back, or ``default``.

        Backends that enforce schemas answer on the first try. For the ones that
        do not, a single corrective retry recovers nearly every failure — the
        common case is a model wrapping valid JSON in an apology. Beyond that we
        return the default rather than burning budget in a reprompt loop.
        """
        response = self.complete(system, prompt, schema=schema, label=label, stage=stage)
        parsed = extract_json(response.text)
        if parsed is not None:
            return parsed

        if self.provider.enforces_schema or self.budget.exhausted:
            self.bus.warn(stage, f"{label} — no parseable JSON in the response")
            return default

        self.bus.warn(stage, f"{label} — unparseable JSON, retrying once")
        retry_prompt = (
            prompt
            + "\n\nYour previous reply was not valid JSON. Reply with the JSON "
            "object only — start at '{' and end at '}'. No other text."
        )
        try:
            retry = self.complete(
                system, retry_prompt, schema=schema, label=f"{label} (retry)", stage=stage
            )
        except ProviderError:
            return default
        parsed = extract_json(retry.text)
        if parsed is None:
            self.bus.warn(stage, f"{label} — retry also failed; continuing without it")
        return parsed if parsed is not None else default
