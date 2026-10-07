# Dashboard (React)

The RCA bot's web page. For each knowledge source it shows:
- whether the last sync worked ("Loaded successfully", "Sync failed", "Needs attention")
- what it added, modified or removed
- the sync history and a **Sync now** button

It also has a search box to check what was loaded.

## Run it

```bash
npm install           # once
npm run build         # writes the app into ../src/rca/web/static
uv run rca serve      # (from the repo root) dashboard and API at http://127.0.0.1:8000
```

While changing the UI, run both of these and open http://127.0.0.1:5173. The page reloads on every save, and
`/api` calls are forwarded to the backend.

```bash
uv run rca serve      # terminal 1, the API on port 8000
npm run dev           # terminal 2, in frontend/
```

Checks: `npm run check` (TypeScript, then the tests).

## Folders

```
src/
  main.tsx                 starts React
  App.tsx                  the page: Knowledge sources, then Search
  index.css                all styles; colours are CSS variables with a dark-mode set
  api/types.ts             the JSON the backend returns (mirrors src/rca/web/schemas.py)
  api/client.ts            getSources, startSync, search: plain fetch
  components/
    SourcesPanel.tsx       loads sources, starts syncs, polls every 2 s while one is running
    SourceCard.tsx         one source: state, counts, changes, history (display only)
    SearchPanel.tsx        search form and results with freshness labels
  utils/timeAgo.ts         "5 min ago"
  test/                    setup, sample data and a fetch stub for tests
```

Tests sit next to the file they test (`SourceCard.test.tsx`).

| Test | Covers |
|---|---|
| `SourceCard.test.tsx` | Every state, the change list with versions, Sync now disabled while syncing |
| `SourcesPanel.test.tsx` | Loading, starting a sync, polling only while running, API errors |
| `SearchPanel.test.tsx` | Hits with version and freshness, no matches, backend errors |
| `timeAgo.test.ts` | Time formatting |

## Decisions

- **React + Vite, not Next.js.** It's one internal page, so it doesn't need server-side rendering or search-engine
  visibility. Vite builds static files that FastAPI serves, so there's still one server and one command. Next.js
  would add a second (Node.js) server next to FastAPI.
- **Only React's built-in state (`useState`, `useEffect`) and `fetch`.** There are three components and three API
  calls, so a state or data-fetching library would add more to learn than it saves.
- **Polling, not live updates from the server.** The panel asks every 2 s, only while a sync is running. That's
  simple, and an idle page sends no requests.
- **One plain CSS file**, with colours as variables. No CSS framework to learn.
- **TypeScript.** `api/types.ts` describes the backend's JSON, so a renamed field shows up as a compile error, not
  as a blank on the page.
- **Tests stub `fetch`** (see `test/fixtures.ts`), so they need no backend and run in a few seconds.

## Rules for changes

- When `src/rca/web/schemas.py` changes, change `api/types.ts` the same way.
- Keep data loading in the panels, and keep cards display-only (props in, markup out).
- Put new colours in the variables at the top of `index.css`.

## Not done yet

- Login. `rca serve` listens only on 127.0.0.1.
- Showing the diff of a modified page (the backend already keeps every version).
