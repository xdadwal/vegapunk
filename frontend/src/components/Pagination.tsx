import { useEffect, useRef, useState } from 'react'

import { Button } from './Button'
import { cx } from './cx'

type Props = {
  /** Number of items in the list. */
  total: number
  /** Items per page. */
  pageSize: number
  /** Current page, 0-based (controlled). Clamped to the last page when the list shrinks. */
  page?: number
  /** Starting page when uncontrolled. */
  defaultPage?: number
  /** Called with the new 0-based page, including when the page is clamped. */
  onPageChange?: (page: number) => void
  /** Accessible name for the nav. */
  label?: string
  /** Noun added for screen readers: "3–4 of 4 findings". */
  itemLabel?: string
  className?: string
}

/** The range shown, then Previous and Next. */
export function Pagination({
  total: rawTotal,
  pageSize,
  page: controlled,
  defaultPage = 0,
  onPageChange,
  label = 'Pages',
  itemLabel,
  className,
}: Props) {
  const total = Math.max(0, Math.floor(rawTotal || 0))
  const size = Math.max(1, Math.floor(pageSize || 1))
  const lastPage = total > 0 ? Math.ceil(total / size) - 1 : 0
  const [own, setOwn] = useState(defaultPage)
  const raw = controlled ?? own
  const page = Math.min(Math.max(0, Math.floor(raw || 0)), lastPage)
  const nav = useRef<HTMLElement>(null)
  const refocus = useRef<number | null>(null)

  // Filtering can shrink the list: the page snaps back to the last real one, and the owner is told.
  useEffect(() => {
    if (page !== raw) onPageChange?.(page)
  }, [page, raw, onPageChange])

  // A button that just became disabled would drop focus to the page; hand it to the other one.
  useEffect(() => {
    const index = refocus.current
    refocus.current = null
    const target = index === null ? null : (nav.current?.querySelectorAll('button')[index] ?? null)
    if (target && !target.disabled) target.focus()
  })

  function go(next: number) {
    next = Math.min(Math.max(0, next), lastPage)
    if (next === page) return
    const buttons = nav.current?.querySelectorAll('button')
    const active = document.activeElement
    if (next === 0 && active === buttons?.[0]) refocus.current = 1
    if (next === lastPage && active === buttons?.[1]) refocus.current = 0
    if (controlled === undefined) setOwn(next)
    onPageChange?.(next)
  }

  const first = page * size + 1
  const last = Math.min(total, (page + 1) * size)
  const range = total === 0 ? 'None' : `${first === last ? first : `${first}–${last}`} of ${total}`

  return (
    <nav ref={nav} className={cx('vp-pagination', className)} aria-label={label}>
      <span className="vp-pagination-range" aria-live="polite">
        {range}
        {total > 0 && itemLabel && <span className="vp-sr-only"> {itemLabel}</span>}
      </span>
      <Button variant="ghost" size="sm" disabled={total === 0 || page === 0} onClick={() => go(page - 1)}>
        Previous
      </Button>
      <Button variant="ghost" size="sm" disabled={total === 0 || page >= lastPage} onClick={() => go(page + 1)}>
        Next
      </Button>
    </nav>
  )
}
