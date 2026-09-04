# RCA Copilot — System Manual

Installation, first start, day-to-day operation, and how to point this at a
project you already have without changing anything in it.

For *what* the system is and how it is built, see [README.md](README.md) and
[ARCHITECTURE.md](ARCHITECTURE.md).

---

## Contents

1. [Requirements](#1-requirements)
2. [Installation](#2-installation)
3. [First start — proving your setup works](#3-first-start--proving-your-setup-works)
4. [Reading `rca doctor`](#4-reading-rca-doctor)
5. [Running it against your existing project](#5-running-it-against-your-existing-project)
6. [Getting failures out of your CI](#6-getting-failures-out-of-your-ci)
7. [The four configuration decisions that matter](#7-the-four-configuration-decisions-that-matter)
8. [Switching on CloudWatch](#8-switching-on-cloudwatch)
9. [Switching on Confluence](#9-switching-on-confluence)
10. [Reading a report](#10-reading-a-report)
11. [Controlling cost and usage](#11-controlling-cost-and-usage)
12. [The feedback loop](#12-the-feedback-loop)
13. [Running in CI](#13-running-in-ci)
14. [The web console](#14-the-web-console)
15. [Docker](#15-docker)
16. [Troubleshooting](#16-troubleshooting)

---

## 1. Requirements

**Required**

- Python 3.10 or newer.
- A model backend — one of:
  - the **`claude` CLI** with `claude login` completed (uses a Claude Pro/Max
    subscription; **this is the recommended option**),
  - an **Anthropic API key** in `ANTHROPIC_API_KEY`,
  - any **OpenAI-compatible endpoint** such as Ollama.

**Strongly recommended**

- **ripgrep** (`rg`) on PATH. Code search falls back to a pure-Python walker
  without it, which works but is roughly an order of magnitude slower on a large
  repository.
  - Windows: `winget install BurntSushi.ripgrep.MSVC`
  - macOS: `brew install ripgrep`
  - Debian/Ubuntu: `apt install ripgrep`

**Optional**

- AWS credentials, if you want CloudWatch logs.
- A Confluence API token, if you want wiki context.

Nothing else. No database server, no vector database service, no message broker.

---

## 2. Installation

```bash
git clone <this-repo> rca-copilot
cd rca-copilot

python -m venv .venv
# Windows PowerShell
.venv\Scripts\Activate.ps1
# macOS / Linux
source .venv/bin/activate

pip install -e ".[sheets]"
```

### Which extras do I want?

| You want to… | Install |
|---|---|
| Get going with CSV / JSON / XML input | `pip install -e ".[sheets]"` |
| Semantic search over your specifications | add `rag` |
| CloudWatch and/or Confluence | add `connectors` |
| Use an Anthropic API key instead of the CLI | add `anthropic` |
| The browser console | add `server` |
| All of it | `pip install -e ".[all]"` |

Extras are additive: `pip install -e ".[sheets,rag,connectors]"`.

### Setting up the Claude CLI backend

If you have a Claude Pro or Max subscription and no API credit, this is your
path.

```bash
claude --version     # confirm the CLI is installed and on PATH
claude login         # one-time, opens a browser
```

That is the entire setup. There is no key to paste anywhere. `rca doctor` will
report the CLI path and version.

> A Claude Pro subscription is **not** an API key. There is no `sk-ant-…` behind
> it, and the Anthropic API will reject your login. What Pro includes is a
> Claude Code seat, and this system drives it headlessly. You do not need to buy
> anything else.

---

## 3. First start — proving your setup works

Run these three in order. The first two cost nothing.

### Step 1 — check what is reachable

```bash
rca doctor
```

### Step 2 — plan an investigation (no model calls)

```bash
rca plan examples/simple-shop/results.json -c examples/simple-shop/rca.yaml
```

You should see two clusters classified and a per-source retrieval plan. If this
works, your ingestion, taxonomy, catalog and scenario wiring are all correct.
**No model was involved**, so this also isolates configuration problems from
model problems.

### Step 3 — run a real analysis

```bash
rca analyze examples/simple-shop/results.json -c examples/simple-shop/rca.yaml
```

Expected: two findings, both `product defect`, both `confirmed`, in roughly two
to three minutes and four model calls. Reports appear in
`examples/simple-shop/reports/`.

If Step 3 works, the system is fully operational.

There is also a larger demo — a trading platform with an eleven-row error sheet
that collapses to seven distinct problems:

```bash
rca plan samples/error_sheet.csv
rca analyze samples/error_sheet.csv --max-clusters 1
```

---

## 4. Reading `rca doctor`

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
  · cloudwatch     — disabled in config
  ✓ codebase       — …/app via python fallback (slower)
```

| Symbol | Meaning | Do you need to act? |
|---|---|---|
| `✓` | Live and usable | No |
| `·` | Off or unconfigured | Only if you want that source |
| `✗` | Configured but broken | Yes — the status line says what is wrong |

Only the **active** backend needs a `✓`. The other two showing `✗` or a warning
is entirely normal and does not affect a run.

A source showing `·` is not an error. The investigation proceeds without it and
records the gap in the report, so any conclusion reached without it is labelled.

---

## 5. Running it against your existing project

**The system never modifies the project it analyses.** It only reads. You can
keep it entirely outside your repository, which is usually what you want.

### Option A — side by side (recommended)

Keep RCA Copilot in its own directory and point it at yours. Your repository
gets no new files, no new dependencies, and nothing in its `.gitignore`.

```
~/work/
  my-product/          ← your existing project, untouched
    src/
    e2e/
    docs/
    openapi/
  rca-copilot/         ← this tool
    config/
      my-product.yaml  ← one config file describing where things are
```

Create `config/my-product.yaml`:

```yaml
project:
  name: "My Product"
  code_root: "../../my-product/src"
  environment: "staging"
  domain_brief: |
    Two or three paragraphs on what the system does, its critical invariants,
    and what historically breaks. This is the cheapest way to make the analysis
    domain-aware — write it properly.

llm:
  provider: "claude_cli"
  model: "claude-opus-5"

budget:
  max_usd: 2.0
  max_llm_calls: 40
  max_tool_iterations: 6

triage:
  taxonomy_file: "config/taxonomy.yaml"
  max_clusters: 8

sources:
  product_specs:
    enabled: true
    paths: ["../../my-product/docs"]
    globs: ["**/*.md"]
    index_dir: ".rca/index-my-product"

  e2e:
    enabled: true
    root: "../../my-product/e2e"
    globs: ["**/*.spec.ts", "**/*.spec.js"]

  api_catalog:
    enabled: true
    openapi: ["../../my-product/openapi"]
    component_map: "config/my-product-components.yaml"

  codebase:
    enabled: true
    root: "../../my-product/src"

  cloudwatch:
    enabled: false      # turn on once you have credentials (section 8)
  confluence:
    enabled: false      # turn on once you have a token (section 9)

  history:
    enabled: true
    db: ".rca/my-product-history.db"

report:
  out_dir: "reports/my-product"
```

Then:

```bash
rca doctor  -c config/my-product.yaml
rca plan    ../my-product/test-results.json -c config/my-product.yaml
rca analyze ../my-product/test-results.json -c config/my-product.yaml
```

Relative paths resolve against the config file's project root, so this file is
portable across machines as long as the two directories stay siblings.

### Option B — inside your repository

If you would rather keep the configuration with the code:

```bash
cd ~/work/my-product
rca init .                  # writes config/ and .env.example
```

Then edit `config/rca.yaml` with paths relative to your repository root, and add
to your `.gitignore`:

```
.rca/
reports/
.env
```

Commit `config/` — the taxonomy and component map are genuinely valuable team
knowledge and belong in version control. Never commit `.env`.

### A staged rollout that works

Do not configure everything at once. Each step is independently useful, and
stopping after step 2 already gives you something worth having.

1. **Codebase + E2E only.** Set `code_root` and `sources.e2e.root`. Run
   `rca plan` on a real failure file. You now get clustering, classification and
   routing for free — no model calls.
2. **Add your specifications.** Point `product_specs.paths` at your docs and run
   `rca index`. This is the biggest single jump in answer quality, because it is
   what lets the system tell "the product is wrong" from "the test's expectation
   is wrong".
3. **Add the API catalog.** Your OpenAPI file plus a `component_map.yaml`
   covering your ten busiest endpoints.
4. **Add CloudWatch.** Now 5xx failures get their real server-side exception.
5. **Add Confluence.** Runbooks, release notes and known issues.

---

## 6. Getting failures out of your CI

You need a file describing what failed. Any of these work.

### Playwright (best results)

```bash
npx playwright test --reporter=json --output-file=results.json
```

This is the richest input: exact failing step, per-attempt retries, attachments,
and the HTTP calls named in error text.

To make it dramatically better, emit a correlation id from your test fixtures
and include it in error messages:

```js
const correlationId = 'e2e-' + crypto.randomUUID();
const headers = { 'x-correlation-id': correlationId, ...auth };
// …and mention it when you throw:
throw new Error(`Checkout failed (correlation ${correlationId})`);
```

That one change is what turns a CloudWatch query from "everything in this
two-minute window" into "the six log lines for this exact request".

### Any CI, via JUnit XML

Jenkins, GitLab CI, Azure DevOps and Playwright's junit reporter all emit it:

```bash
npx playwright test --reporter=junit --output-file=results.xml
```

### A spreadsheet someone maintains

CSV, TSV, XLSX, XLSM and ODS all work, and **your columns can keep their
existing names**. The importer matches headers against an alias table. If it
cannot place a column it tells you rather than dropping it silently:

```
→ read  Columns not mapped to a known field: Sprint, Jira Ref, Assignee
        — add aliases under ingest.extra_aliases if any of them matter.
```

To teach it your vocabulary:

```yaml
ingest:
  extra_aliases:
    error_message: ["Defect Description", "Observed Behaviour"]
    correlation_ids: ["Trace Ref"]
    spec_file: ["Script Path"]
```

A directory works too — `rca analyze ./test-output/` merges every recognisable
file inside.

---

## 7. The four configuration decisions that matter

Everything else has a workable default.

### 7.1 `project.domain_brief`

Free text injected into every analysis prompt. State what the system does, its
critical invariants, and what historically breaks. A trading platform and a
hospital scheduler need completely different priors, and this is where you say
so. Ten well-chosen lines here are worth more than any other tuning.

### 7.2 `component_map.yaml`

**The highest-return file in the system.** It maps a failing route to the
service that owns it, and from there to the log groups to read:

```yaml
components:
  - name: shop-checkout
    owner: "Commerce"
    routes: ["/api/cart/**"]
    operation_ids: ["checkoutCart", "quoteCart"]
    log_groups: ["/aws/ecs/shop-checkout"]
    repo_paths: ["services/checkout"]
    keywords: ["cart", "checkout", "shipping", "pricing"]
```

Resolution is layered and each step down lowers the confidence recorded in the
report: `x-service` in the OpenAPI document (0.97) → `operation_ids` (0.95) →
`routes` (0.90) → `tags` (0.70) → `keywords` (0.45, marked as weak).

Cover your ten busiest endpoints and stop. Diminishing returns after that.

### 7.3 `taxonomy.yaml`

The shipped taxonomy covers what dominates day-to-day Playwright work. Add a
category when your team has a recurring failure shape with a *different
investigation*:

```yaml
  - id: tenant_isolation
    label: "Cross-tenant data leak"
    priority: 95
    confidence: 0.9
    fault_bias: product_defect
    match:
      any:
        - "tenant mismatch|wrong tenant|cross-tenant"
        - "TENANT_ISOLATION_VIOLATION"
    focus: |
      A tenant boundary was crossed. Establish which tenant's data appeared
      where it should not, and whether the query filter or the auth context
      was the thing that failed to carry the tenant id.
    route:
      - { source: cloudwatch, query: "$correlation_id", required: true }
      - { source: codebase, query: "tenantId scope filter" }
```

Two rules when adding categories. **Priority decides** among matching rules, so
a specific category needs a higher priority than the generic one it overlaps
with. And resolve overlaps by narrowing patterns, not by nudging priorities.

### 7.4 `budget`

See [section 11](#11-controlling-cost-and-usage).

---

## 8. Switching on CloudWatch

Off by default because it reaches outside your machine. Two transports.

### Option A — boto3 (simplest)

```bash
pip install -e ".[connectors]"
```

```yaml
sources:
  cloudwatch:
    enabled: true
    mode: "boto3"
    region: "${AWS_REGION:-eu-west-1}"
    profile: "staging"          # or use environment credentials / an instance role
    window_before_s: 120
    window_after_s: 60
    max_events: 200
```

The IAM identity needs `logs:StartQuery`, `logs:GetQueryResults`,
`logs:StopQuery` and `logs:DescribeLogGroups`.

Every component in your map needs `log_groups`, or there is nothing to query:

```yaml
    log_groups:
      - "/aws/ecs/shop-checkout"
      - "/aws/lambda/checkout-worker"
```

Verify with `rca doctor` — a `✓` means credentials and permissions are both fine.

### Option B — an MCP server

If your team already runs the AWS Labs CloudWatch MCP server, point at it
instead of configuring AWS separately:

```yaml
mcp:
  servers:
    cloudwatch:
      command: "uvx"
      args: ["awslabs.cloudwatch-mcp-server@latest"]
      env:
        AWS_PROFILE: "${AWS_PROFILE:-default}"
        AWS_REGION: "${AWS_REGION:-eu-west-1}"

sources:
  cloudwatch:
    enabled: true
    mode: "auto"          # prefer MCP, fall back to boto3
    mcp_server: "cloudwatch"
```

### How queries are scoped

Three strategies, strongest first — and the strategy used sets the evidence's
weight, so weakly-scoped log evidence automatically counts for less:

| Scope | When | Precision |
|---|---|---|
| Correlation id | The failure captured one | 0.95 |
| Route + time window | An API call is known | 0.60 |
| Error level + time window | Neither | 0.35 |

Log evidence at 0.35 is explicitly labelled in the report as correlated by time
only, so nobody mistakes a coincidence for a cause. **Emitting a correlation id
from your test fixtures is the single best thing you can do for log quality.**

---

## 9. Switching on Confluence

```bash
pip install -e ".[connectors]"
```

Create a token at
`https://id.atlassian.com/manage-profile/security/api-tokens`, then in `.env`:

```
CONFLUENCE_BASE_URL=https://your-org.atlassian.net
CONFLUENCE_USER=you@your-org.com
CONFLUENCE_API_TOKEN=...
```

```yaml
sources:
  confluence:
    enabled: true
    base_url: "${CONFLUENCE_BASE_URL}"
    spaces: ["ENG", "QA"]              # narrow it — this matters
    labels: ["runbook", "known-issue", "release-notes"]
    max_pages: 5
    cache_ttl_s: 86400
```

Narrow `spaces` and `labels`. Confluence is queried by metadata, not similarity,
and an unscoped search returns meeting notes. Pages are cached on disk, so
re-runs cost nothing and a Confluence outage does not block an investigation
that already has what it needs.

---

## 10. Reading a report

Three formats from the same data, so they cannot disagree: Markdown for a pull
request, HTML for reading and drilling in, JSON for a dashboard.

A finding has seven parts:

| Section | What it is for |
|---|---|
| **Headline + fault domain** | The answer, and who owns the fix. |
| **Confidence band** | *confirmed / likely / possible / speculative.* Bands, not decimals — you can act on "likely"; nobody can act on 0.62 vs 0.67. |
| **How it happens** | The causal chain, each step citing evidence. |
| **Where to look** | Specific files and line numbers. |
| **What to do** | Remediation with target, owner and effort. |
| **Alternatives considered** | Ranked rival explanations with probabilities. Read these when the primary is below *confirmed*. |
| **Caveats** | What was missing, and specifically what would have settled it. |

Two things to check before you trust a finding:

- **Citations.** Every claim carries an id like `[CODE-e6aa2aa7e8]`. The
  evidence appendix contains the raw text. Claims citing evidence that was never
  collected are stripped automatically and confidence is capped, so what remains
  is checkable.
- **Gaps.** "Sources not consulted" tells you which blind spots the analysis
  had. A `possible` verdict with "CloudWatch was disabled" in the caveats is
  usually one query away from becoming `confirmed`.

The fault domain is the field that routes the ticket:

| Domain | Goes to |
|---|---|
| `product_defect` | The owning service team |
| `test_defect` | The E2E suite owners |
| `test_data` | Whoever owns fixtures and environment seeding |
| `environment` | Platform / environment owners |
| `infrastructure` | CI or cloud operations |
| `flake` | Nobody urgently — but track it |

---

## 11. Controlling cost and usage

```yaml
budget:
  max_usd: 2.0              # only meaningful on the metered API backend
  max_llm_calls: 40         # the one that matters on a subscription
  max_tool_iterations: 6    # follow-up questions per cluster
  max_wall_clock_s: 900
```

Hitting any ceiling ends the run **cleanly**: partial results are written, the
uninvestigated clusters are listed in the report, and nothing is left half-done.

**On a Claude Pro subscription there is no per-token bill**, so `max_usd` is
informational and shows `$0.00 (subscription)`. What you are actually protecting
is your plan's rolling usage window, so tune `max_llm_calls` and
`max_tool_iterations`.

Observed on the two bundled examples: roughly **2–3 model calls per cluster**,
and 150k–240k input tokens per cluster because evidence is large.

Ways to spend less:

| Lever | Effect |
|---|---|
| `--max-clusters 3` | Investigate only the three biggest problems. |
| `--only <fingerprint>` | Investigate exactly one, by id from a previous report. |
| `max_tool_iterations: 3` | Fewer follow-ups. Lower ceilings mean more `possible` and fewer `confirmed`. |
| Completion cache (on by default) | Re-running the same input while tuning a taxonomy rule is nearly free. `--no-cache` forces a fresh run. |
| Better `component_map.yaml` | Fewer wasted follow-ups hunting for the right component. |
| `rca plan` first | Costs nothing and catches misconfiguration before you spend. |

---

## 12. The feedback loop

When you have decided what a failure really was, record it:

```bash
rca feedback 8d3fd8a0d9c8 "known flake — counterparty simulator batching" \
  --domain flake \
  --note "Not worth chasing until the simulator is replaced in Q3." \
  --reviewer "rashmika"
```

Every future run that sees that fingerprint surfaces your ruling **ahead of** its
own reasoning, and the prompt instructs the model to defer to it unless new
evidence plainly contradicts it. This is what stops the system re-litigating a
question your team already settled, and it is the main reason it gets more
useful over months rather than less.

To see what has been failing over time:

```bash
rca history --limit 20
```

---

## 13. Running in CI

Run it on failure, publish the report as an artifact.

```yaml
# GitHub Actions
- name: Run E2E
  id: e2e
  continue-on-error: true
  run: npx playwright test --reporter=json --output-file=results.json

- name: Root cause analysis
  if: steps.e2e.outcome == 'failure'
  env:
    ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
    AWS_REGION: eu-west-1
  run: |
    pip install -e ".[all]"
    rca analyze results.json \
      --provider anthropic \
      --budget-usd 3 \
      --max-clusters 5 \
      --quiet

- uses: actions/upload-artifact@v4
  if: always()
  with:
    name: rca-report
    path: reports/
```

Notes for CI:

- Use `--provider anthropic` with an API key. The Claude CLI backend needs an
  interactive `claude login` and is not suited to unattended runners.
- `--quiet` reduces output to warnings and the final result.
- Set `--budget-usd` explicitly. It is your circuit breaker.
- Cache `.rca/` between runs to preserve history and flake detection — that is
  what makes "seen on 11 separate days" possible.
- The command exits non-zero only on a genuine error, not on findings, so it
  will not fail your pipeline for doing its job.

---

## 14. The web console

```bash
pip install -e ".[server]"
rca serve                       # http://127.0.0.1:8000
```

Drag a failure file in, watch live progress stream over server-sent events, and
open the full report when it finishes. API docs at `/docs`.

| Endpoint | Purpose |
|---|---|
| `GET /api/health` | Backend and source readiness — the API form of `rca doctor` |
| `POST /api/runs` | Upload failures, start a run, returns immediately |
| `GET /api/runs/{id}` | Status and findings |
| `GET /api/runs/{id}/events` | Live SSE progress |
| `GET /api/runs/{id}/report?format=html\|markdown\|json` | The report |
| `POST /api/feedback/{fingerprint}` | Record a human ruling |

The server binds to localhost by default. It has **no authentication**, so if
you expose it (`--host 0.0.0.0`), put it behind something that does.

---

## 15. Docker

```bash
docker build -t rca-copilot .

docker run --rm \
  -e ANTHROPIC_API_KEY \
  -v "$PWD/config:/app/config:ro" \
  -v "$PWD/code:/app/code:ro" \
  -v "$PWD/reports:/app/reports" \
  rca-copilot analyze /app/code/results.json --provider anthropic
```

The image bundles ripgrep and all extras but deliberately no model backend —
that is a deployment decision. To use a Claude subscription inside the
container, mount the CLI and its credentials (see the comments at the bottom of
the [Dockerfile](Dockerfile)).

---

## 16. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `'claude' CLI is not on PATH` | Install Claude Code, or switch to `provider: anthropic` / `openai_compat`. |
| `Claude CLI exited with code 1` | Session expired. Run `claude login`. |
| `Anthropic rejected the credentials` | You are using a Pro login as an API key. Switch to `provider: claude_cli`. |
| `No loader recognised <file>` | Run `rca formats`. Detection is by content — check the file is not empty or truncated. |
| `has no column that looks like an error message` | Add an alias under `ingest.extra_aliases.error_message`. |
| `no specification documents found` | Check `product_specs.paths` and `globs`. Paths resolve against the project root, not the config file. |
| `product_spec` is keyword-only | Expected without the `rag` extra. `pip install -e ".[rag]"` for semantic search. |
| `codebase — python fallback (slower)` | Install ripgrep. Functional either way. |
| `cloudwatch: no log groups resolved` | The owning component has no `log_groups`, or no component claimed the route. Check `component_map.yaml`. |
| CloudWatch returns nothing | Usually the time window. Widen `window_before_s`, and confirm the correlation id actually appears in your logs. |
| `could not locate a spec for …` | `sources.e2e.root` and `globs` do not cover that file. Matching is by longest shared path suffix. |
| Everything is `undetermined` at 0 confidence | The run was cut short. Check the caveats — usually a budget ceiling or a backend failure. |
| Verdicts feel generic | Two causes, in order: an empty `project.domain_brief`, and no specifications indexed. |
| Confidence never exceeds `possible` | The decisive source is missing — read the caveats, they name it. Usually CloudWatch. |
| A failure is classified wrongly | Add or narrow a pattern in `config/taxonomy.yaml`, then re-check with `rca plan` (free). |
| Two obviously identical failures did not merge | Their status codes or top project stack frames differ — both deliberately split fingerprints. |

### Getting more detail

```bash
rca analyze <input> --verbose      # per-event detail including token counts
rca plan <input> --verbose         # free; shows every retrieval decision
rca doctor -c <your-config>        # per-source status against your real config
```

### Starting completely fresh

```bash
rca clear-cache                    # drop cached completions
rm -rf .rca reports                # drop index, history and reports
rca index --force                  # rebuild the spec index from scratch
```
