# RCA Copilot

**Evidence-driven root cause analysis for end-to-end test failures.**

You hand it the output of a failed regression run. It works out which failures
are actually the same problem, decides which of your systems can explain each
one, reads them, and produces a cited root cause with an owner and a fix — or
tells you honestly what it could not determine and what would have settled it.

```
240 failing tests  →  6 distinct problems  →  6 cited root causes
```

It is built for the loop a QA or platform engineer actually lives in: a nightly
Playwright run goes red, and someone spends the morning cross-referencing the
error sheet against Confluence, CloudWatch, the API docs and the codebase to
work out whether the product broke or the test did.

---

## Does my Claude Pro subscription work as an API key?

**No — and that is not a problem, because there is a supported path.**

A Claude Pro or Max subscription is a *product* subscription: it gives you the
Claude apps and a Claude Code seat. The Anthropic API is a separate, metered
product with its own `sk-ant-…` keys and its own bill. Your Pro login will be
rejected by the API, and there is no way to convert one into the other.

What your subscription *does* include is Claude Code, and Claude Code has a
headless mode. RCA Copilot drives it:

```yaml
llm:
  provider: claude_cli     # ← uses your Pro/Max subscription seat
  model: claude-opus-5
```

Prerequisites: `claude` on your PATH, and `claude login` run once. Calls then
draw on your subscription's usage allowance rather than an API balance, and the
budget line in every report shows `$0.00 (subscription)`.

The tradeoff is real and worth knowing: the CLI cannot *enforce* a JSON schema
the way the API can, so the system asks for JSON and parses leniently, with one
corrective retry. In practice this is reliable with Opus-class models. If you
later get API credit, change one line:

| Backend | Config | Cost | Notes |
|---|---|---|---|
| **Claude CLI** | `provider: claude_cli` | Included in Pro/Max | Needs `claude login`. Best if you have Pro. |
| **Anthropic API** | `provider: anthropic` | Per token | Guaranteed schema-valid JSON. Highest quality. |
| **Local model** | `provider: openai_compat` | Free | Ollama / vLLM / llama.cpp. Fully offline — nothing leaves the machine. |

---

## Quick start

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows;  source .venv/bin/activate elsewhere
pip install -e ".[sheets]"      # add ",rag" for semantic spec search

