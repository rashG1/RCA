import { useState } from 'react'
import type { ExcelLayout } from '../api/types'

const SHEETS_SHOWN = 4

interface Props {
  layout: ExcelLayout
  onSave: (selected: string[], idColumn: string | null) => Promise<void>
}

/** One column layout: which sheets share it, which columns to read, and which column holds the test id. */
export function LayoutCard({ layout, onSave }: Props) {
  const [selected, setSelected] = useState<string[]>(layout.selected)
  const [idColumn, setIdColumn] = useState<string | null>(layout.id_column)
  const [saving, setSaving] = useState(false)

  // Keep the columns in sheet order, however they were ticked.
  function toggle(column: string) {
    const next = layout.headers.filter((header) =>
      header === column ? !selected.includes(column) : selected.includes(header),
    )
    setSelected(next)
    if (idColumn && !next.includes(idColumn)) setIdColumn(null)
  }

  function selectAll() {
    setSelected(selected.length === layout.headers.length ? [] : layout.headers)
  }

  async function save() {
    setSaving(true)
    try {
      await onSave(selected, idColumn)
    } finally {
      setSaving(false)
    }
  }

  const extra = layout.sheets.length - SHEETS_SHOWN
  return (
    <article className="card">
      <header className="card-header">
        <strong>
          {layout.sheets.length} {layout.sheets.length === 1 ? 'sheet' : 'sheets'}
        </strong>
        {layout.configured ? (
          <span className="badge ok">Reading {layout.selected.length} columns</span>
        ) : (
          <span className="badge warn">Not set up</span>
        )}
      </header>

      <p className="meta">
        {layout.sheets.slice(0, SHEETS_SHOWN).join(', ')}
        {extra > 0 && ` and ${extra} more`}
      </p>

      <h3>Columns to read</h3>
      <ul className="columns">
        {layout.headers.map((header) => (
          <li key={header}>
            <label>
              <input type="checkbox" checked={selected.includes(header)} onChange={() => toggle(header)} /> {header}
            </label>
          </li>
        ))}
      </ul>

      <form
        className="search-form"
        onSubmit={(event) => {
          event.preventDefault()
          void save()
        }}
      >
        <button type="button" onClick={selectAll}>
          {selected.length === layout.headers.length ? 'Clear all' : 'Select all'}
        </button>
        <label>
          Test ID column{' '}
          <select value={idColumn ?? ''} onChange={(event) => setIdColumn(event.target.value || null)}>
            <option value="">— none, skip these sheets —</option>
            {selected.map((column) => (
              <option key={column} value={column}>
                {column}
              </option>
            ))}
          </select>
        </label>
        <button disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
      </form>
    </article>
  )
}
