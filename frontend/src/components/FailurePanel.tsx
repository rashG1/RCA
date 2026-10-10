import { type FormEvent, useState } from 'react'
import { gatherEvidence } from '../api/client'
import type { FailureEvidence } from '../api/types'
import { timeAgo } from '../utils/timeAgo'

/** A failure you can paste in to try the page without a real run. */
const EXAMPLES: { label: string; text: string }[] = [
  {
    label: 'Daily claim limit (E2E-FRB-04)',
    text: `  1) [chromium] › freebies/claim-limit.spec.ts:24:3 › E2E-FRB-04 the fourth claim in one day is blocked

    Error: expect(received).toBeVisible()

    Expected: visible
    Received: hidden

      29 |   await page.getByTestId('claim-button').click()
    > 31 |   await expect(page.getByTestId('toast')).toBeVisible()
         |                                           ^
        at /home/runner/work/freebyzone/e2e/tests/freebies/claim-limit.spec.ts:31:48

    Call log: waiting for getByTestId('toast')`,
  },
  {
    label: 'Huge offer badge (E2E-DL-01)',
    text: `  2) [chromium] › deals/huge-offer-badge.spec.ts:18:3 › E2E-DL-01 badge at 50% and 59%, no badge at 49%

    Error: expect(locator).toHaveText(expected)

    Locator: getByTestId('deal-discount').first()
    Expected string: "-59%"
    Received string: "-60%"

        at /home/runner/work/freebyzone/e2e/tests/deals/huge-offer-badge.spec.ts:24:41`,
  },
  {
    label: 'Flaky alert email (E2E-AL-01)',
    text: `  3) [chromium] › alerts/instant-alert.spec.ts:33:3 › E2E-AL-01 instant alert email arrives after a match

    Test timeout of 30000ms exceeded.

    Error: expect(received).toHaveLength(expected)
    Expected length: 1
    Received length: 0

    waiting for the alert email in Mailpit for member.verified@e2e.freebyzone.example`,
  },
]

/** Paste a failing test; see its specification and the product rules it depends on. No model involved. */
export function FailurePanel() {
  const [text, setText] = useState('')
  const [evidence, setEvidence] = useState<FailureEvidence | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      setEvidence(await gatherEvidence(text))
    } catch (e) {
      setEvidence(null)
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <p className="muted">
        Paste a failing test — the Playwright output, a stack trace, or just the error. The IDs in it are matched
        against your test specs and your product documentation.
      </p>

      <form onSubmit={submit}>
        <textarea
          aria-label="Test failure"
          rows={10}
          required
          placeholder="Paste the failing test's output here…"
          value={text}
          onChange={(event) => setText(event.target.value)}
        />
        <div className="search-form">
          <button disabled={busy}>{busy ? 'Gathering…' : 'Gather evidence'}</button>
          <span className="meta">or try an example:</span>
          {EXAMPLES.map((example) => (
            <button key={example.label} type="button" onClick={() => setText(example.text)}>
              {example.label}
            </button>
          ))}
        </div>
      </form>

      {error && <p className="message error">{error}</p>}
      {evidence && <Evidence evidence={evidence} />}
    </>
  )
}

function Evidence({ evidence }: { evidence: FailureEvidence }) {
  const kinds = Object.entries(evidence.ids_by_kind)
  return (
    <>
      <h3>What was recognised</h3>
      {kinds.length === 0 ? (
        <p className="muted">No IDs were found in that text.</p>
      ) : (
        <p>
          {kinds.map(([kind, ids]) => (
            <span key={kind} className="idgroup">
              <span className="meta">{kind.replace('_', ' ')}:</span>{' '}
              {ids.map((id) => (
                <code key={id}>{id}</code>
              ))}
            </span>
          ))}
        </p>
      )}

      {evidence.notes.map((note) => (
        <p key={note} className="message warn">
          {note}
        </p>
      ))}

      <h3>Test specification {evidence.spec_rows.length > 0 && <span className="meta">from your spreadsheet</span>}</h3>
      {evidence.spec_rows.length === 0 ? (
        <p className="muted">No matching spreadsheet row.</p>
      ) : (
        evidence.spec_rows.map((row) => (
          <div key={`${row.sheet}-${row.row}`}>
            <div className="meta">
              {row.test_id} · {row.sheet} row {row.row} · read {timeAgo(row.checked_at)}
            </div>
            <pre className="snippet">{row.markdown}</pre>
          </div>
        ))
      )}

      <h3>Product specification {evidence.hits.length > 0 && <span className="meta">from the indexed docs</span>}</h3>
      {evidence.hits.length === 0 ? (
        <p className="muted">Nothing matched in the indexed documents.</p>
      ) : (
        <ol className="hits">
          {evidence.hits.map((hit) => (
            <li key={hit.chunk_id}>
              <a href={hit.url} target="_blank" rel="noopener noreferrer">
                {hit.title}
              </a>{' '}
              <span className="muted">› {hit.heading}</span>
              <div className="meta">
                v{hit.version} · indexed {timeAgo(hit.indexed_at)} · score {hit.score.toFixed(4)}
              </div>
              <pre className="snippet">{hit.body}</pre>
            </li>
          ))}
        </ol>
      )}

      <details>
        <summary>What was searched for</summary>
        <pre className="snippet">{evidence.query}</pre>
      </details>
    </>
  )
}
