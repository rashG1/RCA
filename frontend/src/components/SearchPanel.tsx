import { type FormEvent, useState } from 'react'
import { search } from '../api/client'
import type { Freshness, SearchHit } from '../api/types'
import { timeAgo } from '../utils/timeAgo'

const FRESHNESS_TONES: Record<Freshness, string> = {
  'not checked': 'muted',
  current: 'ok',
  refreshed: 'info',
  removed: 'error',
  unverified: 'warn',
}

/** Ask a question and see which indexed sections match, to check what was loaded. */
export function SearchPanel() {
  const [query, setQuery] = useState('')
  const [fresh, setFresh] = useState(false)
  const [hits, setHits] = useState<SearchHit[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function handleSubmit(event: FormEvent) {
    event.preventDefault()
    setSearching(true)
    setError(null)
    try {
      setHits((await search(query, fresh)).hits)
    } catch (e) {
      setHits(null)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSearching(false)
    }
  }

  return (
    <>
      <p className="muted">Ask about something in your documents to check it was loaded.</p>
      <form className="search-form" onSubmit={handleSubmit}>
        <input
          type="search"
          aria-label="Question"
          placeholder="e.g. How many freebies can a member claim per day?"
          required
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <label>
          <input type="checkbox" checked={fresh} onChange={(event) => setFresh(event.target.checked)} /> Check
          results against the source now
        </label>
        <button disabled={searching}>{searching ? 'Searching…' : 'Search'}</button>
      </form>

      {error && <p className="message error">{error}</p>}
      {hits?.length === 0 && <p className="muted">No matches.</p>}
      {hits && hits.length > 0 && (
        <ol className="hits">
          {hits.map((hit) => (
            <HitItem key={hit.chunk_id} hit={hit} />
          ))}
        </ol>
      )}
    </>
  )
}

function HitItem({ hit }: { hit: SearchHit }) {
  return (
    <li>
      <a href={hit.url} target="_blank" rel="noopener noreferrer">
        {hit.title}
      </a>{' '}
      <span className="muted">› {hit.heading}</span>
      <div className="meta">
        v{hit.version} · indexed {timeAgo(hit.indexed_at)} ·{' '}
        <span className={FRESHNESS_TONES[hit.freshness]}>{hit.freshness}</span> · score {hit.score.toFixed(4)}{' '}
        (meaning #{hit.vector_rank ?? '–'}, keywords #{hit.keyword_rank ?? '–'})
      </div>
      <pre className="snippet">{hit.body}</pre>
    </li>
  )
}
