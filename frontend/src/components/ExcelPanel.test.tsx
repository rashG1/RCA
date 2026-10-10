import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ExcelLayout, ExcelSourceState } from '../api/types'
import { mockFetch } from '../test/fixtures'
import { ExcelPanel } from './ExcelPanel'

const SPEC_LAYOUT: ExcelLayout = {
  signature: 'aaa111',
  sheets: ['Login', 'Cart', 'Checkout', 'Payments', 'Orders'],
  headers: ['Test ID', 'Scenario', 'Steps', 'Owner'],
  selected: [],
  id_column: null,
  configured: false,
}

const ADMIN_LAYOUT: ExcelLayout = {
  signature: 'bbb222',
  sheets: Array.from({ length: 24 }, (_, i) => `Admin_${String(i + 1).padStart(2, '0')}`),
  headers: ['TC_ID', 'Description', 'Priority'],
  selected: [],
  id_column: null,
  configured: false,
}

function source(overrides: Partial<ExcelSourceState> = {}): ExcelSourceState {
  return {
    id: 'excel_specs',
    state: 'needs columns',
    account: 'Rashmika Rathnayaka',
    workbook: {
      storage: 'onedrive' as const,
      item_id: '01ITEM',
      name: 'E2E Test Specs.xlsx',
      web_url: 'https://example-my.sharepoint.com/specs.xlsx',
      last_modified: new Date().toISOString(),
    },
    layouts: [ADMIN_LAYOUT, SPEC_LAYOUT],
    onedrive_available: true,
    local_dir: null,
    ...overrides,
  }
}

