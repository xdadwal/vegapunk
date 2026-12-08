import { useEffect, useId, useRef, useState } from 'react'
import type { KeyboardEvent, ReactNode } from 'react'

import { Button } from './Button'
import { Input } from './Input'

type Props = {
  open: boolean
  /** A question naming the action and target: "Stop web?" */
  title: string
  /** What will happen and whether it can be undone. */
  children?: ReactNode
  /** Verb and target, such as "Stop web"; never "OK" or "Yes". */
  confirmLabel: string
  cancelLabel?: string
  /** danger for destructive actions; primary for consequential but safe ones. */
  tone?: 'danger' | 'primary'
  /** If set, the person must type this exact text before confirming. */
  confirmText?: string
  /** An optional one-line answer sent with the action, such as "Why? (optional)" (Vegapunk's
   * own addition): focus starts in it and Enter confirms. */
  reason?: { label: string; hint?: string; value: string; maxLength?: number; onChange: (value: string) => void }
  /** Disables the confirm button while the action runs. */
  busy?: boolean
  onConfirm: () => void
  /** Called on Cancel, Escape and a click outside. */
  onCancel: () => void
}

const FOCUSABLE = 'button:not(:disabled), input:not(:disabled), [href], [tabindex]:not([tabindex="-1"])'

/** A modal that asks before a destructive or far-reaching action. It authorizes nothing itself. */
export function ConfirmDialog(props: Props) {
  if (!props.open) return null
  return <OpenDialog {...props} />
}

function OpenDialog({
  title,
  children,
  confirmLabel,
  cancelLabel = 'Cancel',
  tone = 'danger',
  confirmText,
  reason,
  busy = false,
  onConfirm,
  onCancel,
}: Props) {
  const titleId = useId()
  const textId = useId()
  const dialog = useRef<HTMLDivElement>(null)
  const cancel = useRef<HTMLButtonElement>(null)
  const typed = useRef<HTMLInputElement>(null)
  const answer = useRef<HTMLInputElement>(null)
  const [entry, setEntry] = useState('')
  const matches = confirmText === undefined || entry === confirmText

  const cancelNow = useRef(onCancel)
  useEffect(() => {
    cancelNow.current = onCancel
  })

  // Focus starts on the typed field, else on the reason, else on Cancel, and goes back where it was on close.
  // Escape cancels wherever focus is.
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null
    ;(typed.current ?? answer.current ?? cancel.current)?.focus()
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === 'Escape') cancelNow.current()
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
        if (event.target === event.currentTarget) onCancel()
      }}
    >
      <div
        ref={dialog}
        className="vp-dialog"
        tabIndex={-1}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={children ? textId : undefined}
        onKeyDown={onKeyDown}
      >
        <h2 id={titleId} className="vp-dialog-title">
          {title}
        </h2>
        {children && (
          <div id={textId} className="vp-dialog-text">
            {children}
          </div>
        )}
        {confirmText !== undefined && (
          <Input
            ref={typed}
            label={`Type ${confirmText} to confirm`}
            mono
            autoComplete="off"
            spellCheck={false}
            value={entry}
            onChange={(event) => setEntry(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && matches && !busy) onConfirm()
            }}
          />
        )}
        {reason && (
          <Input
            ref={answer}
            label={reason.label}
            hint={reason.hint}
            value={reason.value}
            maxLength={reason.maxLength}
            onChange={(event) => reason.onChange(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter' && matches && !busy) onConfirm()
            }}
          />
        )}
        <div className="vp-dialog-actions">
          <Button ref={cancel} variant="ghost" onClick={onCancel}>
            {cancelLabel}
          </Button>
          <Button variant={tone} disabled={!matches || busy} onClick={onConfirm}>
            {confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  )
}
