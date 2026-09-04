# Architecture

How RCA Copilot is put together, and why each part is shaped the way it is.
[README.md](README.md) covers what it does; this covers how, and is aimed at
someone who has to change it.

---

## The central problem

A failed regression run gives you a symptom and hides the cause. Everything that
would explain it lives somewhere else — the specification that says what should
have happened, the server logs that hold the real exception, the API contract
that says whether the response was even legal, the test's own source, and the
history of whether this has been failing for a month.

A naive automation says "here is an error, here is the codebase, explain it".
That fails for a reason worth stating precisely: **it treats retrieval as
someone else's problem.** The model gets one source, no way to know which of
five thousand log groups is relevant, and no way to tell a genuine regression
from a test that has been flaky since March.

So the interesting engineering is not the reasoning step. It is deciding *what
to put in front of the reasoning step*, and doing it cheaply enough to run on
every nightly failure.

---

## Pipeline

```
                    ┌──────────────┐
   failures  ──────▶│    ingest    │  Playwright JSON · JUnit XML · CSV/XLSX
                    └──────┬───────┘  → one normalised FailureRecord shape
                           │
                    ┌──────▼───────┐
                    │   cluster    │  normalise-then-hash fingerprinting
                    └──────┬───────┘  240 failures → 6 distinct problems
                           │
                    ┌──────▼───────┐
                    │    triage    │  YAML rules first (free, instant, auditable)
                    └──────┬───────┘  model classifies only the residue, batched
                           │
                    ┌──────▼───────┐
                    │     plan     │  category → which sources, and what to ask
                    └──────┬───────┘  printable and vetoable before it executes
                           │
                    ┌──────▼───────┐
                    │    gather    │  ordered groups, parallel within a group
                    └──────┬───────┘  failures become recorded gaps, not crashes
                           │
                    ┌──────▼───────┐
                    │   analyse    │  bounded loop: read → request ONE more
                    └──────┬───────┘  thing → repeat → conclude
                           │
                    ┌──────▼───────┐
                    │    report    │  Markdown · HTML · JSON, every claim cited
                    └──────────────┘
```

Each stage is a separate object with its own tests.
[`engine/pipeline.py`](rca/engine/pipeline.py) is the only place that knows the
order, and it can stop cleanly after any stage — which is what makes
`plan_only` possible.

---

## Why clustering comes before everything expensive

This is the decision that makes the economics work.

A regression run that reports 240 red tests is almost never 240 problems. It is
usually five or six, each knocking out a swathe of tests. Fingerprinting runs
first so the expensive stages run **once per distinct problem**.

The technique is normalise-then-hash. Strip everything variable from the error
text and hash what is left:

```
Timed out waiting for deal DL-8f2a41 …  legs=SETTLED,PENDING_SETTLEMENT
Timed out waiting for deal DL-77bd09 …  legs=SETTLED,CONFIRMED
Timed out waiting for deal DL-2c19ee …  legs=SETTLED,PENDING,PENDING
        │
        ▼  normalise
Timed out waiting for deal <ID> … legs=<STATES>      ← one fingerprint
```

Three normalisers do most of the work, and each encodes a judgement about what
is *data* rather than *structure*:

| Normaliser | Rationale |
|---|---|
| Any token mixing letters and digits → `<ID>` | `DL-8f2a41`, `e2e-91ab…`, `GB00B03MLX29` are record identifiers. This is what collapses "the same failure on a different record". |
| A comma-separated run of enum-like tokens → `<STATES>` | Observed leg states are a snapshot of an async process. A *single* state name is left alone, because `to reach SETTLED` genuinely identifies the failure. |
| UUIDs, timestamps, URLs, paths, numbers | Standard variability. |

Two things deliberately **split** fingerprints that would otherwise merge: the
observed HTTP status (a 401 and a 503 on the same call are unrelated problems)
and the first project-owned stack frame (identical assertion text raised from
different code is two bugs). Library frames are skipped, since they vary for
irrelevant reasons.

Under-merging is much cheaper than over-merging — an extra cluster costs one
investigation, whereas a wrong merge produces a confidently wrong answer about
two different bugs. The normalisers are tuned accordingly.

