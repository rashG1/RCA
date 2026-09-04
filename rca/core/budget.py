"""Run budget: cost, calls, and wall clock.

A root cause investigation is open-ended by nature — there is always one more
log query to run. The budget is what makes that safe to automate. Every LLM call
and every tool iteration is charged against a ceiling, and hitting the ceiling
ends the run *cleanly* with partial results, never mid-write.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .errors import BudgetExceeded

#: USD per million tokens (input, output). Used for estimation and display only;
#: the authoritative number is always your provider invoice.
PRICING: dict[str, tuple[float, float]] = {
    "claude-fable-5": (10.00, 50.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4-8": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-4-5": (1.00, 5.00),
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    rate_in, rate_out = PRICING.get(model, (0.0, 0.0))
    return (input_tokens * rate_in + output_tokens * rate_out) / 1_000_000


@dataclass
class Budget:
    max_usd: float = 2.0
    max_llm_calls: int = 40
    max_tool_iterations: int = 8
    max_wall_clock_s: int = 900
    #: Subscription-backed providers (Claude CLI) do not bill per token, so cost
    #: ceilings are informational there and only the call/time ceilings bite.
    metered: bool = True

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    spent_usd: float = 0.0
    started_at: float = field(default_factory=time.monotonic)

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self.started_at

    @property
    def exhausted(self) -> bool:
        return bool(self.reason())

    def reason(self) -> str:
        """Why the budget is spent, or '' if it is not."""
        if self.calls >= self.max_llm_calls:
            return f"reached the {self.max_llm_calls}-call limit"
        if self.metered and self.max_usd > 0 and self.spent_usd >= self.max_usd:
            return f"reached the ${self.max_usd:.2f} spend limit"
        if self.max_wall_clock_s > 0 and self.elapsed_s >= self.max_wall_clock_s:
            return f"reached the {self.max_wall_clock_s}s time limit"
        return ""

    def check(self) -> None:
        """Raise if the budget is already spent. Call before starting work."""
        why = self.reason()
        if why:
            raise BudgetExceeded(f"Investigation stopped: {why}.")

    def charge(self, model: str, input_tokens: int, output_tokens: int) -> float:
        """Record one model call. Returns the incremental cost."""
        self.calls += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        cost = estimate_cost(model, input_tokens, output_tokens) if self.metered else 0.0
        self.spent_usd += cost
        return cost

    def remaining_calls(self) -> int:
        return max(0, self.max_llm_calls - self.calls)

    def summary(self) -> str:
        parts = [f"{self.calls} call{'s' if self.calls != 1 else ''}"]
        if self.input_tokens or self.output_tokens:
            parts.append(f"{self.input_tokens:,} in / {self.output_tokens:,} out tokens")
        parts.append(f"${self.spent_usd:.4f}" if self.metered else "$0.00 (subscription)")
        parts.append(f"{self.elapsed_s:.1f}s")
        return " · ".join(parts)
