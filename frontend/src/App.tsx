import { ExcelPanel } from './components/ExcelPanel'
import { SearchPanel } from './components/SearchPanel'
import { SourcesPanel } from './components/SourcesPanel'

export function App() {
  return (
    <main>
      <h1>RCA bot</h1>

      <h2>Knowledge sources</h2>
      <SourcesPanel />

      <h2>Excel test specs</h2>
      <ExcelPanel />

      <h2>Search the index</h2>
      <SearchPanel />
    </main>
  )
}
