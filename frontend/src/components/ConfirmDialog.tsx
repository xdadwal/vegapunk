import { useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { Button } from './Button'
import { Dialog } from './Dialog'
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
  const cancel = useRef<HTMLButtonElement>(null)
  const typed = useRef<HTMLInputElement>(null)
  const answer = useRef<HTMLInputElement>(null)
  const [entry, setEntry] = useState('')
  const matches = confirmText === undefined || entry === confirmText

  // Focus starts on the typed field, else on the reason, else on Cancel, and goes back where it was on close.
  // Escape and a click outside cancel.
  return (
    <Dialog
      role="alertdialog"
      labelledBy={titleId}
      describedBy={children ? textId : undefined}
      onDismiss={onCancel}
      initialFocus={() => typed.current ?? answer.current ?? cancel.current}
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
    </Dialog>
  )
}
