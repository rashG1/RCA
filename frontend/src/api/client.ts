import type {
  ExcelLayout,
  ExcelSourceState,
  FailureEvidence,
  SearchResults,
  Source,
  SpecRow,
  WorkbookChoices,
  WorkbookStorage,
} from './types'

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

/** An error response. `status` lets the UI treat "sign in again" (409) differently from a transient failure. */
export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message)
  }
}

/** Fetch JSON. On an error response, throw the backend's message (FastAPI puts it in `detail`). */
async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const detail = typeof body?.detail === 'string' ? body.detail : `Request failed with HTTP ${response.status}`
    throw new ApiError(detail, response.status)
  }
  return response.json()
}

// --- Excel test specs ---

export function getExcelSources(): Promise<ExcelSourceState[]> {
  return request('/api/excel')
}

export function getSignInUrl(sourceId: string): Promise<{ url: string }> {
  return request(`/api/excel/${sourceId}/sign-in`)
}

export function getWorkbooks(sourceId: string): Promise<WorkbookChoices> {
  return request(`/api/excel/${sourceId}/workbooks`)
}

/** Remember the chosen workbook and discover its sheet layouts in one step. */
export function chooseWorkbook(
  sourceId: string,
  itemId: string,
  storage: WorkbookStorage,
): Promise<ExcelLayout[]> {
  const params = new URLSearchParams({ item_id: itemId, storage })
  return request(`/api/excel/${sourceId}/workbook?${params}`, { method: 'POST' })
}

export function saveColumns(
  sourceId: string,
  signature: string,
  selected: string[],
  idColumn: string | null,
): Promise<ExcelLayout> {
  return request(`/api/excel/${sourceId}/layouts/${signature}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ selected, id_column: idColumn }),
  })
}

export function lookupSpecs(sourceId: string, testIds: string[]): Promise<SpecRow[]> {
  return request(`/api/excel/${sourceId}/lookup?${new URLSearchParams({ ids: testIds.join(',') })}`)
}

/** The deterministic evidence for a pasted test failure: its spec row and the product docs it depends on. */
export function gatherEvidence(text: string, limit = 5): Promise<FailureEvidence> {
  return request('/api/failures/evidence', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text, limit }),
  })
}
