import { type FormEvent, useCallback, useEffect, useState } from 'react'
import {
  ApiError,
  chooseWorkbook,
  getExcelSources,
  getSignInUrl,
  getWorkbooks,
  lookupSpecs,
  saveColumns,
} from '../api/client'
import type { ExcelSourceState, SpecRow, Workbook } from '../api/types'
import { timeAgo } from '../utils/timeAgo'
import { LayoutCard } from './LayoutCard'

/** Excel test specs: connect the Microsoft account, pick a workbook, choose columns, try a lookup. */
export function ExcelPanel() {
  const [sources, setSources] = useState<ExcelSourceState[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  // The sign-in callback redirects back here with the outcome in the URL, so show it rather than failing silently.
  const [signIn, setSignIn] = useState(() => readSignInOutcome())

  const load = useCallback(async () => {
    try {
      setSources(await getExcelSources())
      setError(null)
    } catch (e) {
      setError(message(e))
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  if (error) return <p className="message error">{error}</p>
  if (sources === null) return <p className="muted">Loading…</p>
  if (sources.length === 0) return <p className="muted">No excel sources in rca.yaml.</p>
  return (
    <>
      {signIn && (
        <p className={`message ${signIn.ok ? 'ok' : 'error'}`}>
          {signIn.text} <button onClick={() => setSignIn(null)}>Dismiss</button>
        </p>
      )}
      {sources.map((source) => (
        <ExcelSourceCard key={source.id} source={source} onChange={load} />
      ))}
    </>
  )
}

function ExcelSourceCard({ source, onChange }: { source: ExcelSourceState; onChange: () => void }) {
  // 409 from the API means the stored sign-in is spent, so offer a reconnect rather than a retry.
  const [error, setError] = useState<{ text: string; reconnect: boolean } | null>(null)
  const [busy, setBusy] = useState(false)

  async function run(action: () => Promise<unknown>) {
    setBusy(true)
    setError(null)
    try {
      await action()
      onChange()
    } catch (e) {
      setError({ text: message(e), reconnect: e instanceof ApiError && e.status === 409 })
    } finally {
      setBusy(false)
    }
  }

  async function connect() {
    const { url } = await getSignInUrl(source.id)
    window.location.href = url // Microsoft signs the user in, then returns to /api/excel/callback
  }

  const needsReconnect = error?.reconnect ?? false
  return (
    <article className="card">
      <header className="card-header">
        <strong>{source.id}</strong>
        <StateBadge state={source.state} />
        {source.account && <span className="meta">{source.account}</span>}
        {(source.state === 'not connected' || needsReconnect) && (
          <button onClick={() => void run(connect)} disabled={busy}>
            Connect Microsoft
          </button>
        )}
      </header>

      {error && <p className="message error">{error.text}</p>}

      {source.workbook && (
        <p>
          <a href={source.workbook.web_url} target="_blank" rel="noopener noreferrer">
            {source.workbook.name}
          </a>{' '}
          <span className="meta">· edited {timeAgo(source.workbook.last_modified)}</span>
        </p>
      )}

      {source.state === 'no workbook' && (
        <WorkbookPicker sourceId={source.id} onPick={(itemId) => run(() => chooseWorkbook(source.id, itemId))} />
      )}

      {source.layouts.length > 0 && (
        <>
          <h3>Sheet layouts</h3>
          <p className="muted">
            Sheets with the same columns are grouped, so you set them up once. Pick the columns the bot should read
            and say which one holds the test ID.
          </p>
          {source.layouts.map((layout) => (
            <LayoutCard
              key={layout.signature}
              layout={layout}
              onSave={(selected, idColumn) =>
                run(() => saveColumns(source.id, layout.signature, selected, idColumn))
              }
            />
          ))}
        </>
      )}

      {source.state === 'ready' && <LookupPreview sourceId={source.id} />}
    </article>
  )
}

function StateBadge({ state }: { state: ExcelSourceState['state'] }) {
  const tone = { 'not connected': 'muted', 'no workbook': 'info', 'needs columns': 'warn', ready: 'ok' }[state]
  const text = {
    'not connected': 'Not connected',
    'no workbook': 'Pick a workbook',
    'needs columns': 'Choose columns',
    ready: 'Ready',
  }[state]
  return <span className={`badge ${tone}`}>{text}</span>
}

function WorkbookPicker({ sourceId, onPick }: { sourceId: string; onPick: (itemId: string) => void }) {
  const [workbooks, setWorkbooks] = useState<Workbook[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getWorkbooks(sourceId)
      .then(setWorkbooks)
      .catch((e) => setError(message(e)))
  }, [sourceId])

  if (error) return <p className="message error">{error}</p>
  if (workbooks === null) return <p className="muted">Looking for Excel files…</p>
  if (workbooks.length === 0) return <p className="muted">No .xlsx files found in your OneDrive or shared with you.</p>
  return (
    <ul>
      {workbooks.map((workbook) => (
        <li key={workbook.item_id}>
          <button onClick={() => onPick(workbook.item_id)}>Use</button> {workbook.name}{' '}
          <span className="meta">edited {timeAgo(workbook.last_modified)}</span>
        </li>
      ))}
    </ul>
  )
}

/** Try the batched lookup an investigation will use, to check the column choices are right. */
function LookupPreview({ sourceId }: { sourceId: string }) {
  const [ids, setIds] = useState('')
  const [rows, setRows] = useState<SpecRow[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      setRows(await lookupSpecs(sourceId, ids.split(',')))
    } catch (e) {
      setRows(null)
      setError(message(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <h3>Try a lookup</h3>
      <form className="search-form" onSubmit={submit}>
        <input
          type="search"
          aria-label="Test IDs"
          placeholder="E2E-FRB-04, E2E-AUTH-01"
          required
          value={ids}
          onChange={(event) => setIds(event.target.value)}
        />
        <button disabled={busy}>{busy ? 'Reading…' : 'Look up'}</button>
      </form>
      {error && <p className="message error">{error}</p>}
      {rows?.length === 0 && <p className="muted">No rows matched those IDs.</p>}
      {rows?.map((row) => (
        <div key={`${row.sheet}-${row.row}`}>
          <div className="meta">
            {row.test_id} · {row.sheet} row {row.row} · read {timeAgo(row.checked_at)}
          </div>
          <pre className="snippet">{row.markdown}</pre>
        </div>
      ))}
    </>
  )
}

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/** Read `?excel=connected` or `?excel_error=…` left by the sign-in callback, then clean up the address bar. */
function readSignInOutcome(): { ok: boolean; text: string } | null {
  const params = new URLSearchParams(window.location.search)
  const failure = params.get('excel_error')
  const connected = params.get('excel')
  if (!failure && !connected) return null
  window.history.replaceState({}, '', window.location.pathname)
  return failure
    ? { ok: false, text: `Microsoft sign-in failed: ${failure}` }
    : { ok: true, text: 'Microsoft account connected.' }
}
