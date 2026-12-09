import { useEffect, useRef } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'

import { cx } from './cx'

type Props = {
  /** `alertdialog` for a question before an action (ConfirmDialog), else `dialog`. */
  role?: 'dialog' | 'alertdialog'
  /** The id of the dialog's title. */
  labelledBy: string
  describedBy?: string
  className?: string
  /** Called on Escape and on a click outside the dialog. Null while it may not be dismissed
   * that way (its own buttons still close it). */
  onDismiss: (() => void) | null
  /** Where focus starts when the dialog opens; the dialog itself when this gives nothing. */
  initialFocus?: () => HTMLElement | null | undefined
  children: ReactNode
}

const FOCUSABLE = 'button:not(:disabled), input:not(:disabled), [href], [tabindex]:not([tabindex="-1"])'

/** The design system's modal frame (`vp-overlay`, `vp-dialog`), shared by ConfirmDialog and the
 * app's own dialogs: focus starts inside and goes back where it was on close, Tab stays inside,
 * and Escape or a click outside dismisses it unless `onDismiss` is null. */
export function Dialog({
  role = 'dialog',
  labelledBy,
  describedBy,
  className,
  onDismiss,
  initialFocus,
  children,
}: Props) {
  const dialog = useRef<HTMLDivElement>(null)
  const dismiss = useRef(onDismiss)
  const focusFirst = useRef(initialFocus)
  useEffect(() => {
    dismiss.current = onDismiss
  })

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    ;(focusFirst.current?.() ?? dialog.current)?.focus()
    const onKey = (event: globalThis.KeyboardEvent) => {
      // A Select's open list takes Escape first.
      if (event.key === 'Escape' && !event.defaultPrevented) dismiss.current?.()
    }
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('keydown', onKey)
      before?.focus?.()
    }
  }, [])

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key !== 'Tab' || !dialog.current) return
    // Keep Tab inside the dialog.
    const items = Array.from(dialog.current.querySelectorAll<HTMLElement>(FOCUSABLE))
    if (items.length === 0) return
    const first = items[0]
    const last = items[items.length - 1]
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault()
      last.focus()
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault()
      first.focus()
    }
  }

  return (
    <div
      className="vp-overlay"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) dismiss.current?.()
      }}
    >
      <div
        ref={dialog}
        className={cx('vp-dialog', className)}
        tabIndex={-1}
        role={role}
        aria-modal="true"
        aria-labelledby={labelledBy}
        aria-describedby={describedBy}
        onKeyDown={onKeyDown}
      >
        {children}
      </div>
    </div>
  )
}
