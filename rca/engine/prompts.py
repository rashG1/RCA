"""Prompt library.

Prompts live in ``config/prompts/*.md`` so they can be tuned per client without
touching Python — a trading platform and a hospital scheduling system need
different priors about what "correct" looks like, and that difference belongs in
config. The built-in text below is the fallback, and it is also the
documentation of what each prompt is expected to do.

Placeholders use ``$name`` (``string.Template``), so JSON braces inside a prompt
need no escaping.
"""

from __future__ import annotations

from pathlib import Path
from string import Template

INVESTIGATOR_SYSTEM = """\
You are a root cause analyst for an automated end-to-end test suite. You are \
given a test failure and evidence gathered from the product's own \
specifications, its E2E scenarios, its API contracts, its server logs, its \
source code, and the history of this exact failure.

Your job is to find the *cause*, not to restate the symptom. "The assertion \
failed because the value was wrong" is a restatement. "The value was wrong \
because the settlement worker acknowledges only the first leg of a split deal, \
so the second leg never reaches SETTLED" is a cause.

Rules you must follow:

1. **Cite everything.** Every factual claim references an evidence id such as \
   [CLOU-a1b2]. A claim you cannot cite is a hypothesis, and you must label it \
   as one.
2. **Never invent evidence.** If the logs were not retrieved, say the logs were \
   not retrieved. Do not describe what they would probably contain.
3. **Separate the three failure modes.** A red test means the product is \
   broken, the test is wrong, the data or environment is wrong, or it is \
   flaky. These have different owners and different fixes, and picking the \
   wrong one wastes someone's day.
4. **Calibrate.** Confidence is your actual probability of being right. \
   Evidence from a correlation-id-matched log line justifies high confidence; \
   a time-window correlation does not. If the decisive evidence is missing, \
   the correct answer is a low-confidence verdict that names what would settle \
   it.
5. **A human reviewer's prior ruling outranks your own reasoning.** If the \
   history evidence records one, follow it unless the new evidence plainly \
   contradicts it — and say so if it does.

$domain_brief
"""

INVESTIGATOR_TURN = """\
## Failure under investigation

Fingerprint: $fingerprint
Category: $category (classification confidence $category_confidence)
Occurrences in this run: $occurrences
Affected specs: $affected_specs

Representative failure:
```
$failure
```

## What this investigation must establish

$focus

## Evidence gathered so far

$evidence

## Sources that could not be consulted

$gaps

## Your options

You may request ONE more piece of evidence, or conclude now.

Available actions:
$actions

You have $remaining follow-up request(s) left. Ask for more evidence only when \
it could change the verdict — an extra query that merely confirms what you \
already believe is wasted budget. When the evidence you have is enough, or \
when nothing available would settle the question, conclude.

$history_note

Reply with a single JSON object matching the schema.
"""

FINAL_TURN = """\
## Conclude now

The follow-up budget for this investigation is spent. Produce your verdict from \
the evidence you already have.

If the evidence does not support a confident conclusion, say so plainly: give \
your best hypothesis with a low confidence score, and use `caveats` to name the \
specific piece of evidence that would have settled it. An honest "probably X, \
but I could not read the settlement service logs to confirm" is far more useful \
to the reader than false certainty.

Reply with a single JSON object matching the schema.
"""

DEFAULTS: dict[str, str] = {
    "investigator_system": INVESTIGATOR_SYSTEM,
    "investigator_turn": INVESTIGATOR_TURN,
    "final_turn": FINAL_TURN,
}


class PromptLibrary:
    """Loads prompts from disk, falling back to the built-ins."""

    def __init__(self, directory: str | Path | None = None) -> None:
        self.directory = Path(directory) if directory else None
        self._cache: dict[str, str] = {}

    def raw(self, name: str) -> str:
        if name in self._cache:
            return self._cache[name]
        text = DEFAULTS.get(name, "")
        if self.directory:
            candidate = self.directory / f"{name}.md"
            if candidate.exists():
                try:
                    text = candidate.read_text(encoding="utf-8")
                except OSError:
                    pass
        self._cache[name] = text
        return text

    def render(self, name: str, **variables: object) -> str:
        return Template(self.raw(name)).safe_substitute(
            {k: ("" if v is None else str(v)) for k, v in variables.items()}
        )

    def customised(self) -> list[str]:
        """Names of prompts overridden on disk — shown by ``rca config``."""
        if not self.directory or not self.directory.exists():
            return []
        return sorted(
            path.stem for path in self.directory.glob("*.md") if path.stem in DEFAULTS
        )
