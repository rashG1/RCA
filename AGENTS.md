# AGENTS.md: RCA bot

Instructions for anyone working in this repo, people and coding agents alike. Read this first.

The RCA bot is a self-hosted tool that finds the root cause of E2E test failures from project knowledge.
Built so far: the **Confluence loader** (syncs Confluence into PostgreSQL with pgvector + full-text search) and
the **Excel test specs source** (reads E2E specs live from OneDrive or a local folder), both managed from a React
dashboard, which also has a page for investigating a pasted test failure. The full roadmap is in `plan.md`
(local only, not in git).

## Set up (once)

Needs Docker Desktop (running), Ollama, uv and Node.js.

```bash
cp .env.example .env              # fill in CONFLUENCE_URL, ATLASSIAN_EMAIL, ATLASSIAN_TOKEN
docker compose up -d postgres     # PostgreSQL 16 + pgvector on 127.0.0.1:15432
ollama pull nomic-embed-text      # embedding model
uv sync                           # Python 3.13 and dependencies
cd frontend && npm install && npm run build && cd ..   # the dashboard
```

Get the Confluence token at https://id.atlassian.com/manage-profile/security/api-tokens and choose
**Create API token** (the plain one, not "with scopes").

## Use it

| Command | What it does |
|---|---|
| `uv run rca sync` | Load new and changed pages, remove deleted ones. Run it again any time; unchanged pages cost nothing. |
| `uv run rca search "question" [--fresh]` | Show the indexed sections that match. `--fresh` first checks each hit against Confluence. |
| `uv run rca status` | Last sync result and counts for each source |
| `uv run rca serve` | Dashboard and API at http://127.0.0.1:8000. Run `npm run build` in `frontend/` after UI changes. |
| Excel test specs | Set up and used entirely in the dashboard: pick a workbook (OneDrive or the source's `local_dir`), choose columns per sheet layout. See `src/rca/sources/excel/README.md`. |
| Test failure page | The dashboard's second tab: paste a failing test and see its spec row and the product docs it depends on. Ready examples are built in. |
| `npm run dev` (in `frontend/`) | While changing the UI: live-reloading dashboard at http://127.0.0.1:5173, using `rca serve` for the API |

On the dashboard, each source card shows one of these states:
- **Loaded successfully**: the last sync worked. The card lists pages added, modified (v1 → v2) and removed.
- **Sync failed**: Confluence or Ollama couldn't be reached. Search still uses the last good index.
- **Needs attention**: more than half the pages disappeared at once, so nothing was removed (usually a permissions
  change). If they really were deleted, run `uv run rca sync specs --allow-mass-removal`.

**To check that a sync works:** edit a page in Confluence, click **Sync now**, and look for "Modified … v1 → v2".
Then search for the new text and confirm the hit shows the new version.

**Settings** are in `rca.yaml`. To load another space, add its key to `spaces`. Secrets stay in `.env` and are
referenced as `${secret:NAME}`. The Confluence API endpoints are under the source's `api:` block. Change them
there, never in code.

## Troubleshooting

| Message | Fix |
|---|---|
| `PostgreSQL isn't reachable` | Start Docker Desktop, then `docker compose up -d postgres` |
| `ports are not available … forbidden by its access permissions` | Windows reserved the port. Check `netsh interface ipv4 show excludedportrange protocol=tcp` and pick a free port below 49152 in `compose.yaml` and `.env`. |
| `Ollama doesn't have nomic-embed-text` | `ollama pull nomic-embed-text` |
| `llama-server process has terminated … 0xe06d7363` | The GPU can't run the 16-bit model. Keep `embed_on_cpu: true` (the default). |
| `Confluence rejected the login` | Check `ATLASSIAN_EMAIL` and create a new plain API token |
| Everything is slow on Windows | Use `127.0.0.1`, never `localhost` (IPv6 fallback costs about 2 s per connection) |
| `The dashboard isn't built yet` | `cd frontend && npm install && npm run build` |
| `Confluence returned HTTP 404/410 … update api: … in rca.yaml` | Atlassian moved an endpoint. Check its developer changelog and update the paths under `api:` in `rca.yaml`. |
| `Secret MS_CLIENT_ID is not set` | The excel source is uncommented in `rca.yaml` but `.env` has no app credentials. Register the free app (`src/rca/sources/excel/README.md`) or comment the source out again. |
| Excel card says `Connect the account again` | The stored refresh token expired or was revoked (about 90 days idle, or after a password change). Click **Connect Microsoft**. |

## Repo map

```
rca.yaml, .env.example       settings; secrets come from .env
compose.yaml                 PostgreSQL + pgvector
src/rca/
  config.py, db.py           settings loader, connection pool
  http.py                    RetryTransport: shared retry/backoff for every outbound client
  migrations/                numbered .sql files, applied at start-up
  connectors/                indexed sources, synced into Postgres; confluence/README.md explains the loader
  sources/                   live sources, read during an investigation; excel/README.md explains the Excel one
  failures.py                reads ids out of a pasted failure and gathers both sources' evidence, no LLM
  index/                     chunking, embeddings, atomic indexing, hybrid search
  sync.py                    sync runs, safe removals, freshness refresh
  runtime.py, status.py, cli.py   shared wiring and the `rca` command
  web/                       dashboard backend: JSON API under /api (schemas.py), serves the built React app
tests/                       fakes.py, conftest.py, one file per area; test_live.py runs with -m live
frontend/                    React dashboard (Vite + TypeScript); builds into src/rca/web/static
my-workspace/                dated work notes: one folder per connector or feature, one file per day
```

Feature READMEs: `src/rca/connectors/confluence/README.md`, `src/rca/sources/excel/README.md`,
`frontend/README.md`.

## Working rules

### Code
- Keep it simple: functions, dataclasses, and plain SQL through asyncpg. No ORM, and no new framework or layer
  without a clear need. One module per job.
- Match the surrounding code: type hints, short docstrings that say *why*, the same naming.
- To add a source that should be **indexed**, implement `Connector` in `connectors/base.py`; sync, indexing and
  search stay generic. A source that's only read **live** during an investigation (like `excel`) isn't a connector:
  it goes in `sources/` and is held separately on `Runtime`, so the sync machinery never sees it.
- `sources` in `rca.yaml` is a discriminated union on `type`. Get one with `settings.source(id, TheConfigType)` or
  all of a kind with `settings.sources_of(TheConfigType)`, so the result is typed and checked.
- To change the schema, add a new numbered file in `src/rca/migrations/`. Never edit a migration that has already
  run.
- Never commit secrets. Put them in `.env` (gitignored) and reference them as `${secret:NAME}`.
- Don't hard-code external URLs or API endpoint paths. Put them in `rca.yaml`, with defaults in the settings models
  in `config.py` (see the Confluence source's `api:` block).
- A source that can read from more than one place (like `excel`) hides that behind one small protocol, so the
  feature logic never branches on storage. See `sources/excel/workbooks.py`.
- Anything the browser could use to reach the filesystem is bounded by config, never sent by the browser: the
  dashboard lists a configured folder and resolves names inside it (`local_dir`).
- Don't write a retry loop in a connector or client. Wrap its transport in `http.py`'s `RetryTransport` at the
  one place it's built for real use (see `make_connector`, `open_runtime`) and leave the class itself unaware of
  retries, so tests can pass a bare mock transport with no timing to worry about.
- Frontend:
  - Use React's own `useState` and `useEffect` with `fetch`, and plain CSS. No state, data-fetching or CSS
    libraries.
  - Panels load data; cards only display it.
  - When `src/rca/web/schemas.py` changes, change `frontend/src/api/types.ts` the same way.

### Tests
- Every behaviour gets a test. Use the fakes in `tests/fakes.py`; tests must not need the network.
- Anything that needs real Confluence or Ollama is marked `@pytest.mark.live`.
- Frontend tests sit next to the file they test and stub `fetch` with `frontend/src/test/fixtures.ts`.
- Before every commit, all of these must pass (the Python ones need the compose Postgres running):
  ```bash
  uv run ruff check src tests && uv run ruff format --check src tests && uv run pyright && uv run pytest
  cd frontend && npm run check
  ```

### Docs
- After implementing a feature, add or update a `README.md` next to its code. Keep it brief and precise:
  - what was built
  - why each important choice was made
  - how to run it
  - which test covers which behaviour
  - what isn't done yet
- At the end of each working day, add a dated note: `my-workspace/<feature>/YYYY-MM-DD.md`. Use the same
  sections as the existing notes:
  - what I built
  - tech choices and why, against the alternatives
  - what's different from a basic approach
  - problems and fixes
  - numbers
  - next steps
  - where to look

  Add a row for it in `my-workspace/README.md`.
- No other doc files unless asked.

### Git
1. Update `.gitignore` first for any new generated or local-only files.
2. Use Conventional Commits: `feat(scope):`, `fix:`, `test:`, `docs:`, `build:`, `chore:`, `refactor:`.
   The subject is imperative and at most 72 characters; the body says why.
3. One logical change per commit. Code, tests and docs go in separate commits, ordered so that each commit works.
4. Push after each commit, not all at once at the end.
5. The author is **Rashmika Rathnayaka <rashmikarathnayaka01@gmail.com>** (from git config). Don't add
   `Co-Authored-By` or any other AI attribution lines.
6. Work on feature branches (currently `feat/rca-copilot`). Never force-push or rewrite pushed history without
   asking.
