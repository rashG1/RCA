# RCA Copilot

**Evidence-driven root cause analysis for end-to-end test failures.**

You hand it the output of a failed regression run. It works out which failures
are really the same problem, decides which of your systems can explain each one,
reads them, and produces a cited root cause with an owner and a fix — or tells
you honestly what it could not determine and what would have settled it.

```
240 failing tests  →  6 distinct problems  →  6 cited root causes
```

It exists for the loop a QA or platform engineer actually lives in: the nightly
Playwright run goes red, and someone spends the morning cross-referencing an
error sheet against Confluence, CloudWatch, the API docs and the codebase to
work out whether the product broke or the test did.

- **[MANUAL.md](MANUAL.md)** — installation, first start, and how to run this
  alongside your existing project without touching it.
- **[ARCHITECTURE.md](ARCHITECTURE.md)** — how it is built and why.

---

## Contents

- [Does my Claude Pro subscription work?](#does-my-claude-pro-subscription-work)
- [See it work in 60 seconds](#see-it-work-in-60-seconds)
- [A worked example, start to finish](#a-worked-example-start-to-finish)
- [What is plugged in, and what is not](#what-is-plugged-in-and-what-is-not)
- [Capabilities](#capabilities)
- [The components, and what each one does](#the-components-and-what-each-one-does)
- [How an analysis actually runs](#how-an-analysis-actually-runs)
- [Configuration](#configuration)
- [Commands](#commands)
- [Installation options](#installation-options)
- [Extending it](#extending-it)

---

## Does my Claude Pro subscription work?

**Yes — and you do not need an API key.** This is the most common confusion, so
it is worth being precise.

A Claude Pro or Max subscription is a *product* subscription: it gives you the
Claude apps and a Claude Code seat. The Anthropic **API** is a separate, metered
product with its own `sk-ant-…` keys and its own bill. Your Pro login will be
rejected by the API, and there is no way to convert one into the other.

What your subscription *does* include is Claude Code, and Claude Code has a
headless mode. RCA Copilot drives it:

```yaml
llm:
  provider: claude_cli     # ← uses your Pro/Max subscription seat
  model: claude-opus-5
```

Prerequisites: the `claude` CLI on your PATH, and `claude login` run once. Every
run in this README was produced that way, and each reports `$0.00
(subscription)`.

| Backend | Config | Cost | When to use it |
|---|---|---|---|
| **Claude CLI** | `provider: claude_cli` | Included in Pro/Max | You have Pro. **Start here.** |
| **Anthropic API** | `provider: anthropic` | Per token | You have API credit. Guarantees schema-valid JSON. |
| **Local model** | `provider: openai_compat` | Free | Ollama / vLLM / llama.cpp. Fully offline — nothing leaves the machine. |

The one tradeoff worth knowing: the CLI cannot *enforce* a JSON schema the way
the API can, so the system asks for JSON and parses leniently with one
corrective retry. With Opus-class models this is reliable in practice.

The limit that actually bites on a subscription is your plan's rolling usage
window, not money — which is why `budget.max_llm_calls` matters more than
`budget.max_usd` on this backend.

---

## See it work in 60 seconds

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows;  source .venv/bin/activate elsewhere
pip install -e ".[sheets]"

rca doctor                                   # what is reachable, and how to fix what is not
rca plan  examples/simple-shop/results.json -c examples/simple-shop/rca.yaml
rca analyze examples/simple-shop/results.json -c examples/simple-shop/rca.yaml
```

`rca plan` before `rca analyze` is the intended first move, not a debugging aid.
It prints exactly which sources the system would read for each failure and why,
and makes **no model calls at all**. Understanding the tool should not cost
anything.

---

## A worked example, start to finish

[`examples/simple-shop/`](examples/simple-shop/) is a deliberately tiny project
you can read in a minute: a cart pricing module, a checkout route, a
specification, an OpenAPI document, one Playwright spec, and a `results.json`
with two real failures. Two bugs are planted in it.

### 1. The failures going in

```
expect(received).toBe(expected)
Expected: 0
Received: 4.99
POST /api/cart/checkout responded 201 (x-correlation-id: e2e-shop-4f19c2ab7d30)
```

```
expect(received).toBe(expected)
Expected: 422
Received: 500
POST /api/cart/checkout responded with status 500 Internal Server Error
Response body: {"error":"internal_error","message":"Cannot create order with non-positive total: 0"}
```

### 2. Planning — free, no model calls

```
✓ read     Loaded 2 failure(s) via the playwright-json reader
✓ group    2 cluster(s)
→ triage   Rules classified 2/2 clusters
→ plan     ed228553b6b7 [assertion_mismatch]  → product_spec, e2e_scenario, cloudwatch, codebase, history
→ plan     3e201dad85f2 [http_server_error]   → api_catalog, cloudwatch, product_spec, codebase, e2e_scenario, history
✓ plan     Plan complete — no model calls were made.
```

Both failures were classified by **deterministic rules alone** — no model was
consulted for triage — and each was routed differently on purpose. The
assertion mismatch leads with the specification, because the test's expectation
is itself a claim that might be wrong. The 500 leads with the API catalog and
logs, because a 5xx is almost never the test's fault.

Each planned query states its reason:

```
┌──────────── ed228553b6b7 · 1 test(s) · assertion_mismatch (93%) ────────────┐
│  Source        Query                        Why                             │
│  product_spec  order of exactly 50 gets     The specification decides        │
│                free shipping                whether the expectation or      │
│                                             the behaviour is wrong.         │
│  e2e_scenario  e2e/checkout.spec.js         Read the assertion and the       │
│                                             state it was made against.      │
│  codebase      order exactly gets free      Find the logic that produced     │
│                shipping                     the observed value.             │
└─ This is the category where the spec matters most, because the test's expec─┘
```

### 3. Analysing

```
→ gather   api-catalog: POST /api/cart/checkout → shop-checkout
→ gather   e2e-scenarios: found scenario 'zero quantity is rejected with 422'
→ gather   codebase: 7 match(es) for zero, quantity, rejected, expect
! gather   cloudwatch unavailable — disabled in config
✓ gather   Collected 4 evidence item(s) from 4 source(s); 2 gap(s)
→ analyse  Reasoning pass 1/5 (4 evidence items)
→ analyse  Follow-up: read_file({"path": "checkoutRoute.js"}) — To see the full
           validation flow and locate the order-construction call that raises
           "Cannot create order with non-positive total"
✓ analyse  read_file returned 1 new item(s)
→ analyse  Reasoning pass 2/5 (5 evidence items)
✓ verdict  3e201dad85f2: shop-checkout accepts zero-quantity line items …
```

### 4. The result

```
Findings
Tests  Fault domain    Confidence  Root cause
    1  product defect  confirmed   cartService.shippingFor uses a strict `>` against
                                   the £50 threshold, so an order of exactly £50 is
                                   charged £4.99 instead of shipping free
    1  product defect  confirmed   shop-checkout validates quantity for presence but
                                   never for value, so a zero-quantity line falls
                                   through to pricing and order construction throws,
                                   producing a 500 where the spec mandates 422

  spend   4 calls · 152,716 in / 10,429 out tokens · $0.00 (subscription) · 155s
```

Both planted bugs, found and located. The first is one character:
`orderTotal > FREE_SHIPPING_THRESHOLD` should be `>=`, and the system knew that
because the specification says "£50 **or more**" and it read the specification.
The second is a missing validation branch, and it is `confirmed` rather than
`likely` because the OpenAPI contract documents no 500 for that endpoint — so a
500 is a contract violation by definition, not a matter of opinion.

Reports land in `examples/simple-shop/reports/` as Markdown and HTML.

---

## What is plugged in, and what is not

`rca doctor` answers this at any moment, for your actual config. Here is the
real output for the simple-shop example:

```
Model backends
  ✓ claude_cli (active) — C:\Users\…\claude.EXE (2.1.260 (Claude Code))
  ✗ anthropic — the 'anthropic' package is not installed
  ✓ openai_compat — reachable, but 'claude-opus-5' not in 1 loaded models

Data sources
  ✓ history        — .rca-history.db (empty)
  ✓ api_catalog    — 2 operations, 1 components
  ✓ product_spec   — 1 document(s) found; index builds on first use
  ✓ e2e_scenario   — 1 spec file(s), 3 scenario(s)
  · confluence     — disabled in config
  · cloudwatch     — disabled in config (set sources.cloudwatch.enabled: true)
  ✓ codebase       — …/app via python fallback (slower)
```

`✓` is live, `·` is off or unconfigured, `✗` is configured but broken.

### Status by source

| Source | Status out of the box | What it needs to switch on |
|---|---|---|
| **E2E scenarios** | ✅ **Plugged in** | Point `sources.e2e.root` at your specs. No credentials. |
| **API catalog** | ✅ **Plugged in** | Your OpenAPI file(s) + `component_map.yaml`. No credentials. |
| **Codebase** | ✅ **Plugged in** | Point `project.code_root` at your source. Install `ripgrep` to make it fast. |
| **Product specs (RAG)** | ✅ **Plugged in** | Point at your docs. `pip install -e ".[rag]"` adds semantic search; keyword-only works without it. |
| **History** | ✅ **Plugged in** | Nothing. A local SQLite file. |
| **CloudWatch** | ⛔ **Unplugged** | `enabled: true`, AWS credentials **or** an MCP server, and `log_groups` in your component map. |
| **Confluence** | ⛔ **Unplugged** | `enabled: true`, `CONFLUENCE_BASE_URL`, `CONFLUENCE_USER`, `CONFLUENCE_API_TOKEN`. |

The two unplugged sources are off **by default and on purpose**: both reach
outside your machine, so switching them on is a deliberate act. Everything works
without them — the run records the gap, and any conclusion reached without
server logs says so.

### What talks to the network

Only what you configure. There is no telemetry, no analytics, and no
third-party AI service:

| Destination | When | Controlled by |
|---|---|---|
| The `claude` CLI on your machine | Every analysis | `llm.provider: claude_cli` |
| `api.anthropic.com` | Only with `provider: anthropic` | Your own API key |
| `localhost:11434` (or your gateway) | Only with `provider: openai_compat` | Your own model server |
| AWS CloudWatch Logs | Only when explicitly enabled | Your AWS credentials |
| Your Atlassian instance | Only when explicitly enabled | Your Confluence token |

Everything leaving the machine passes through the redactor first.

---

## Capabilities

**Ingestion.** Playwright JSON reporter, JUnit XML from any CI, and
CSV/TSV/XLSX/ODS error sheets. Detection is by content, not extension. Point it
at a directory to merge everything recognisable inside. Spreadsheet columns are
matched against an alias table, so your columns can keep whatever names they
already have.

**Deduplication.** Normalise-then-hash fingerprinting collapses "the same
problem on a different record" into one cluster, so the expensive work runs once
per real problem instead of once per red test.

**Classification.** A configurable YAML taxonomy recognises the failure kinds
that dominate day-to-day E2E work — timeouts, locator failures, 5xx, auth, race
conditions, data setup, environment, network, browser crashes. In both worked
examples in this repository, rules classified **100% of clusters with zero model
calls**.

**Routing.** The category decides which sources to read and what to ask each
one. A timeout and an assertion mismatch get genuinely different investigations.

**Component resolution.** An observed HTTP route resolves through OpenAPI path
templates and a component map to the owning service, its log groups, and its
source paths — deterministically, with a confidence that drops as the signal
weakens.

**Contract checking.** Because the OpenAPI document declares which responses are
legal, a 500 from an endpoint documented as `201/422` is a contract violation
established with no reasoning at all.

**Evidence gathering.** Seven sources, run in dependency order with parallelism
inside each order group. A source that is down becomes a recorded gap, never a
crash.

**Bounded investigation.** The model reads the evidence and may request one more
specific thing per turn, up to a hard ceiling. Every request is logged with its
stated reason.

**Cited verdicts.** Every claim references an evidence id. Citations pointing at
evidence that was never collected are stripped and confidence is capped.

**Fault attribution.** Product defect / test defect / test data / environment /
infrastructure / flake — the field that routes the ticket.

**Reporting.** Markdown, HTML and JSON from the same data, so they cannot
disagree. The HTML report is self-contained, theme-aware, filterable by fault
domain, and prints cleanly.

**Memory.** Every fingerprint and verdict is recorded. Recurrence and flake
patterns are surfaced on later runs, and a human ruling recorded with `rca
feedback` outranks the model's own reasoning from then on.

**Safety.** Secrets and PII are scrubbed before anything leaves the machine.
Model-supplied file paths are confined to the configured roots. Cost, call count
and wall clock all have ceilings.

---

## The components, and what each one does

### `rca/core` — foundations

| Module | Responsibility |
|---|---|
| `models.py` | Every type that crosses a layer boundary: `FailureRecord`, `FailureCluster`, `Evidence`, `InvestigationPlan`, `Verdict`. All pydantic, so any stage can be serialised to JSON — which is what makes runs reproducible and diffable. |
| `config.py` | Layered configuration: defaults → `rca.yaml` → environment → CLI flags. Supports `${VAR}` and `${VAR:-default}`, so the file names the variables holding your secrets rather than the secrets. |
| `redaction.py` | Scrubs JWTs, API keys, AWS credentials, bearer tokens, emails, card numbers. Placeholders are **stable per run**, so the model can still reason that the same token appeared twice without ever seeing it. |
| `budget.py` | Ceilings on cost, call count and wall clock, checked before every model call. Subscription backends report `$0.00` rather than a misleading estimate. |
| `events.py` | The pipeline never prints; it emits events. A listener renders them as Rich progress, server-sent events, or plain CI lines. |
| `errors.py` | Every failure mode is named and carries a `hint` — the next action, not just the problem. |

### `rca/ingest` — getting failures in

| Module | Responsibility |
|---|---|
| `playwright_json.py` | The richest input. Walks the suite tree, keeps only the final attempt of each test (earlier ones are retries), extracts the deepest failing step, mines correlation ids, and reconstructs the HTTP calls including their method. |
| `junit_xml.py` | The CI lingua franca — Jenkins, GitLab, Azure DevOps, Playwright's junit reporter. |
| `sheet.py` | The forgiving one. Sniffs the delimiter, tolerates arbitrary column names via the alias table, splits multi-value cells, skips passed/skipped rows, and reports which columns it could not place instead of dropping them silently. |
| `registry.py` | Content-based format detection. |

### `rca/triage` — deciding what this is

| Module | Responsibility |
|---|---|
| `fingerprint.py` | Normalise-then-hash clustering. Strips identifiers, timestamps, enum-state lists and numbers; keeps HTTP status and the first project-owned stack frame, because those genuinely distinguish different bugs. |
| `taxonomy.py` | Loads `config/taxonomy.yaml`. Among matching rules, **priority decides** and score breaks ties. |
| `classifier.py` | Rules first — free, instant, auditable. The model is consulted only for the residue, and for *all* of it in one batched call. |
| `planner.py` | Turns a category into concrete queries with real values substituted, drops routes the failure cannot address, and records why. Also adds routes the evidence earns: a 5xx pulls in logs whatever the category says. |

### `rca/knowledge` — the one RAG source

| Module | Responsibility |
|---|---|
| `chunker.py` | Splits on Markdown headings first, windows only over-long sections, and prefixes each chunk with its heading trail — so a retrieved requirement never arrives without the context that gives it meaning. |
| `embedder.py` | fastembed: ONNX on CPU, downloaded once, never sends text anywhere. Optional; absent, the store degrades to keyword-only and says so. |
| `store.py` | Hybrid BM25 + vector search fused with Reciprocal Rank Fusion. Tokenisation splits camelCase and snake_case, so `setSystemState` matches both the exact identifier and a prose paraphrase. |
| `indexer.py` | Incremental by content hash. Editing one spec re-embeds one document. |

### `rca/connectors` — the seven sources

| Connector | Order | What it contributes |
|---|---|---|
| `history.py` | 5 | Prior occurrences, flake profile, and any human ruling — placed first so a reviewer's verdict is in front of the model before it forms its own. |
| `api_catalog.py` | 10 | Route → operation → owning component → log groups → source paths, plus whether the observed status is contractually legal. |
| `specs.py` | 20 | Documented intended behaviour, retrieved semantically. |
| `e2e_scenarios.py` | 30 | The failing test's body only — not the whole 900-line spec — plus setup hooks and the helpers it imports. |
| `confluence.py` | 40 | Runbooks, release notes, known issues, via targeted CQL with a disk cache. |
| `cloudwatch.py` | 60 | The server-side exception, scoped by correlation id where possible. Runs *after* the catalog, which is what tells it which log groups to read. |
| `codebase.py` | 70 | Stack-frame reads and ripgrep search, scoped to the owning component first. When a search misses, it lists that component's source tree with symbol names so the next pass can name something real. |

### `rca/engine` — orchestration and reasoning

| Module | Responsibility |
|---|---|
| `collector.py` | Runs the plan. Ascending connector order, parallel within each order group — so the catalog resolves the component before CloudWatch needs it, while specs, scenarios and Confluence fetch concurrently. |
| `toolbelt.py` | Six validated follow-up actions. The model never runs a command; `read_file` is confined to the configured roots. |
| `investigator.py` | The bounded loop, and the verdict assembly that verifies citations. |
| `prompts.py` | Prompt templates, overridable per project from `config/prompts/`. |
| `pipeline.py` | The only place that knows the stage order. Can stop after planning without touching a model. |

### `rca/report`, `rca/store`, `rca/interfaces`

| Module | Responsibility |
|---|---|
| `report/render.py` | Markdown, HTML and JSON from one context. Templates overridable from `config/templates/`. |
| `store/history.py` | SQLite: occurrences, verdicts, reviewer feedback, run stats. |
| `interfaces/cli.py` | Typer + Rich. Ten commands. |
| `interfaces/console.py` | Terminal rendering with `--verbose` / `--quiet` verbosity levels. |
| `interfaces/api.py` | FastAPI: upload, live SSE progress, fetch report, submit feedback. |
| `interfaces/web/` | A self-contained browser console. |

---

## How an analysis actually runs

```
failures ─▶ ingest ─▶ cluster ─▶ triage ─▶ plan ─▶ gather ─▶ analyse ─▶ report
```

1. **Ingest.** Whatever format arrives becomes one normalised `FailureRecord`
   shape. Passed and skipped rows are dropped.
2. **Cluster.** Fingerprints collapse duplicates. This is what makes the rest
   affordable: expensive stages run per *problem*, not per failure.
3. **Triage.** Deterministic rules classify what they can. The model handles the
   remainder in a single batched call, and is told to answer `unknown` rather
   than force a fit — a wrong label sends the whole investigation to the wrong
   sources.
4. **Plan.** The category selects sources and queries; the failure's own content
   fills in the values. Routes the failure cannot address are dropped with a
   stated reason. `rca plan` stops here.
5. **Gather.** Connectors run in dependency order, parallel within a group.
   Unavailable sources become recorded gaps.
6. **Analyse.** The model reads the evidence and either concludes or requests
   **one** more specific thing, up to the iteration ceiling. One action per turn
   keeps each decision traceable and the context bounded.
7. **Report.** A cited verdict with a fault domain, a causal chain, suspect
   locations, remediation steps with owners, ranked alternatives, and explicit
   caveats naming what would have settled any open question.

The loop **always** terminates with a verdict. Budget exhaustion, a provider
outage, or unparseable output produce a low-confidence verdict naming what was
missing, with the collected evidence still attached.

---

## Configuration

Four files, of which you will mostly edit two.

**`config/rca.yaml`** — backends, budgets, source paths, which sources are on.

**`config/component_map.yaml`** — route → service → log groups → source paths.
**Getting your top ten endpoints right here is the single highest-return
configuration you can do**, because it is what turns a failing route into an
exact log group instead of a search.

**`config/taxonomy.yaml`** — what a failure means and where to look because of
it. Each category declares `match`, `priority`, `confidence`, `fault_bias`,
`focus` and `route`. The `focus` field is the highest-leverage line in the whole
system: it is the specific question that investigation must answer, and it is
what stops the analysis drifting into generalities.

**`config/prompts/*.md`** — optional. Drop a file here to override any built-in
prompt without touching Python.

`rca init` writes all of these into a project.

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

Useful flags on `analyze`: `-c/--config`, `--provider`, `--model`,
`--budget-usd`, `--max-clusters`, `--only <fingerprint>`, `--format`, `--out`,
`--no-cache`, `--verbose`, `--quiet`.

---

## Installation options

```bash
pip install -e .                # core: CSV/JSON/XML input, keyword spec search
pip install -e ".[rag]"         # + local embeddings (fastembed) and LanceDB
pip install -e ".[sheets]"      # + Excel / ODS error sheets
pip install -e ".[connectors]"  # + CloudWatch (boto3), Confluence, MCP
pip install -e ".[anthropic]"   # + the Anthropic API backend
pip install -e ".[server]"      # + FastAPI web console
pip install -e ".[all]"         # everything
```

Every extra is optional by design. Without `rag`, spec search degrades to
keyword-only and says so. Without `connectors`, CloudWatch and Confluence report
themselves unavailable and the investigation continues with what it has.
Degraded, never broken.

---

## Extending it

| To add | Do this |
|---|---|
| A failure format | Subclass `FailureLoader`, add to `LOADER_CLASSES`. |
| A data source | Subclass `Connector`, set `source` and `order`, add to `CONNECTOR_CLASSES`. |
| A model backend | Subclass `LLMProvider`, add one line to `llm/registry.py`. |
| An error category | Edit `config/taxonomy.yaml`. No code. |
| A follow-up action | Add to `ACTIONS` in `engine/toolbelt.py`, implement `_do_<name>`. |
| Report styling | Drop a same-named template into `config/templates/`. |

Connectors must obey three rules: never raise into the pipeline (a dead source
is a gap), never leak (return through `self._evidence`, which redacts), and
always cite (every evidence item carries a URI a human can open).

---

## Project layout

```
rca/
  core/          config, domain models, evidence, redaction, budget, events
  llm/           provider abstraction (Claude CLI · Anthropic API · local), cache, gateway
  ingest/        Playwright JSON, JUnit XML, error sheets → FailureRecord
  triage/        fingerprint, cluster, taxonomy, classify, plan
  knowledge/     chunking, local embeddings, hybrid BM25+vector store  (specs only)
  connectors/    api_catalog, cloudwatch, confluence, e2e_scenarios, codebase, specs, history
  engine/        collector, toolbelt, investigator, pipeline, prompts
  report/        Markdown / HTML / JSON rendering
  store/         SQLite run history and reviewer feedback
  interfaces/    CLI (Typer + Rich), HTTP API, web console
config/          taxonomy, component map, settings, prompt overrides
examples/
  simple-shop/   a tiny, readable project with two planted bugs
samples/         a larger trading-platform demo: specs, OpenAPI, specs, error sheet
legacy/          the superseded OpenCode prototype, kept for history
tests/           80 tests over the deterministic core; none call a model
```

---

## License

Apache-2.0.
