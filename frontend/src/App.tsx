import { useEffect, useState } from 'react'
import { ExcelPanel } from './components/ExcelPanel'
import { FailurePanel } from './components/FailurePanel'
import { SearchPanel } from './components/SearchPanel'
import { SourcesPanel } from './components/SourcesPanel'

const TABS = [
  { id: 'sources', label: 'Sources' },
  { id: 'failure', label: 'Test failure' },
] as const

type TabId = (typeof TABS)[number]['id']

/** The tab named in the URL hash, so a tab can be linked to and survives a reload. */
function tabFromHash(): TabId {
  const id = window.location.hash.replace(/^#\/?/, '')
  return TABS.some((tab) => tab.id === id) ? (id as TabId) : 'sources'
}

export function App() {
  const [tab, setTab] = useState<TabId>(tabFromHash)

  useEffect(() => {
    const onHashChange = () => setTab(tabFromHash())
    window.addEventListener('hashchange', onHashChange)
    return () => window.removeEventListener('hashchange', onHashChange)
  }, [])

  function show(id: TabId) {
    window.location.hash = `#/${id}`
    setTab(id)
  }

  return (
    <main>
      <h1>RCA bot</h1>

      <nav className="tabs">
        {TABS.map(({ id, label }) => (
          <button key={id} className={id === tab ? 'tab current' : 'tab'} onClick={() => show(id)}>
            {label}
          </button>
        ))}
      </nav>

      {tab === 'sources' ? (
        <>
          <h2>Knowledge sources</h2>
          <SourcesPanel />

          <h2>Excel test specs</h2>
          <ExcelPanel />

          <h2>Search the index</h2>
          <SearchPanel />
        </>
      ) : (
        <>
          <h2>Investigate a test failure</h2>
          <FailurePanel />
        </>
      )}
    </main>
  )
}
