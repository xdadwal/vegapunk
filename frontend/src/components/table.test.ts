import { sortRows, timeValue } from './table'
import type { Column } from './table'

type Row = { name: string; at: string }

describe('sorting by time', () => {
  it('reads a time, and gives no value for one it cannot read', () => {
    expect(timeValue('2026-11-26T16:00:00Z')).toBe(Date.parse('2026-11-26T16:00:00Z'))
    expect(timeValue('not a time')).toBeNull()
    expect(timeValue(null)).toBeNull()
  })

  it('puts rows with an unreadable time last, both ways', () => {
    const columns: Column<Row>[] = [{ key: 'at', header: 'At', sortValue: (r) => timeValue(r.at) }]
    const rows = [
      { name: 'b', at: '2026-11-26T12:00:00Z' },
      { name: 'x', at: 'garbage' },
      { name: 'a', at: '2026-11-25T12:00:00Z' },
    ]
    expect(sortRows(rows, columns, { key: 'at', dir: 'asc' }).map((r) => r.name)).toEqual(['a', 'b', 'x'])
    expect(sortRows(rows, columns, { key: 'at', dir: 'desc' }).map((r) => r.name)).toEqual(['b', 'a', 'x'])
  })
})
