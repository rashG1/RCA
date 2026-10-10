# Excel test specs (OneDrive or a local folder)

Reads E2E test specifications from an Excel workbook and returns the rows for the tests that failed. The workbook
can live in **OneDrive/SharePoint** (the kind edited in `excel.cloud.microsoft`, read through Microsoft Graph) or in
a **local folder** on the machine running the bot. Both are offered in the dashboard's picker; configure either or
both.

**Live, not indexed.** Nothing is embedded or copied into `documents`/`chunks`. An investigation asks for the rows
of the tests that failed, and only those rows are read, so a 29-sheet workbook is never bulk-loaded.

## Setting it up (once)

**1. Register a free app.** No Azure subscription, no credit card, no admin: sign in to
[portal.azure.com](https://portal.azure.com) with your normal Microsoft account, then **App registrations → New
registration**:

| Field | Value |
|---|---|
| Supported account types | *Personal Microsoft accounts only* (or the option that includes them) |
| Redirect URI | type **Web**, value `http://localhost:8000/api/excel/callback` |
| Certificates & secrets | **New client secret** → copy the value |
| API permissions | Microsoft Graph → **Delegated** → `Files.Read.All`, `offline_access`, `User.Read` |

**2. Fill in `.env`** (see `.env.example`): `MS_CLIENT_ID`, `MS_CLIENT_SECRET`, `MS_TENANT=common`,
`MS_REDIRECT_URI`.

**3. Uncomment the `excel_specs` source in `rca.yaml`**, then `uv run rca serve` and open the dashboard.

### Local files instead (no Azure app at all)

Set `local_dir` on the source and skip the whole app registration:

```yaml
  - id: excel_specs
    type: excel
    local_dir: examples/freebyzone/excel   # the only folder the dashboard may list and read
```

The browser never sends a path, so nothing outside that folder can be read — a name that escapes it is refused.
A local-only source needs no sign-in, so its first state is "Pick a workbook" rather than "Not connected".

## Using it

The dashboard walks through four states, shown as a badge on the source card:

| State | What to do |
|---|---|
| **Not connected** | Click **Connect Microsoft**, sign in, and you're returned to the dashboard |
| **Pick a workbook** | Choose from your OneDrive files, files shared with you, and the local folder — one list, each entry labelled with where it came from |
| **Choose columns** | One card per sheet layout: tick the columns the bot should read and pick the test-ID column |
| **Ready** | Use **Try a lookup** with some test IDs to check the choices |

**Why layouts, not sheets:** test specs differ per product, even inside one company, so discovery hashes each
sheet's header row into a signature and groups sheets that share one. A 29-sheet workbook with two layouts shows
**two** cards, not 29. Rediscovering keeps the choices you already made.

A layout with no test-ID column is skipped, so you can leave sheets the bot shouldn't read unconfigured.

## How a lookup stays cheap

Two round trips serve up to 20 failing tests:

1. **Find the rows.** Read just the test-ID column of each configured sheet, and build an id → row map. The map is
   cached in memory and thrown away only when Graph reports the file's `lastModifiedDateTime` changed, so an
   unedited workbook re-reads nothing.
2. **Read the rows.** Fetch exactly the matching rows through Graph's `$batch` endpoint, 20 per call.

Header discovery is batched the same way: 29 sheets cost 2 calls, not 29.

## Files

| Path | Responsibility |
|---|---|
| `graph.py` | Delegated OAuth (authorize URL, code exchange, silent refresh), `$batch`, workbook listing |
| `workbooks.py` | The `Workbook` protocol and its two implementations: Graph ranges, and a local file via openpyxl |
| `sheets.py` | Header signatures, grouping sheets into layouts, A1 addresses, row → markdown |
| `source.py` | Discovery, the stored column choices, and the batched `lookup(test_ids)` |
| `migrations/002_excel.sql` | `ms_credentials`, `excel_workbooks`, `excel_layouts` |
| `web/app.py` | The `/api/excel/...` endpoints the dashboard drives |
| `frontend/src/components/ExcelPanel.tsx`, `LayoutCard.tsx` | The UI |

## Which test covers what

| Behaviour | Test |
|---|---|
| Sheets with the same headers share a layout; 29 sheets → 2 cards | `test_sheets_with_the_same_headers_share_one_layout`, `test_picking_a_workbook_groups_29_sheets_into_2_layouts` |
| Discovery costs 2 batched calls, not 29 | `test_discovery_reads_headers_in_two_batched_calls` |
| A repeat lookup re-reads nothing | `test_a_second_lookup_reuses_the_cached_id_map` |
| Editing the workbook rebuilds the cached map | `test_editing_the_workbook_rebuilds_the_id_map` |
| Only the selected columns reach the bot | `test_a_row_becomes_readable_markdown`, `test_lookup_returns_only_the_rows_for_the_failed_tests` |
| Layouts without a test-ID column are skipped | `test_lookup_skips_layouts_without_an_id_column` |
| A spent sign-in asks for a reconnect (409), not a retry | `test_an_expired_sign_in_asks_the_user_to_reconnect`, `test_an_expired_sign_in_is_reported_as_needing_reconnection` |
| A local workbook needs no sign-in, and is grouped and looked up the same way | `test_a_local_folder_needs_no_sign_in`, `test_a_local_workbook_is_grouped_and_looked_up` |
| A local edit is noticed by timestamp | `test_editing_a_local_workbook_is_picked_up` |
| A path escaping `local_dir` is refused | `test_a_file_outside_the_folder_is_refused` |
| OneDrive being down still leaves local files listed | `test_local_files_still_listed_when_onedrive_fails` |
| A forged OAuth callback is rejected | `test_a_forged_callback_is_rejected` |
| Bad column choices are refused | `test_a_column_that_is_not_in_the_sheet_is_rejected`, `test_the_id_column_must_be_selected` |

`tests/excel_fakes.py` is an in-memory Graph over `httpx.MockTransport`, with a 29-sheet two-layout workbook. It
records every request, so tests assert the number of round trips, not just the results. Nothing touches the network.

## Decisions

- **Delegated sign-in, not app-only auth.** A personal Microsoft account can't use the client-credentials grant for
  its own OneDrive. One delegated path covers personal *and* work accounts (`MS_TENANT=common`) and needs no admin
  consent. The refresh token is stored in Postgres, never in `.env`.
- **No `msal` dependency.** The token exchange is one `httpx` POST; `msal` would add a library for that single call.
- **One `Workbook` protocol, two implementations.** Layouts, column choices and lookup don't know where the cells
  come from: Graph reads ranges in batches, and a local file is parsed once with openpyxl and kept in memory until
  its timestamp changes. Adding a third storage would mean one more implementation and nothing else.
- **`local_dir` is a boundary, not a convenience.** The dashboard lists that folder and resolves names inside it,
  so a browser can't ask the bot to read an arbitrary file.
- **Live, not synced.** The sheet changes daily and only a handful of rows matter per investigation, so indexing the
  whole workbook would re-embed thousands of unchanged rows for nothing. The cost of being live is that specs aren't
  semantically searchable — acceptable, because lookup is by exact test ID.
- **Column choices in Postgres, not `rca.yaml`.** Layouts are discovered at runtime and differ per sheet, so the
  dashboard owns them. `rca.yaml` holds only the connection.
- **A row's content is its own version.** Spreadsheet rows have no version number, so nothing pretends otherwise:
  the file's `lastModifiedDateTime` decides when the cached row map is stale.
- **Graph endpoints are config** (`api:` in `rca.yaml`), like the Confluence connector's, so a moved endpoint is a
  config change.

## Not done yet

- **Nothing calls `lookup()` automatically.** The investigation pipeline (M3) doesn't exist yet, so today the rows
  are fetched from the dashboard or `GET /api/excel/{id}/lookup`.
- **The `links` table** (plan.md §1) isn't built, so a row isn't joined to its Confluence requirement or Jira issue
  yet; `lookup` matches on the test ID directly.
- Only the first `max_rows` rows of a sheet are scanned (5000 by default, set per source in `rca.yaml`).
- Excel Tables (named ranges) aren't used; the header row is read positionally (`header_row`, default 1).
- One workbook per source. Point a second source at another workbook if you need two.
