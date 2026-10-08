# Confluence loader

Loads Confluence pages into PostgreSQL (pgvector + full-text search) and keeps them in step with Confluence:
new, edited, moved, deleted and restricted pages. The dashboard shows whether the last sync succeeded and what
changed, and its search box shows what was loaded.

## Run it

```bash
docker compose up -d postgres         # PostgreSQL 16 + pgvector on 127.0.0.1:15432
ollama pull nomic-embed-text          # embedding model (runs on CPU)
uv sync                               # Python 3.13 environment
uv run rca sync                       # load or update every source in rca.yaml
uv run rca search "How many freebies can a member claim per day?" [--fresh]
uv run rca status
uv run rca serve                      # dashboard at http://127.0.0.1:8000 (build it first: see frontend/README.md)
uv run pytest                         # offline tests, ~12 s (needs the compose Postgres)
uv run pytest -m live                 # against the real space and Ollama
```

Settings are in `rca.yaml`. Secrets (`CONFLUENCE_URL`, `ATLASSIAN_EMAIL`, `ATLASSIAN_TOKEN`, `DATABASE_URL`) go in
`.env` and are referenced as `${secret:NAME}`.

**API endpoints** are in `rca.yaml` too, under the source's `api:` block (`spaces`, `space_pages`, `pages`, `page`,
`page_labels`), and the client contains no URL paths. If Atlassian moves an endpoint, change it there. A sync that
gets HTTP 404 or 410 says so and removes nothing. If a new API version also changes the response fields, the
parsing in `client.py` needs updating as well. Run `uv run pytest -m live` to check against the real API.

## How a sync works

1. **List** every current page in the configured spaces with its version, title and parent. This is metadata only,
   about 1 request per 250 pages (`client.py`).
2. **Compare** with `documents`. A page is skipped when its version, title and breadcrumb are unchanged.
3. **Fetch** new or changed pages and convert storage format to markdown (`convert.py`).
4. **Chunk** at h1–h3 headings, max 500 tokens. Every chunk starts with a breadcrumb such as
   `FreebyZone › Product › Business rules › Rules` (`index/chunking.py`).
5. **Embed** only chunk texts whose sha256 isn't already indexed. Unchanged sections reuse their stored vector.
6. **Swap** the page in one transaction: upsert `documents`, add a `document_versions` row, replace its `chunks`
   (`index/indexer.py`). Embedding happens before the transaction, so a failure leaves the old version searchable.
7. **Remove** pages missing from a complete listing: mark the document inactive and delete its chunks. Version
   history is kept.
8. **Record** the run in `sync_runs` (counts, changes, message) for the dashboard (`sync.py`).

## What each Confluence change does

| Change | Result | Test (`tests/`) |
|---|---|---|
| Page created | Fetched, chunked, embedded, searchable | `test_created_page_is_loaded` |
| Section added | Only the new section is embedded | `test_added_section_embeds_only_the_new_section` |
| Text edited | Changed chunks re-embedded, unchanged reused, old text gone | `test_edited_text_replaces_only_the_changed_chunk` |
| Section removed | Its chunk disappears from search | `test_removed_section_is_no_longer_searchable` |
| Page deleted or archived | Document inactive, chunks deleted, history kept | `test_deleted_page_leaves_search_but_keeps_its_history` |
| Page restricted | Same as deleted (Confluence hides it from the account) | `test_restricted_page_is_excluded` |
| Page visible again | Indexed again as "restored" | `test_page_visible_again_is_restored` |
| Page moved | Re-chunked with the new breadcrumb (a move adds no version) | `test_moved_page_gets_a_new_breadcrumb` |
| Nothing changed | No page bodies fetched, nothing embedded | `test_unchanged_pages_are_not_fetched_or_embedded_again` |

## Safety rules

- **A failed or partial listing removes nothing.** Any error raises `SourceUnavailable`, the run is marked
  `failed`, and the last good index stays (`test_failed_listing_removes_nothing`,
  `test_unreachable_source_fails_and_keeps_the_index`).
- **Mass removal is blocked.** If more than `max_removal_ratio` (default 50%) of 5 or more pages vanish at once,
  usually a permissions change, the run is `blocked` until `rca sync <id> --allow-mass-removal`.
