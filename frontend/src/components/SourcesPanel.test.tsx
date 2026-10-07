import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeSource, mockFetch } from '../test/fixtures'
import { SourcesPanel } from './SourcesPanel'

describe('SourcesPanel', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('loads the sources from the API', async () => {
    const fetchMock = mockFetch({ body: [makeSource()] })
    render(<SourcesPanel />)

    expect(await screen.findByText('Loaded successfully')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/api/sources', undefined)
  })

  it('starts a sync when Sync now is clicked', async () => {
    const fetchMock = mockFetch({ body: [makeSource()] }, { status: 202, body: makeSource({ state: 'running' }) })
    render(<SourcesPanel />)

    await userEvent.click(await screen.findByRole('button', { name: 'Sync now' }))
    expect(await screen.findByText('Syncing…')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenLastCalledWith('/api/sources/specs/sync', { method: 'POST' })
  })

  it('reloads every 2 seconds while a sync runs, until it finishes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchMock = mockFetch({ body: [makeSource({ state: 'running' })] }, { body: [makeSource()] })
    render(<SourcesPanel />)
    expect(await screen.findByText('Syncing…')).toBeInTheDocument()

    await act(() => vi.advanceTimersByTimeAsync(2000))
    expect(await screen.findByText('Loaded successfully')).toBeInTheDocument()

    await act(() => vi.advanceTimersByTimeAsync(10_000))
    expect(fetchMock).toHaveBeenCalledTimes(2) // no more requests once nothing is running
  })

  it('shows the error when the API fails', async () => {
    mockFetch({ status: 500, body: { detail: 'PostgreSQL is down' } })
    render(<SourcesPanel />)
    expect(await screen.findByText('PostgreSQL is down')).toBeInTheDocument()
  })
})
