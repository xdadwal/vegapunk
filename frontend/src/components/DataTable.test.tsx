import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'

import { DataTable } from './DataTable'
import type { Column } from './table'

type Row = { name: string; cpu: number | null; state: string }
const ROWS: Row[] = [
  { name: 'web', cpu: 5, state: 'running' },
  { name: 'db', cpu: null, state: 'exited' },
  { name: 'cache', cpu: 40, state: 'running' },
]
const RANK: Record<string, number> = { exited: 0, running: 1 }
const COLUMNS: Column<Row>[] = [
  { key: 'name', header: 'Container', mono: true, sortable: true },
  { key: 'state', header: 'Status', sortable: true, sortValue: (r) => RANK[r.state] },
  { key: 'cpu', header: 'CPU', align: 'right', sortable: true, defaultDir: 'desc', render: (r) => r.cpu ?? '—' },
  { key: 'act', header: 'Agent', render: (r) => <button type="button">Ask about {r.name}</button> },
]

function table(rows = ROWS) {
  render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route
          path="/"
          element={
            <DataTable
              caption="Containers"
              columns={COLUMNS}
              rows={rows}
              rowKey={(r) => r.name}
              rowHref={(r) => `/c/${r.name}`}
              defaultSort={{ key: 'state', dir: 'asc' }}
              empty={<p>Nothing here</p>}
            />
          }
        />
        <Route path="/c/:name" element={<h1>Opened</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}
const names = () => screen.getAllByRole('rowheader').map((c) => c.textContent)

describe('DataTable', () => {
  it('names the table, makes the first column row headers, and sorts by severity first', () => {
    table()
    expect(screen.getByRole('table', { name: 'Containers' })).toBeInTheDocument()
    expect(names()).toEqual(['db', 'web', 'cache'])
    expect(screen.getByRole('columnheader', { name: 'Status' })).toHaveAttribute('aria-sort', 'ascending')
    expect(screen.getByRole('columnheader', { name: 'CPU' })).toHaveAttribute('aria-sort', 'none')
    expect(screen.getByRole('columnheader', { name: 'Agent' })).not.toHaveAttribute('aria-sort')
  })

  it('sorts usage busiest first on the first click, then the other way, with no data last both ways', async () => {
    table()
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'CPU' }))
    expect(names()).toEqual(['cache', 'web', 'db'])
    expect(screen.getByRole('columnheader', { name: 'CPU' })).toHaveAttribute('aria-sort', 'descending')
    await user.click(screen.getByRole('button', { name: 'CPU' }))
    expect(names()).toEqual(['web', 'cache', 'db'])
  })

  it('opens a row from its name or anywhere on it, but not from a button in a cell', async () => {
    table()
    const user = userEvent.setup()
    const row = screen.getByRole('rowheader', { name: 'web' }).closest('tr')!
    expect(within(row).getByRole('link', { name: 'web' })).toHaveAttribute('href', '/c/web')
    await user.click(within(row).getByRole('button', { name: 'Ask about web' }))
    expect(screen.queryByRole('heading', { name: 'Opened' })).not.toBeInTheDocument()
    await user.click(within(row).getAllByRole('cell')[1])
    expect(await screen.findByRole('heading', { name: 'Opened' })).toBeVisible()
  })

  it('shows skeleton rows while loading, named for what is coming, with right-aligned bones', () => {
    render(
      <MemoryRouter>
        <DataTable caption="Containers" columns={COLUMNS} rows={[]} rowKey={(r) => r.name} loading loadingRows={3} />
      </MemoryRouter>,
    )
    const t = screen.getByRole('table', { name: 'Loading containers' })
    expect(t).toHaveAttribute('aria-busy', 'true')
    const rows = t.querySelectorAll('tbody tr.vp-tr-skel')
    expect(rows).toHaveLength(3)
    expect(rows[0]).toHaveAttribute('aria-hidden', 'true')
    expect(rows[0].querySelectorAll('.vp-bone')).toHaveLength(COLUMNS.length)
    expect(rows[0].querySelectorAll('.vp-bone-right')).toHaveLength(1)
    // The headers are already in place.
    expect(screen.getByRole('columnheader', { name: 'Container' })).toBeVisible()
  })

  it('shows the empty state across the table when there are no rows', () => {
    table([])
    expect(screen.getByText('Nothing here').closest('td')).toHaveAttribute('colspan', '4')
  })
})
