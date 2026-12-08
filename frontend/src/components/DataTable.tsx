import { ChevronDown } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { MouseEvent, ReactNode } from 'react'
import { Link } from 'react-router'

import { Button } from './Button'
import { cx } from './cx'
import { Icon } from './Icon'
import { sortRows, valueOf } from './table'
import type { Column, Sort } from './table'

type Props<Row> = {
  columns: Column<Row>[]
  rows: Row[]
  rowKey: (row: Row) => string
  /** Names the table and its scroll region for screen readers. */
  caption: string
  /** Makes the first column's text a link there, and a click anywhere else on the row opens it. */
  rowHref?: (row: Row) => string
  defaultSort?: Sort | null
  /** The sort, when the page keeps it (to page through sorted rows): pass `rows` already sorted with
   * `sortRows`, and take changes from `onSortChange`. */
  sort?: Sort | null
  onSortChange?: (sort: Sort) => void
  /** The first load: skeleton rows in place of `rows`, and the table is busy. Not for refreshes. */
  loading?: boolean
  /** How many skeleton rows while loading; match what usually loads (default 5). */
  loadingRows?: number
  /** A compact EmptyState, shown when there are no rows. */
  empty?: ReactNode
  maxHeight?: number
  className?: string
  /** Adds a checkbox to each row and a select-all for the rows shown (controlled: `selected` and
   * `onSelectionChange`). Off by default; today only History uses it. */
  selectable?: boolean
  /** The selected row keys. */
  selected?: string[]
  onSelectionChange?: (keys: string[]) => void
  /** Buttons for the bar while rows are selected; receives the selected keys. */
  bulkActions?: (keys: string[]) => ReactNode
  /** Names a row for its checkbox ("Select <name>"); defaults to the first column's text value. */
  rowLabel?: (row: Row) => string
  /** Drops the bar's own Clear button; use under a FilterBar, whose Reset clears the selection. */
  hideClear?: boolean
}

/** The design system's DataTable: sortable columns, the name as each row's header, rows that
 * open their page, skeleton rows for a first load and, where a page turns it on, row selection with bulk actions. */