---

## Why the taxonomy is YAML

[`config/taxonomy.yaml`](config/taxonomy.yaml) is the system's brain, and it is
configuration rather than code so that adapting to a different stack is an
editing job.

Each category declares four things:

```yaml
- id: http_server_error
  priority: 90                    # among matching rules, priority decides
  confidence: 0.93                # ≥ rule_confidence_floor ⇒ no model call at all
  fault_bias: product_defect      # prior on who owns the fix
  match: { any: [...], status_codes: [500, 502, 503] }
  focus: |
    A backend component failed, so the cause is server-side and the test is a
    witness rather than a suspect. …
  route:
    - { source: api_catalog, query: "$method $endpoint", required: true }
    - { source: cloudwatch,  query: "$correlation_id",   required: true }
```

`focus` is the highest-leverage field in the whole system. It is the specific
question the investigation must answer, and it is what stops the analysis
drifting into generalities. "Timeout" and "assertion mismatch" need genuinely
different investigations, and this is where that difference is written down.

**Priority decides, score breaks ties.** This is subtle and was a real bug
during development. A generic rule can accumulate more regex hits than a
specific one — `Request failed with status code 401` matches two of the generic
4xx patterns and only one auth pattern — so scoring alone hands the failure to
the generic rule and routes the investigation to the wrong sources. Priority is
authored deliberately; it wins outright. Score still travels onward as the
confidence, so a weak match stays visibly weak.

Overlaps are resolved by narrowing patterns, not by nudging priorities. Two
examples that shipped: `element is not attached to the DOM` belongs to
`race_condition`, not `locator_failure`, so "attached" was removed from the
locator patterns; and a test asserting `Expected: 403` is an assertion mismatch
rather than an auth failure, so `auth_failure` excludes a 4xx in the *Expected*
position.

---

## Retrieval: one source gets RAG, six do not

The most consequential design decision in the project, and the one most likely
to be questioned, so the reasoning is spelled out.

| Source | Strategy | Why not the other way |
|---|---|---|
| **Product specs** | Hybrid BM25 + local vectors, fused with RRF | Specs are prose. A failure saying "expected settlement to be finalised" must find a clause saying "a split deal reaches terminal state only after both legs acknowledge". Lexical search alone misses it. |
| **E2E scenarios** | Exact lookup by spec path + test title | The failure already names its file and test. Embedding test code only introduces a chance of returning the wrong test. |
| **API catalog** | Path-template matching | `POST /deals/8f2a/split` resolves deterministically. When an exact answer exists, probabilistic retrieval is strictly worse. |
| **CloudWatch** | Correlation id → route+window → error+window | An id match returns the six lines that matter. Similarity search over logs returns noise that looks like signal. |
| **Confluence** | Targeted CQL by space, label, recency | The useful page is found by metadata. An index of a wiki is stale the day you build it. |
| **Codebase** | ripgrep over the live tree + stack-frame reads | Identifiers are exact tokens. `setSystemState` and `getSystemState` are neighbours in embedding space and opposites in meaning. An index also goes stale on every merge. |
| **History** | SQLite lookup by fingerprint | It is a primary key lookup. |

**RAG is the right tool for prose and the wrong tool for identifiers.** Six of
seven sources address their content exactly, because their content has
addresses.

### The hybrid store

[`knowledge/store.py`](rca/knowledge/store.py) runs both legs and fuses them
with Reciprocal Rank Fusion. RRF rather than score normalisation because BM25
scores and cosine similarities are not on comparable scales — rank position is
the only thing the two legs genuinely agree on.

Tokenisation splits camelCase and snake_case, so `setSystemState` indexes as
`setsystemstate`, `set`, `system`, `state`, and matches both an exact identifier
and a prose paraphrase.

Embeddings are fastembed: ONNX on CPU, downloaded once, never sending text
anywhere. That matters twice — it is free, and indexing a client's internal
specifications does not ship them to a third-party embedding service. When
fastembed is absent the store degrades to keyword-only and says so.

---

## Route → component → logs

The hardest practical question in automated RCA is *a test failed, so whose logs
do I read?* Guessing from a URL is how these systems waste their budget.

