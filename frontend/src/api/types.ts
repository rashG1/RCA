// The JSON the backend returns. Keep in step with src/rca/web/schemas.py.

export type SourceState = 'never' | 'running' | 'succeeded' | 'failed' | 'blocked'

export type ChangeAction = 'created' | 'restored' | 'updated' | 'removed'

export interface Change {
  action: ChangeAction
  external_id: string
  title: string
  from_version: number | null
  to_version: number | null
}

export interface SyncRun {
  id: number
  trigger: string
  status: string
  started_at: string
  finished_at: string | null
  pages_seen: number
  created: number
  updated: number
  unchanged: number
  removed: number
  chunks_embedded: number
  chunks_reused: number
  changes: Change[]
  message: string | null
}

export interface Source {
  id: string
  name: string
  state: SourceState
  pages: number
  chunks: number
  last_success_at: string | null
  last_run: SyncRun | null
  recent_runs: SyncRun[]
}

export type Freshness = 'not checked' | 'current' | 'refreshed' | 'removed' | 'unverified'

export interface SearchHit {
  chunk_id: number
  source_id: string
  external_id: string
  title: string
  heading: string
  body: string
  url: string
  version: number
  indexed_at: string
  score: number
  vector_rank: number | null
  keyword_rank: number | null
  freshness: Freshness
  checked_at: string | null
}

export interface SearchResults {
  query: string
  fresh: boolean
  hits: SearchHit[]
}

// --- Excel test specs, read live from Microsoft Graph ---

export type ExcelState = 'not connected' | 'no workbook' | 'needs columns' | 'ready'

export interface ExcelLayout {
  signature: string
  sheets: string[] // every sheet sharing this column layout
  headers: string[]
  selected: string[]
  id_column: string | null
  configured: boolean
}

export interface Workbook {
  storage: WorkbookStorage
  item_id: string // the Graph item id, or the file name inside the source's local folder
  name: string
  web_url: string
  last_modified: string | null
}

export interface ExcelSourceState {
  id: string
  state: ExcelState
  account: string | null
  workbook: Workbook | null
  layouts: ExcelLayout[]
  onedrive_available: boolean
  local_dir: string | null
}

export interface SpecRow {
  test_id: string
  sheet: string
  row: number
  markdown: string
  url: string
  checked_at: string
}

export type WorkbookStorage = 'onedrive' | 'local'

export interface WorkbookChoices {
  workbooks: Workbook[]
  onedrive_error: string | null // why the OneDrive half is missing, if it failed
}

// --- A failing test's evidence ---

export interface FailureEvidence {
  test_ids: string[]
  ids_by_kind: Record<string, string[]>
  query: string
  spec_rows: SpecRow[] // the test's own specification, from Excel
  hits: SearchHit[] // the product spec, from the index
  notes: string[] // why a source contributed nothing, when it didn't
  gathered_at: string | null
}