export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  caption,
  rowHref,
  defaultSort = null,
  sort: controlled,
  onSortChange,
  empty,
  loading = false,
  loadingRows = 5,
  maxHeight,
  className,
  selectable = false,
  selected = [],
  onSelectionChange,
  bulkActions,
  rowLabel,
  hideClear = false,
}: Props<Row>) {
  const [own, setOwn] = useState<Sort | null>(defaultSort)
  const sort = controlled !== undefined ? controlled : own
  // The Skeleton's rule: a loading region is named for what is coming; its shapes are hidden.
  const name = loading ? `Loading ${caption.toLowerCase()}` : caption
  const view = controlled !== undefined ? rows : sortRows(rows, columns, sort)

  const keys = view.map(rowKey)
  const chosen = selected.filter((k) => keys.includes(k)).length
  const allOn = keys.length > 0 && chosen === keys.length
  const allRef = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (allRef.current) allRef.current.indeterminate = chosen > 0 && !allOn
  })
  const labelOf = (row: Row) => rowLabel?.(row) ?? String(valueOf(columns[0], row) ?? '')
  function toggle(key: string, on: boolean) {
    onSelectionChange?.(on ? [...selected.filter((k) => k !== key), key] : selected.filter((k) => k !== key))
  }
  function toggleAll(on: boolean) {
    onSelectionChange?.(on ? [...new Set([...selected, ...keys])] : selected.filter((k) => !keys.includes(k)))
  }

  function setSort(next: Sort) {
    setOwn(next)
    onSortChange?.(next)
  }

  function header(column: Column<Row>) {
    if (!column.sortable) return column.header
    const on = sort?.key === column.key
    const next = on ? (sort.dir === 'asc' ? 'desc' : 'asc') : (column.defaultDir ?? 'asc')
    return (
      <button
        type="button"
        className={cx('vp-th-sort', on && 'vp-th-sort-on')}
        onClick={() => setSort({ key: column.key, dir: next })}
      >
        {column.header}
        <Icon icon={ChevronDown} size={14} className={cx('vp-sort-icon', on && sort.dir === 'asc' && 'vp-sort-asc')} />
      </button>
    )
  }

  // The whole row opens the first column's link; links, buttons and fields in cells keep their own
  // clicks, and selecting text in a row doesn't open it.
  function rowClick(event: MouseEvent<HTMLTableRowElement>) {
    const target = event.target as HTMLElement
    if (event.defaultPrevented || target.closest('a, button, input, select, textarea, label, [role="button"]')) return
    if (String(window.getSelection?.() ?? '').length) return
    event.currentTarget.querySelector<HTMLAnchorElement>('.vp-row-link')?.click()
  }

  return (
    <div className={cx('vp-table-wrap', className)}>
      {selectable && (
        <div className={cx('vp-bulkbar', selected.length > 0 && 'vp-bulkbar-on')}>
          {selected.length > 0 && (
            <>
              <span className="vp-bulkbar-count" role="status" aria-live="polite">
                {selected.length} selected
              </span>
              <div className="vp-bulkbar-actions">{bulkActions?.(selected)}</div>
              {!hideClear && (
                <Button size="sm" variant="quiet" onClick={() => onSelectionChange?.([])}>
                  Clear
                </Button>
              )}
            </>
          )}
        </div>
      )}
      <div
        className="vp-table-scroll"
        style={maxHeight ? { maxHeight } : undefined}
        tabIndex={0}
        role="region"
        aria-label={name}
      >
        <table className="vp-table" aria-busy={loading || undefined}>
          <caption className="vp-sr-only">{name}</caption>
          <thead>
            <tr>
              {selectable && (
                <th scope="col" className="vp-td-check">
                  <label className="vp-check-hit">
                    <input
                      ref={allRef}
                      type="checkbox"
                      className="vp-check"
                      aria-label="Select all"
                      checked={allOn}
                      disabled={loading || keys.length === 0}
                      onChange={(e) => toggleAll(e.target.checked)}
                    />
                  </label>
                </th>
              )}
              {columns.map((c) => (
                <th
                  key={c.key}
                  scope="col"
                  style={c.width ? { width: c.width } : undefined}
                  className={c.align === 'right' ? 'vp-td-right' : undefined}
                  aria-sort={
                    c.sortable
                      ? sort?.key === c.key
                        ? sort.dir === 'asc'
                          ? 'ascending'
                          : 'descending'
                        : 'none'
                      : undefined
                  }
                >
                  {header(c)}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {loading ? (
              Array.from({ length: Math.max(1, loadingRows) }, (_, i) => (
                <tr key={`sk${i}`} className="vp-tr-skel" aria-hidden="true">
                  {selectable && (
                    <td className="vp-td-check">
                      <span className="vp-bone" style={{ width: 16, height: 16 }} />
                    </td>
                  )}
                  {columns.map((c, ci) => (
                    <td key={c.key} className={c.align === 'right' ? 'vp-td-right' : undefined}>
                      <span
                        className={cx('vp-bone', c.align === 'right' && 'vp-bone-right')}
                        style={{ width: ci === 0 ? 120 : 64, height: 10 }}
                      />
                    </td>
                  ))}
                </tr>
              ))
            ) : view.length === 0 ? (
              <tr>
                <td colSpan={columns.length + (selectable ? 1 : 0)} className="vp-td-empty">
                  {empty}
                </td>
              </tr>
            ) : (
              view.map((row) => {
                const href = rowHref?.(row)
                return (
                  <tr
                    key={rowKey(row)}
                    className={cx(href && 'vp-tr-link', selected.includes(rowKey(row)) && 'vp-tr-on') || undefined}
                    onClick={href ? rowClick : undefined}
                  >
                    {selectable && (
                      <td className="vp-td-check">
                        <label className="vp-check-hit">
                          <input
                            type="checkbox"
                            className="vp-check"
                            aria-label={`Select ${labelOf(row)}`}
                            checked={selected.includes(rowKey(row))}
                            onChange={(e) => toggle(rowKey(row), e.target.checked)}
                          />
                        </label>
                      </td>
                    )}
                    {columns.map((c, i) => {
                      let content = c.render ? c.render(row) : (valueOf(c, row) as ReactNode)
                      if (i === 0 && href) {
                        content = (
                          <Link className="vp-row-link" to={href}>
                            {content}
                          </Link>
                        )
                      }
                      const classes = cx(
                        c.mono && 'vp-mono vp-td-mono',
                        c.align === 'right' && 'vp-td-right',
                        c.truncate && 'table-truncate',
                      )
                      const tip = c.truncate?.(row)
                      return i === 0 ? (
                        <th key={c.key} scope="row" className={cx(classes, 'vp-th-row')} title={tip}>
                          {content}
                        </th>
                      ) : (
                        <td key={c.key} className={classes || undefined} title={tip}>
                          {content}
                        </td>
                      )
                    })}
                  </tr>
                )
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  )
}