```
POST /api/v1/deals/8f2a-…/split
  │
  ├─ OpenAPI templates          → POST /api/v1/deals/{dealId}/split
  │                               operationId: splitDeal
  │                               documented: 200, 403, 409, 422
  │
  └─ config/component_map.yaml  → imperium-trading
                                  /aws/ecs/imperium-trading
                                  services/trading/**
```

Resolution is layered, strongest signal first, and each step down **lowers the
recorded confidence** so a reader can tell a certain attribution from a guess:

1. `x-service` declared on the operation — 0.97
2. exact `operationId` match — 0.95
3. route pattern match — 0.90
4. OpenAPI tag overlap — 0.70
5. keyword overlap — 0.45, explicitly labelled a weak signal

Two things fall out for free. CloudWatch receives an exact log group instead of
a search. And because the contract declares its legal responses, a `500` from an
endpoint documented to return only `200/403/409/422` is a **contract violation**
— a product defect established with no reasoning at all.

This is why [`ApiCatalogConnector`](rca/connectors/api_catalog.py) has
`order = 10` and [`CloudWatchConnector`](rca/connectors/cloudwatch.py) has
`order = 60`. The collector runs connectors in ascending order and everything
sharing an order concurrently, so the handoff is guaranteed while specs,
scenarios and Confluence still fetch in parallel. It is the only coupling
between connectors, and it travels through `CollectionContext.shared`.

---

## The investigation loop

```
gather planned evidence
  → model reads it
    → model either requests ONE more thing, or concludes
      → repeat, to a hard iteration ceiling
```

