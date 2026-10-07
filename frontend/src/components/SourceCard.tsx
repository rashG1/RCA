import type { Change, ChangeAction, Source, SourceState, SyncRun } from '../api/types'
import { timeAgo } from '../utils/timeAgo'

const STATE_BADGES: Record<SourceState, { text: string; tone: string }> = {
  never: { text: 'Not synced yet', tone: 'muted' },
  running: { text: 'Syncing…', tone: 'info' },
  succeeded: { text: 'Loaded successfully', tone: 'ok' },
  failed: { text: 'Sync failed', tone: 'error' },
  blocked: { text: 'Needs attention', tone: 'warn' },
}

const CHANGE_LABELS: Record<ChangeAction, { text: string; tone: string }> = {
  created: { text: 'Added', tone: 'ok' },
  restored: { text: 'Restored', tone: 'ok' },
  updated: { text: 'Modified', tone: 'info' },
  removed: { text: 'Removed', tone: 'error' },
}

interface Props {
  source: Source
  onSync: () => void
}

/** One knowledge source: its state, counts, what the last sync changed, and the sync history. */
export function SourceCard({ source, onSync }: Props) {
  const badge = STATE_BADGES[source.state]
  const running = source.state === 'running'
  const run = running ? null : source.last_run // while syncing, the previous run's details would be misleading

  return (
    <article className="card">
      <header className="card-header">
        <strong>{source.name}</strong>
        <span className={`badge ${badge.tone}`}>{badge.text}</span>
        <button onClick={onSync} disabled={running}>
          Sync now
        </button>
      </header>

      <p>
        {source.pages} pages · {source.chunks} chunks · last successful sync {timeAgo(source.last_success_at)}
      </p>

      {run?.message && (
        <p className={`message ${source.state === 'failed' ? 'error' : 'warn'}`}>
          {run.message} {source.state === 'failed' && 'Search still uses the last good index.'}
        </p>
      )}

      {run && <LastChanges run={run} />}
      {source.recent_runs.length > 0 && <SyncHistory runs={source.recent_runs} />}
    </article>
  )
}

function LastChanges({ run }: { run: SyncRun }) {
  if (run.changes.length === 0) {
    if (run.status !== 'succeeded') return null
    return (
      <p className="muted">
        No changes in the last sync ({timeAgo(run.finished_at)}): {run.unchanged} pages unchanged.
      </p>
    )
  }
  return (
    <>
      <h3>Changes in the last sync ({timeAgo(run.finished_at)})</h3>
      <ul>
        {run.changes.map((change) => (
          <li key={`${change.action}-${change.external_id}`}>
            <span className={`tag ${CHANGE_LABELS[change.action].tone}`}>{CHANGE_LABELS[change.action].text}</span>{' '}
            {change.title} <span className="muted">{versionText(change)}</span>
          </li>
        ))}
      </ul>
    </>
  )
}

function SyncHistory({ runs }: { runs: SyncRun[] }) {
  return (
    <details>
      <summary>Sync history</summary>
      <table>
        <thead>
          <tr>
            <th>Started</th>
            <th>Trigger</th>
            <th>Status</th>
            <th>Added</th>
            <th>Modified</th>
            <th>Removed</th>
            <th>Unchanged</th>
            <th>Chunks embedded / reused</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr key={run.id}>
              <td>{timeAgo(run.started_at)}</td>
              <td>{run.trigger}</td>
              <td>{run.status}</td>
              <td>{run.created}</td>
              <td>{run.updated}</td>
              <td>{run.removed}</td>
              <td>{run.unchanged}</td>
              <td>
                {run.chunks_embedded} / {run.chunks_reused}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </details>
  )
}

/** "v1 → v2" for an edit, "v1" for a new page, "was v3" for a removed one. */
function versionText(change: Change): string {
  if (change.from_version && change.to_version) return `v${change.from_version} → v${change.to_version}`
  if (change.to_version) return `v${change.to_version}`
  return `was v${change.from_version}`
}
