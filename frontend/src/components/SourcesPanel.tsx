import { useCallback, useEffect, useState } from 'react'
import { getSources, startSync } from '../api/client'
import type { Source } from '../api/types'
import { SourceCard } from './SourceCard'

const POLL_INTERVAL_MS = 2000

/** Loads every source, reloads them while a sync is running, and starts a sync when asked. */
export function SourcesPanel() {
  const [sources, setSources] = useState<Source[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setSources(await getSources())
      setError(null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  // Poll only while a sync is running, so an idle dashboard sends no requests.
  const syncing = sources?.some((source) => source.state === 'running') ?? false
  useEffect(() => {
    if (!syncing) return
    const timer = setInterval(load, POLL_INTERVAL_MS)
    return () => clearInterval(timer)
  }, [syncing, load])

  async function handleSync(sourceId: string) {
    try {
      const updated = await startSync(sourceId)
      setSources((current) => current?.map((source) => (source.id === sourceId ? updated : source)) ?? null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <>
      {error && <p className="message error">{error}</p>}
      {sources === null && !error && <p className="muted">Loading…</p>}
      {sources?.length === 0 && <p className="muted">No sources in rca.yaml.</p>}
      {sources?.map((source) => (
        <SourceCard key={source.id} source={source} onSync={() => handleSync(source.id)} />
      ))}
    </>
  )
}