rca doctor                      # what is reachable, and how to fix what is not
rca plan samples/error_sheet.csv   # see the retrieval plan — costs nothing
rca analyze samples/error_sheet.csv
```

`rca plan` before `rca analyze` is the intended first move, not a debugging
aid. It prints exactly which sources the system would read for each failure and
why, and it makes no model calls at all — so you understand the tool before you
spend anything on it.

To use it on your own project:

```bash
rca init                        # writes config/ and .env.example
# edit config/rca.yaml, config/component_map.yaml
rca index                       # build the spec index
rca analyze path/to/results.json
```

---

## What it reads, and why each source is retrieved the way it is

The retrieval strategy is the core design decision, and it is not "embed
everything".

| Source | How it is retrieved | Why |
|---|---|---|
| **Product / function specs** | **RAG** — hybrid BM25 + local vectors, fused by RRF | Specs are prose. The words in a failure never match the words in the clause that governs it, so semantic recall genuinely pays. |
| **E2E scenarios** | Exact lookup by spec path and test title | The failure already names its file and test. Embedding test code only adds a chance of returning the wrong test. |
| **API catalog** | Route matching against OpenAPI path templates | `POST /deals/8f2a/split` resolves deterministically to `POST /deals/{dealId}/split`. Deterministic beats probabilistic when an exact answer exists. |
| **CloudWatch** | Correlation id, then route + time window | An id match returns the six lines that matter. Similarity search over logs returns noise. |
| **Confluence** | Targeted CQL by space, label and recency | The useful page is found by metadata, not similarity — and an index of a wiki is stale the day you build it. |
| **Codebase** | ripgrep over the live tree, plus stack-frame reads | Identifiers are exact tokens. `setSystemState` and `getSystemState` are neighbours in embedding space and opposites in meaning. |
| **History** | SQLite lookup by fingerprint | Knowing this has failed on eleven separate days changes the conclusion more than any log line. |

Only one of those seven is RAG, and that is deliberate. RAG is the right tool
for prose and the wrong tool for identifiers.

---

## How a run works

```
error sheet / Playwright JSON / JUnit XML
        │
   ┌────▼─────┐   normalise every format into one FailureRecord shape
   │  ingest  │
   └────┬─────┘
        │
   ┌────▼─────┐   normalise-then-hash: 240 failures collapse to 6 fingerprints,
   │ cluster  │   so the expensive work runs 6 times, not 240
   └────┬─────┘
        │
   ┌────▼─────┐   deterministic taxonomy rules first (free, instant, auditable);
   │  triage  │   the model classifies only the residue, in ONE batched call
   └────┬─────┘
        │
   ┌────▼─────┐   the category decides which sources to read and what to ask them
   │   plan   │   → printable and vetoable before anything executes
   └────┬─────┘
        │
   ┌────▼─────┐   ordered + parallel: the API catalog resolves the component
   │  gather  │   BEFORE CloudWatch needs its log groups; the rest run concurrently
   └────┬─────┘
        │
   ┌────▼─────┐   bounded loop: read evidence → request ONE more thing → repeat
   │ analyse  │   up to a hard iteration ceiling, then conclude
   └────┬─────┘
        │
   ┌────▼─────┐   cited verdict + owner + fix, in Markdown, HTML and JSON
   │  report  │
   └──────────┘
