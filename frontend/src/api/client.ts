import type { SearchResults, Source } from './types'

export function getSources(): Promise<Source[]> {
  return request('/api/sources')
}

export function startSync(sourceId: string): Promise<Source> {
  return request(`/api/sources/${sourceId}/sync`, { method: 'POST' })
}

export function search(query: string, fresh: boolean): Promise<SearchResults> {
  const params = new URLSearchParams({ q: query, fresh: String(fresh) })
  return request(`/api/search?${params}`)
}

/** Fetch JSON. On an error response, throw the backend's message (FastAPI puts it in `detail`). */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : `Request failed with HTTP ${response.status}`
    throw new Error(detail)
  }
  return response.json()
}
