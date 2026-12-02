import { FilterX } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { MouseEvent, ReactNode } from 'react'

import { Button } from './Button'
import { cx } from './cx'
import { Icon } from './Icon'

type Props = {
  /** The search Input first, then filter Selects from broadest to narrowest. */
  children: ReactNode
  /** Any search or filter is set. Reset is disabled otherwise, never hidden. */
  active: boolean
  /** Clears the search and every filter. */
  onReset: () => void
  /** After Reset: how much the filters hide, such as a FilterCount. */
  status?: ReactNode
  /** The Reset button's accessible name. */
  resetLabel?: string
  className?: string
}

/** The search and filters above a list, with one Reset that clears them all. */
export function FilterBar({
  children,
  active,
  onReset,
  status,
  resetLabel = 'Reset search, filters and selection',
  className,
}: Props) {
  const ref = useRef<HTMLDivElement>(null)
  const refocus = useRef(false)

  // Reset disables itself once everything is clear: hand focus to the first field instead of dropping it.
  useEffect(() => {
    if (!refocus.current || active) return
    refocus.current = false
    ref.current
      ?.querySelector<HTMLElement>(
        'input:not([disabled]), select:not([disabled]), textarea:not([disabled]), button:not([disabled])',
      )
      ?.focus()
  })

  function reset(event: MouseEvent<HTMLButtonElement>) {
    refocus.current = event.currentTarget === document.activeElement
    onReset()
  }

  return (
    <div ref={ref} className={cx('vp-filterbar', className)}>
      {children}
      <Button variant="ghost" className="vp-filterbar-reset" disabled={!active} aria-label={resetLabel} onClick={reset}>
        <Icon icon={FilterX} />
        Reset
      </Button>
      {status}
    </div>
  )
}

/** "Showing 7 of 41", announced as filters change. Nothing while nothing is filtered out. */
export function FilterCount({ shown, total }: { shown: number; total: number }) {
  return (
    <p className="page-note filter-count" aria-live="polite">
      {shown < total ? `Showing ${shown} of ${total}` : ''}
    </p>
  )
}