One action per turn rather than a fan-out. That constraint buys three things:
each decision is traceable ("it asked for the settlement worker's logs *because*
the contract said 500 was not documented"), context stays bounded, and the
ceiling means something — eight iterations is eight decisions, not eight
fan-outs of unknown width.

The loop **always** terminates with a verdict. Budget exhaustion, a provider
outage, or unparseable output all produce a low-confidence verdict naming what
was missing, with the collected evidence still attached. Partial results are a
first-class outcome, not an error path.

### The toolbelt is a closed set

[`engine/toolbelt.py`](rca/engine/toolbelt.py) exposes six actions with
validated arguments: `search_specs`, `search_code`, `read_file`,
`read_scenario`, `query_logs`, `search_confluence`. The model never gets to run
a command or name a shell.

`read_file` resolves paths strictly against the configured roots. Prompt
injection in a log line must not become an arbitrary file read, and
[`tests/test_safety.py`](tests/test_safety.py) pins that with traversal attempts.

Actions whose data source is unavailable are not offered at all, so the model is
never invited to ask for something that cannot be delivered. Bad arguments come
back as an error string the model can read and correct — a wrong guess costs one
iteration, not the investigation.

One bug found during development is worth recording, because the fix generalises:
the codebase connector was re-deriving its own search terms and discarding the
ones the model asked for. When the investigator has formed a hypothesis and names
the symbols that would confirm it, substituting keywords scraped from the error
text answers a question nobody asked. Explicit terms now win. And when a scoped
search misses, the connector lists the owning component's source tree with symbol
names — the guessed symbols were wrong, but the component was not, so the next
pass can name something real instead of guessing again.

---

## Trust

An analysis nobody believes is worthless, so several mechanisms exist purely to
make the output checkable.

**Citations are verified.** Every claim references an evidence id.
[`Investigator._build_verdict`](rca/engine/investigator.py) strips citations
pointing at evidence that was never collected and caps confidence at 0.5 when it
finds any. A fabricated citation is worse than none, because it looks checkable.

**Gaps are visible.** A source that is unconfigured, down, or empty produces a
recorded gap that reaches the report. A conclusion drawn without server logs is
labelled as one.

**Confidence is banded.** *Confirmed / likely / possible / speculative.* A reader
can act on "likely"; nobody can act on the difference between 0.62 and 0.67.

**A human ruling outranks the model.** `rca feedback <fingerprint> "known flake"`
is surfaced ahead of the model's own reasoning on every future run, and the
prompt instructs deference. This is what stops the system re-litigating a
question the team already settled.

---

## Safety and cost

**Redaction before egress** ([`core/redaction.py`](rca/core/redaction.py)).
Everything collected is scrubbed before reaching a model, a cache file, or a
report. Placeholders are stable per run — the same secret always maps to the
same token — so the model can still reason that "the same credential appeared in
both requests" without ever seeing it. On by default; disabling it is a logged
decision shown in the run header.

**Hard budgets** ([`core/budget.py`](rca/core/budget.py)). Cost, call count and
wall clock all have ceilings, checked before every model call. Hitting one ends
the run cleanly with partial results and a note about what was skipped.
Subscription backends set `metered = False`, so the budget shows
`$0.00 (subscription)` rather than a misleading estimate — there, the call
ceiling is what protects your usage window.

**Completion caching** ([`llm/cache.py`](rca/llm/cache.py)) on the exact
(provider, model, system, prompt, schema) tuple. Re-running the same sheet while
tuning a taxonomy rule is effectively free.

---

## Model backends

Three providers behind one interface. The engine only ever calls
[`LLMGateway`](rca/llm/gateway.py), which owns redaction, cache lookup, budget
accounting, progress events, and one corrective retry on unparseable JSON.
Providers stay dumb transports.

| Provider | Auth | `enforces_schema` | `metered` |
|---|---|---|---|
| `claude_cli` | Claude Pro/Max subscription via `claude login` | ✗ | ✗ |
| `anthropic` | `ANTHROPIC_API_KEY` | ✓ | ✓ |
| `openai_compat` | none, or a local gateway key | ✗ | ✗ |

`enforces_schema` is the one place the difference leaks into the engine.
Backends that can guarantee schema-valid JSON get it; the rest are asked
politely and parsed leniently, with a single corrective retry. That one flag is
why a local 8B model and Claude Opus can run the same pipeline.

A note on the first row, since it is the common case: **a Claude Pro subscription
is not an API key.** There is no `sk-ant-…` behind it. What Pro includes is a
Claude Code seat, and Claude Code has a headless mode — so
[`claude_cli.py`](rca/llm/claude_cli.py) shells out to
`claude -p --output-format json`, feature-detecting flags against `--help`
because they vary across CLI versions.

---

## Extension points

| To add | Do this |
|---|---|
| A failure format | Subclass `FailureLoader`, add to `LOADER_CLASSES`. Detection is by content, so ordering matters: content-sniffing loaders before generic ones. |
| A data source | Subclass `Connector`, set `source` and `order`, add to `CONNECTOR_CLASSES`. Lower `order` runs earlier; use that if it produces input for another source. |
| A model backend | Subclass `LLMProvider`, add one line to `llm/registry.py`. |
| An error category | Edit `config/taxonomy.yaml`. No code. |
| A follow-up action | Add to `ACTIONS` and `_ACTION_SOURCE` in `engine/toolbelt.py`, implement `_do_<name>`. |
| Report styling | Drop a same-named template into `config/templates/`; it shadows the built-in. |
| Prompt wording | Drop a same-named `.md` into `config/prompts/`. |

Connectors must obey three rules: never raise into the pipeline (a dead source
is a gap), never leak (return through `self._evidence`, which redacts), and
always cite (every evidence item carries a URI a human can open).

---

## Interfaces

The pipeline never prints. It emits events on an
[`EventBus`](rca/core/events.py), and a listener decides how to render them —
Rich progress in the terminal, server-sent events in the browser console, plain
lines in CI. That separation is what lets one engine drive three front ends, and
why the terminal can stay honest about what is happening instead of freezing on
a spinner.

`rca plan` exists for the same reason: it prints exactly what the system intends
to read, for every failure, and makes no model calls. Understanding the tool
should not cost anything.

---

## Testing

75 tests, all covering the deterministic core — fingerprinting, taxonomy
matching, route resolution, ingestion, redaction, path containment, budgets, and
JSON recovery. None of them call a model, so the suite runs in under a second
and is safe in CI.

The reasoning step is not unit tested, which is deliberate: asserting on model
prose produces tests that fail when nothing is broken. What *is* tested is
everything the reasoning depends on, plus the machinery that constrains it —
that citations are verified, that budgets stop the loop, that a path outside the
project is refused.
