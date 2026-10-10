import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { FailureEvidence } from '../api/types'
import { makeHit, mockFetch } from '../test/fixtures'
import { FailurePanel } from './FailurePanel'

const NOW = new Date().toISOString()

function evidence(overrides: Partial<FailureEvidence> = {}): FailureEvidence {
  return {
    test_ids: ['E2E-FRB-04'],
    ids_by_kind: { test_case: ['E2E-FRB-04'], rule: ['BR-01'] },
    query: 'E2E-FRB-04 BR-01 expect(received).toBeVisible()',
    spec_rows: [
      {
        test_id: 'E2E-FRB-04',
        sheet: 'Freebies',
        row: 5,
        markdown: '## E2E-FRB-04\n\n**Title:** The fourth claim in one day is blocked',
        url: '#',
        checked_at: NOW,
      },
    ],
    hits: [makeHit({ title: 'Business rules', heading: 'Rules' })],
    notes: [],
    gathered_at: NOW,
    ...overrides,
  }
}

describe('FailurePanel', () => {
  it('shows the test spec and the product spec for a pasted failure', async () => {
    const fetchMock = mockFetch({ body: evidence() })
    render(<FailurePanel />)

    await userEvent.type(screen.getByRole('textbox', { name: 'Test failure' }), 'E2E-FRB-04 failed')
    await userEvent.click(screen.getByRole('button', { name: 'Gather evidence' }))

    expect(await screen.findByText(/The fourth claim in one day is blocked/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Business rules' })).toBeInTheDocument()
    expect(screen.getByText('Freebies row 5', { exact: false })).toBeInTheDocument()

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/api/failures/evidence')
    expect(JSON.parse(init.body)).toEqual({ text: 'E2E-FRB-04 failed', limit: 5 })
  })

  it('lists the IDs it recognised, by kind', async () => {
    mockFetch({ body: evidence() })
    render(<FailurePanel />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Test failure' }), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Gather evidence' }))

    expect(await screen.findByText('test case:')).toBeInTheDocument()
    expect(screen.getByText('rule:')).toBeInTheDocument()
    expect(screen.getByText('BR-01')).toBeInTheDocument()
  })

  it('fills the box from an example, so the page can be tried without a real run', async () => {
    mockFetch({ body: evidence() })
    render(<FailurePanel />)

    await userEvent.click(screen.getByRole('button', { name: /Daily claim limit/ }))
    const box = screen.getByRole('textbox', { name: 'Test failure' }) as HTMLTextAreaElement
    expect(box.value).toContain('E2E-FRB-04')
    expect(box.value).toContain('claim-limit.spec.ts')
  })

  it('passes on a note when a source contributed nothing', async () => {
    mockFetch({
      body: evidence({ spec_rows: [], notes: ['No spreadsheet row for E2E-FRB-04.'] }),
    })
    render(<FailurePanel />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Test failure' }), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Gather evidence' }))

    expect(await screen.findByText('No spreadsheet row for E2E-FRB-04.')).toBeInTheDocument()
    expect(screen.getByText('No matching spreadsheet row.')).toBeInTheDocument()
  })

  it('says when nothing was recognised at all', async () => {
    mockFetch({ body: evidence({ test_ids: [], ids_by_kind: {}, spec_rows: [], hits: [] }) })
    render(<FailurePanel />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Test failure' }), 'something broke')
    await userEvent.click(screen.getByRole('button', { name: 'Gather evidence' }))

    expect(await screen.findByText('No IDs were found in that text.')).toBeInTheDocument()
    expect(screen.getByText('Nothing matched in the indexed documents.')).toBeInTheDocument()
  })

  it('shows the error when the request fails', async () => {
    mockFetch({ status: 503, body: { detail: "Ollama isn't reachable" } })
    render(<FailurePanel />)
    await userEvent.type(screen.getByRole('textbox', { name: 'Test failure' }), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Gather evidence' }))

    await waitFor(() => expect(screen.getByText("Ollama isn't reachable")).toBeInTheDocument())
  })
})