```

### The part that makes it work: route → component → logs

The hardest practical question in automated RCA is *a test failed, so whose
logs do I read?* Guessing from a URL is how these systems waste their budget.

```
POST /api/v1/deals/8f2a-…/split        observed in the failing test
  │
  ├─ OpenAPI path templates    →  POST /api/v1/deals/{dealId}/split
  │                               operationId: splitDeal
  │                               documented responses: 200, 403, 409, 422
  │
  └─ config/component_map.yaml →  service:     imperium-trading
                                  log groups:  /aws/ecs/imperium-trading
                                  source:      services/trading/**
```

Two things fall out of this for free. CloudWatch gets an exact log group instead
of a search. And because the contract declares its legal responses, a `500` from
an endpoint documented to return only `200/403/409/422` is a **contract
violation** — a product defect established with no reasoning at all.

---

## Design decisions worth knowing about

**No agent framework.** The orchestration is an explicit, readable pipeline. An
investigation is a bounded loop with one action per turn, not an autonomous
agent — which is why you can read a run's trail and see exactly why it asked for
each thing.

**Every claim cites its evidence.** Citations pointing at evidence that was
never collected are stripped before the report is written, and confidence is
capped when that happens. A fabricated citation is worse than no citation,
because it looks checkable.

**Missing sources become visible gaps.** A connector that is unconfigured, down,
or empty produces a recorded gap that appears in the report. A conclusion
reached without server logs is labelled as one.

**Redaction before egress.** Secrets and PII are scrubbed from every piece of
evidence before it reaches a model, a cache file, or a report — with stable
placeholders, so the model can still reason about "the same token appeared
twice" without ever seeing it.

**Hard budgets.** Cost, call count and wall clock all have ceilings. Hitting one
ends the run cleanly with partial results and a note saying what was skipped —
never mid-write, never silently.

**Confidence as bands, not decimals.** *Confirmed / likely / possible /
speculative*. A reader can act on "likely"; nobody can act on the difference
between 0.62 and 0.67.

**It learns from your team.** `rca feedback <fingerprint> "known flake"` records
a human ruling. Every future run surfaces it ahead of its own reasoning and
defers to it — which is what stops the system re-litigating a question you
already settled.

---

## Configuration

Everything lives in `config/`, and the parts you will actually edit are:

**`config/taxonomy.yaml`** — the system's brain. Each category declares how to
recognise a failure, which sources to read because of it, and the specific
question that investigation must answer. Adapting the tool to a different stack
is an editing job, not a coding job.

**`config/component_map.yaml`** — route → owning service → log groups → source
paths. Getting your top ten endpoints right here is the single highest-return
configuration you can do.

**`config/rca.yaml`** — backends, budgets, which sources are enabled. Supports
`${ENV_VAR}` interpolation, so it names the variables holding your secrets
rather than the secrets, and is safe to commit.

**`config/prompts/*.md`** — optional. Drop a file here to override any built-in
prompt without touching Python.

---

## Commands

```
rca analyze <input>          investigate failures and write a report
rca plan <input>             show the retrieval plan — no model calls, no cost
rca doctor                   check every backend and source, with fixes
rca index                    build the specification index
rca history                  what has been failing, over time
rca feedback <fp> <verdict>  record a human ruling
rca formats                  supported input formats
rca serve                    HTTP API + web console at :8000
rca init                     scaffold config/ into a project
rca clear-cache              empty the completion cache
```

Inputs are detected by content, not extension: Playwright JSON reporter, JUnit
XML from any CI, and CSV/TSV/XLSX/ODS error sheets. Point it at a directory to
merge everything recognisable inside.

Error sheets are matched against an alias table, so your columns can be called
whatever they are already called. Add your own vocabulary under
`ingest.extra_aliases` rather than renaming anyone's spreadsheet.

---

## Installation options

```bash
pip install -e .                    # core: CSV/JSON/XML input, keyword spec search
pip install -e ".[rag]"             # + local embeddings (fastembed) and LanceDB
pip install -e ".[sheets]"          # + Excel / ODS error sheets
pip install -e ".[connectors]"      # + CloudWatch (boto3), Confluence, MCP
pip install -e ".[anthropic]"       # + the Anthropic API backend
pip install -e ".[server]"          # + FastAPI web console
pip install -e ".[all]"             # everything
```

Every extra is optional by design. Without `rag` the spec search degrades to
keyword-only and says so; without `connectors` CloudWatch and Confluence report
themselves unavailable and the investigation continues with the sources it has.
Degraded, never broken.

---

## Project layout

```
rca/
  core/          config, domain models, evidence, redaction, budget, events
  llm/           provider abstraction (Claude CLI · Anthropic API · local), cache, gateway
  ingest/        Playwright JSON, JUnit XML, error sheets → FailureRecord
  triage/        fingerprint, cluster, taxonomy, classify, plan
  knowledge/     chunking, local embeddings, hybrid BM25+vector store  (specs only)
  connectors/    api_catalog, cloudwatch, confluence, e2e_scenarios, codebase, history
  engine/        collector, toolbelt, investigator, pipeline, prompts
  report/        Markdown / HTML / JSON rendering
  store/         SQLite run history and reviewer feedback
  interfaces/    CLI (Typer + Rich), HTTP API, web console
config/          taxonomy, component map, settings, prompt overrides
samples/         a runnable demo: specs, OpenAPI, Playwright specs, an error sheet
```

See [ARCHITECTURE.md](ARCHITECTURE.md) for how the pieces fit and how to extend
them.

---

## Extending it

**A new failure format** — subclass `FailureLoader`, add it to
`LOADER_CLASSES`. Content sniffing does the rest.

**A new data source** — subclass `Connector`, declare its `source` and `order`,
add it to `CONNECTOR_CLASSES`. Ordering is meaningful: sources that produce
inputs for other sources get a lower number.

**A new model backend** — subclass `LLMProvider`, add one line to
`llm/registry.py`.

**A new error category** — edit `config/taxonomy.yaml`. No code.

---

## License

Apache-2.0.