- **Embedding failure keeps the previous version** (`test_embedding_failure_keeps_the_previous_version`).
- **One sync per source at a time**, using a Postgres advisory lock. A second one returns `skipped`.
- **Freshness before use.** `search --fresh` (or the dashboard checkbox) compares each hit's page version with
  Confluence, re-indexes changed pages, drops deleted ones, and marks hits `unverified` when Confluence can't be
  reached. Hits always carry the page `version` and `indexed_at`.
- Runs left as `running` by a crashed process are marked failed at the start of the next sync.
- **A moved API fails safely.** If Atlassian moves the API and `api:` in `rca.yaml` still has the old paths, the
  sync fails with a hint to update them and removes nothing (`test_a_moved_api_fails_with_a_hint_to_update_rca_yaml`).
  With the new paths in `rca.yaml`, it works again (`test_api_endpoints_come_from_the_config`).

## Files

| Path | Responsibility |
|---|---|
| `connectors/base.py` | `Connector` protocol: `list_items`, `fetch`, `current_versions`. Every future source implements it. |
| `http.py` | `RetryTransport`: retries connection errors and 429/5xx with backoff. Shared by Confluence and Ollama. |
| `connectors/confluence/client.py` | REST API v2 calls, paging, breadcrumbs (retries come from `RetryTransport`, wired in by `make_connector`) |
| `connectors/confluence/convert.py` | Storage XHTML → markdown: code, panels, tables, tasks, links, status |
| `index/chunking.py`, `index/embed.py` | Heading-based chunks; Ollama embeddings |
| `index/indexer.py`, `index/search.py` | Atomic page swap with embedding reuse; hybrid search |
| `sync.py` | Sync run, removals, guards, freshness refresh |
| `status.py`, `runtime.py`, `cli.py`, `web/` | CLI and the dashboard's JSON API on top of the above (the UI is in `frontend/`) |
| `migrations/001_index.sql` | Tables: `sources`, `sync_runs`, `documents`, `document_versions`, `chunks` |

## Decisions

- **Full version listing on every sync, not a CQL `lastmodified` query.** One cheap listing detects changes,
  deletions and permission changes in the same pass, so no separate reconcile job is needed. It also avoids CQL's
  minute precision and time-zone handling. Switch to CQL incremental plus a nightly reconcile only if a space grows
  past about 20,000 pages.
- **Plain SQL with asyncpg, migrations as numbered `.sql` files applied at start-up.** Fewer layers than an ORM and
  Alembic; the queries are readable as written.
- **Chunks store their own vector, and reuse is keyed by sha256 of the chunk text plus the model name.** Changing
  `embed_model` re-embeds everything automatically. The vector size is fixed at 768 in the migration.
- **Hybrid search with reciprocal rank fusion (k=60).** Vectors match meaning; `tsvector` matches exact IDs such
  as `BR-01` that embeddings miss.
- **Storage format is parsed as XML (standard library).** It is XHTML; HTML entities are converted first, and
  malformed pages fall back to plain text instead of failing.
- **Embeddings run on CPU (`embed_on_cpu: true` sends `num_gpu: 0`).** On this machine Ollama crashed loading the
  16-bit model on the GPU through Vulkan ("does not support 16-bit storage"). CPU keeps the GPU free for the chat
  model anyway.
- **Use `127.0.0.1`, not `localhost`.** On Windows, `localhost` tries IPv6 first and every new connection waits
  about 2 s (the tests went from 150 s to 10 s).

## Not done yet

- Scheduled syncs. Until the job queue exists, run `rca sync` from cron or Task Scheduler.
- Confluence webhooks (they need an Atlassian app or an Automation rule calling an endpoint).
- Redaction at ingestion (gitleaks, Presidio). **Don't index spaces that contain secrets yet.**
- Attachments, comments, and a `links` table (page → page, page → Jira key).
- Dashboard login. `rca serve` binds to 127.0.0.1 only.

## Differences from plan.md

- The connector interface is `list_items` / `fetch` / `current_versions`, not `sync(cursor) -> DocEvent`, so the core
  handles diffing and removals once for every source.
- asyncpg and `.sql` migrations instead of SQLAlchemy and Alembic.