describe('ExcelPanel', () => {
  it('offers to connect when no account is signed in', async () => {
    mockFetch({ body: [source({ state: 'not connected', account: null, workbook: null, layouts: [] })] })
    render(<ExcelPanel />)

    expect(await screen.findByText('Not connected')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Connect Microsoft' })).toBeInTheDocument()
  })

  it('lists Excel files to pick from once connected', async () => {
    mockFetch(
      { body: [source({ state: 'no workbook', workbook: null, layouts: [] })] },
      {
        body: {
          workbooks: [
            { storage: 'onedrive', item_id: '01ITEM', name: 'E2E Test Specs.xlsx', web_url: '#', last_modified: null },
          ],
          onedrive_error: null,
        },
      },
    )
    render(<ExcelPanel />)

    expect(await screen.findByText('Pick a workbook')).toBeInTheDocument()
    expect(await screen.findByText('E2E Test Specs.xlsx')).toBeInTheDocument()
  })

  it('groups 29 sheets into two cards instead of listing every sheet', async () => {
    mockFetch({ body: [source()] })
    render(<ExcelPanel />)

    expect(await screen.findByText('24 sheets')).toBeInTheDocument()
    expect(screen.getByText('5 sheets')).toBeInTheDocument()
    // Only the first few sheet names are spelled out.
    expect(screen.getByText(/Admin_01, Admin_02, Admin_03, Admin_04 and 20 more/)).toBeInTheDocument()
    expect(screen.queryByText(/Admin_20/)).not.toBeInTheDocument()
  })

  it('saves the columns ticked for one layout', async () => {
    const fetchMock = mockFetch(
      { body: [source()] },
      { body: { ...SPEC_LAYOUT, selected: ['Test ID', 'Scenario'], id_column: 'Test ID', configured: true } },
      { body: [source({ state: 'ready' })] },
    )
    render(<ExcelPanel />)

    await userEvent.click(await screen.findByRole('checkbox', { name: 'Test ID' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Scenario' }))
    await userEvent.selectOptions(screen.getAllByRole('combobox')[1], 'Test ID')
    await userEvent.click(screen.getAllByRole('button', { name: 'Save' })[1])

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3))
    const [url, init] = fetchMock.mock.calls[1]
    expect(url).toBe('/api/excel/excel_specs/layouts/aaa111')
    expect(init).toMatchObject({ method: 'PUT' })
    expect(JSON.parse(init.body)).toEqual({ selected: ['Test ID', 'Scenario'], id_column: 'Test ID' })
  })

  it('select all ticks every column', async () => {
    mockFetch({ body: [source()] })
    render(<ExcelPanel />)

    await userEvent.click((await screen.findAllByRole('button', { name: 'Select all' }))[1])
    const boxes = screen.getAllByRole('checkbox', { name: /Test ID|Scenario|Steps|Owner/ })
    expect(boxes.every((box) => (box as HTMLInputElement).checked)).toBe(true)
  })

  it('looks up spec rows once a layout is ready', async () => {
    const row = {
      test_id: 'E2E-FRB-04',
      sheet: 'Cart',
      row: 2,
      markdown: '## E2E-FRB-04\n\n**Scenario:** Daily claim limit',
      url: '#',
      checked_at: new Date().toISOString(),
    }
    const ready = source({ state: 'ready', layouts: [{ ...SPEC_LAYOUT, selected: SPEC_LAYOUT.headers, configured: true }] })
    const fetchMock = mockFetch({ body: [ready] }, { body: [row] })
    render(<ExcelPanel />)

    await userEvent.type(await screen.findByRole('searchbox', { name: 'Test IDs' }), 'E2E-FRB-04')
    await userEvent.click(screen.getByRole('button', { name: 'Look up' }))

    expect(await screen.findByText(/Daily claim limit/)).toBeInTheDocument()
    expect(screen.getByText(/Cart row 2/)).toBeInTheDocument()
    expect(fetchMock).toHaveBeenLastCalledWith('/api/excel/excel_specs/lookup?ids=E2E-FRB-04', undefined)
  })

  it('asks for a reconnect when the sign-in has expired', async () => {
    const ready = source({ state: 'ready', layouts: [{ ...SPEC_LAYOUT, selected: ['Test ID'], configured: true }] })
    mockFetch(
      { body: [ready] },
      { status: 409, body: { detail: 'Microsoft sign-in failed. Connect the account again.' } },
    )
    render(<ExcelPanel />)

    await userEvent.click(await screen.findByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Connect the account again/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Connect Microsoft' })).toBeInTheDocument()
  })

  it('shows the error when the API fails', async () => {
    mockFetch({ status: 500, body: { detail: 'PostgreSQL is down' } })
    render(<ExcelPanel />)
    expect(await screen.findByText('PostgreSQL is down')).toBeInTheDocument()
  })

  it('says when no excel source is configured', async () => {
    mockFetch({ body: [] })
    render(<ExcelPanel />)
    expect(await screen.findByText('No excel sources in rca.yaml.')).toBeInTheDocument()
  })
})


describe('ExcelPanel sign-in outcome', () => {
  it('shows why sign-in failed, from the callback redirect', async () => {
    window.history.replaceState({}, '', '/?excel_error=The%20userAudience%20should%20be%20configured%20with%20All')
    mockFetch({ body: [source({ state: 'not connected', account: null, workbook: null, layouts: [] })] })
    render(<ExcelPanel />)

    expect(await screen.findByText(/userAudience should be configured with All/)).toBeInTheDocument()
    expect(window.location.search).toBe('') // the address bar is tidied up
  })

  it('confirms a successful connection', async () => {
    window.history.replaceState({}, '', '/?excel=connected')
    mockFetch({ body: [source({ state: 'no workbook', workbook: null, layouts: [] })] })
    render(<ExcelPanel />)
    expect(await screen.findByText('Microsoft account connected.')).toBeInTheDocument()
  })
})

describe('ExcelPanel workbook picker', () => {
  const needsWorkbook = (extra = {}) =>
    source({ state: 'no workbook', workbook: null, layouts: [], ...extra })

  const bothPlaces = {
    workbooks: [
      { storage: 'local' as const, item_id: 'specs.xlsx', name: 'specs.xlsx', web_url: '#', last_modified: null },
      { storage: 'onedrive' as const, item_id: '01ITEM', name: 'Cloud.xlsx', web_url: '#', last_modified: null },
    ],
    onedrive_error: null,
  }

  it('offers OneDrive and local files in one list', async () => {
    mockFetch({ body: [needsWorkbook({ local_dir: '/srv/specs' })] }, { body: bothPlaces })
    render(<ExcelPanel />)

    expect(await screen.findByText('specs.xlsx')).toBeInTheDocument()
    expect(screen.getByText('Cloud.xlsx')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /Local folder \(\/srv\/specs\)/ })).toBeInTheDocument()
  })

  it('can show one place at a time', async () => {
    mockFetch({ body: [needsWorkbook({ local_dir: '/srv/specs' })] }, { body: bothPlaces })
    render(<ExcelPanel />)

    await userEvent.click(await screen.findByRole('radio', { name: /Local folder/ }))
    expect(screen.getByText('specs.xlsx')).toBeInTheDocument()
    expect(screen.queryByText('Cloud.xlsx')).not.toBeInTheDocument()
  })

  it('sends the storage along when a workbook is chosen', async () => {
    const fetchMock = mockFetch(
      { body: [needsWorkbook({ local_dir: '/srv/specs' })] },
      { body: bothPlaces },
      { body: [] },
      { body: [needsWorkbook()] },
    )
    render(<ExcelPanel />)

    await userEvent.click((await screen.findAllByRole('button', { name: 'Use' }))[0])
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4))
    expect(fetchMock.mock.calls[2][0]).toBe('/api/excel/excel_specs/workbook?item_id=specs.xlsx&storage=local')
  })

  it('keeps listing local files when OneDrive is unavailable', async () => {
    mockFetch(
      { body: [needsWorkbook({ local_dir: '/srv/specs' })] },
      { body: { workbooks: [bothPlaces.workbooks[0]], onedrive_error: 'Microsoft Graph is unreachable' } },
    )
    render(<ExcelPanel />)

    expect(await screen.findByText('specs.xlsx')).toBeInTheDocument()
    expect(screen.getByText(/Microsoft Graph is unreachable/)).toBeInTheDocument()
  })
})
