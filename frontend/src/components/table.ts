import type { ReactNode } from 'react'

export type Sortable = string | number | null | undefined

export type Column<Row> = {
  key: string
  header: string
  /** The cell; by default the row's value under `key`. */
  render?: (row: Row) => ReactNode
  /** What the column sorts by, when that is not what it shows (a time, a status's severity). */
  sortValue?: (row: Row) => Sortable
  sortable?: boolean
  /** The direction of a first click: `desc` for usage, so the busiest come first. */
  defaultDir?: 'asc' | 'desc'
  align?: 'left' | 'right'
  mono?: boolean
  width?: string
  /** Long text: the cell takes the width the others leave and cuts with an ellipsis, so the
   * table fits the screen; this gives the full text for its tooltip. */
  truncate?: (row: Row) => string
}

export type Sort = { key: string; dir: 'asc' | 'desc' }

// Empty values stay last in both directions; numbers compare as numbers, text naturally.
function compare(a: Sortable, b: Sortable): number {
  if (a == null && b == null) return 0
  if (a == null) return 1
  if (b == null) return -1
  if (typeof a === 'number' && typeof b === 'number') return a - b
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' })
}

export function valueOf<Row>(column: Column<Row>, row: Row): Sortable {
  return column.sortValue ? column.sortValue(row) : ((row as Record<string, unknown>)[column.key] as Sortable)
}

/** The rows in the order `sort` asks for, as the table itself would sort them. */
export function sortRows<Row>(rows: Row[], columns: Column<Row>[], sort: Sort | null): Row[] {
  const column = sort && columns.find((c) => c.key === sort.key)
  if (!column) return rows
  return [...rows].sort((a, b) => {
    const va = valueOf(column, a)
    const vb = valueOf(column, b)
    if (va == null || vb == null) return compare(va, vb)
    const d = compare(va, vb)
    return sort.dir === 'desc' ? -d : d
  })
}

/** A time as a sort value: its milliseconds, or null (sorted last) when it cannot be read. */
export function timeValue(iso: string | null | undefined): number | null {
  if (!iso) return null
  const at = Date.parse(iso)
  return Number.isNaN(at) ? null : at
}
