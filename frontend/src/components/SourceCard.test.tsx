import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeRun, makeSource } from '../test/fixtures'
import { SourceCard } from './SourceCard'

describe('SourceCard', () => {
  it('shows a successful load with counts and every page that changed', () => {
    const run = makeRun({
      changes: [
        { action: 'updated', external_id: '5', title: 'Runbook', from_version: 1, to_version: 2 },
        { action: 'created', external_id: '6', title: 'Events', from_version: null, to_version: 1 },
        { action: 'removed', external_id: '4', title: 'Deals', from_version: 3, to_version: null },
      ],
    })
    render(<SourceCard source={makeSource({ last_run: run, recent_runs: [run] })} onSync={vi.fn()} />)

    expect(screen.getByText('Loaded successfully')).toBeInTheDocument()
    expect(screen.getByText('25 pages · 95 chunks · last successful sync just now')).toBeInTheDocument()
    const changes = within(screen.getByRole('list')).getAllByRole('listitem')
    expect(changes.map((item) => item.textContent)).toEqual([
      'Modified Runbook v1 → v2',
      'Added Events v1',
      'Removed Deals was v3',
    ])
  })

  it('says when the last sync changed nothing', () => {
    render(<SourceCard source={makeSource()} onSync={vi.fn()} />)
    expect(screen.getByText('No changes in the last sync (just now): 25 pages unchanged.')).toBeInTheDocument()
  })

  it('explains a failed sync and that search still works', () => {
    const run = makeRun({ status: 'failed', message: 'Confluence is unreachable: offline' })
    render(<SourceCard source={makeSource({ state: 'failed', last_run: run, recent_runs: [run] })} onSync={vi.fn()} />)

    expect(screen.getByText('Sync failed')).toBeInTheDocument()
    expect(screen.getByText(/Confluence is unreachable: offline/)).toHaveTextContent(
      'Search still uses the last good index.',
    )
  })

  it('asks for attention when a sync was blocked', () => {
    const run = makeRun({ status: 'blocked', message: '4 of 5 pages are no longer visible' })
    render(<SourceCard source={makeSource({ state: 'blocked', last_run: run, recent_runs: [run] })} onSync={vi.fn()} />)

    expect(screen.getByText('Needs attention')).toBeInTheDocument()
    expect(screen.getByText(/4 of 5 pages are no longer visible/)).toBeInTheDocument()
  })

  it('shows a source that was never synced', () => {
    const source = makeSource({ state: 'never', pages: 0, chunks: 0, last_success_at: null, last_run: null, recent_runs: [] })
    render(<SourceCard source={source} onSync={vi.fn()} />)

    expect(screen.getByText('Not synced yet')).toBeInTheDocument()
    expect(screen.getByText('0 pages · 0 chunks · last successful sync never')).toBeInTheDocument()
    expect(screen.queryByText('Sync history')).not.toBeInTheDocument()
  })

  it('disables Sync now while a sync is running', () => {
    render(<SourceCard source={makeSource({ state: 'running' })} onSync={vi.fn()} />)
    expect(screen.getByText('Syncing…')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Sync now' })).toBeDisabled()
  })

  it('calls onSync when Sync now is clicked', async () => {
    const onSync = vi.fn()
    render(<SourceCard source={makeSource()} onSync={onSync} />)
    await userEvent.click(screen.getByRole('button', { name: 'Sync now' }))
    expect(onSync).toHaveBeenCalledOnce()
  })
})
