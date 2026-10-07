import { vi } from 'vitest'
import type { SearchHit, Source, SyncRun } from '../api/types'

const NOW = new Date().toISOString()

export function makeRun(overrides: Partial<SyncRun> = {}): SyncRun {
  return {
    id: 1,
    trigger: 'dashboard',
    status: 'succeeded',
    started_at: NOW,
    finished_at: NOW,
    pages_seen: 25,
    created: 0,
    updated: 0,
    unchanged: 25,
    removed: 0,
    chunks_embedded: 0,
    chunks_reused: 0,
    changes: [],
    message: null,
    ...overrides,
  }
}

export function makeSource(overrides: Partial<Source> = {}): Source {
  const run = makeRun()
  return {
    id: 'specs',
    name: 'Confluence · FBZ',
    state: 'succeeded',
    pages: 25,
    chunks: 95,
    last_success_at: NOW,
    last_run: run,
    recent_runs: [run],
    ...overrides,
  }
}

export function makeHit(overrides: Partial<SearchHit> = {}): SearchHit {
  return {
    chunk_id: 7,
    source_id: 'specs',
    external_id: '98337',
    title: 'Business rules',
    heading: 'Rules',
    body: '| BR-01 | Maximum claims per member per calendar day | 3 |',
    url: 'https://example.atlassian.net/wiki/spaces/FBZ/pages/98337',
    version: 2,
    indexed_at: NOW,
    score: 0.0328,
    vector_rank: 1,
    keyword_rank: 2,
    freshness: 'not checked',
    checked_at: null,
    ...overrides,
  }
}

/** Replace fetch: each call gets the next response in the list. Returns the mock to check the calls. */
export function mockFetch(...responses: { status?: number; body: unknown }[]) {
  const fetchMock = vi.fn()
  for (const { status = 200, body } of responses) {
    fetchMock.mockResolvedValueOnce({ ok: status < 400, status, json: async () => body })
  }
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}
