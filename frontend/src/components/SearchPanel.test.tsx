import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { makeHit, mockFetch } from '../test/fixtures'
import { SearchPanel } from './SearchPanel'

const QUESTION = 'How many freebies can a member claim per day?'

async function ask(question: string, { fresh = false } = {}) {
  await userEvent.type(screen.getByRole('searchbox', { name: 'Question' }), question)
  if (fresh) await userEvent.click(screen.getByRole('checkbox'))
  await userEvent.click(screen.getByRole('button', { name: 'Search' }))
}

describe('SearchPanel', () => {
  it('shows each hit with its page, version and freshness', async () => {
    const fetchMock = mockFetch({ body: { query: QUESTION, fresh: true, hits: [makeHit({ freshness: 'current' })] } })
    render(<SearchPanel />)
    await ask(QUESTION, { fresh: true })

    const link = await screen.findByRole('link', { name: 'Business rules' })
    expect(link).toHaveAttribute('href', 'https://example.atlassian.net/wiki/spaces/FBZ/pages/98337')
    expect(screen.getByText('current')).toHaveClass('ok')
    expect(screen.getByText(/v2 · indexed just now/)).toHaveTextContent('(meaning #1, keywords #2)')
    expect(screen.getByText(/BR-01/)).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith(`/api/search?${new URLSearchParams({ q: QUESTION, fresh: 'true' })}`, undefined)
  })

  it('says when nothing matches', async () => {
    mockFetch({ body: { query: 'xyz', fresh: false, hits: [] } })
    render(<SearchPanel />)
    await ask('xyz')
    expect(await screen.findByText('No matches.')).toBeInTheDocument()
  })

  it("shows the backend's error message", async () => {
    mockFetch({ status: 503, body: { detail: "Ollama isn't reachable at http://127.0.0.1:11434" } })
    render(<SearchPanel />)
    await ask(QUESTION)
    expect(await screen.findByText("Ollama isn't reachable at http://127.0.0.1:11434")).toBeInTheDocument()
  })
})
