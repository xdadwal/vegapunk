import { ShieldCheck, X } from 'lucide-react'
import { useEffect, useRef } from 'react'
import type { ReactNode } from 'react'

import { Alert } from './Alert'
import { Button } from './Button'
import { cx } from './cx'
import { Icon } from './Icon'

type State = 'pending' | 'running' | 'done' | 'failed' | 'dismissed'

type Props = {
  /** pending: asking · running: under way · done: success Alert · failed: danger Alert · dismissed: one line. */
  state?: State
  /** A question naming action and target: "Restart web?" */
  title: ReactNode
  /** What will happen: downtime, side effects, what will not change. */
  children?: ReactNode
  /** Why it is asking. */
  reason?: ReactNode
  /** The primary button names the action: "Restart web". */
  actionLabel: string
  /** Shown on the loading button: "Restarting…" */
  runningLabel?: string
  dismissLabel?: string
  /** The danger button, for stopping a container or anything with downtime. */
  destructive?: boolean
  onApprove?: () => void
  onDismiss?: () => void
  /** done: what happened and when. */
  result?: ReactNode
  /** done: the evidence it worked. */
  resultDetail?: ReactNode
  /** failed: what went wrong. */
  error?: ReactNode
  /** failed: what the agent knows. */
  errorDetail?: ReactNode
  dismissedText?: ReactNode
  className?: string
}

/** The agent asking to change something, and the record of what happened next. */
export function ActionApproval({
  state = 'pending',
  title,
  children,
  reason,
  actionLabel,
  runningLabel,
  dismissLabel = 'Not now',
  destructive = false,
  onApprove,
  onDismiss,
  result,
  resultDetail,
  error,
  errorDetail,
  dismissedText = 'Not now. The finding stays open.',
  className,
}: Props) {
  const root = useRef<HTMLDivElement>(null)
  const previous = useRef(state)

  // When the action finishes, focus moves to the result so keyboard users hear it.
  useEffect(() => {
    const was = previous.current
    previous.current = state
    if ((state === 'done' || state === 'failed') && (was === 'pending' || was === 'running')) {
      root.current?.focus()
    }
  }, [state])

  let body: ReactNode
  if (state === 'done') {
    body = (
      <Alert tone="success" title={result ?? actionLabel}>
        {resultDetail}
      </Alert>
    )
  } else if (state === 'failed') {
    body = (
      <Alert
        tone="danger"
        title={error ?? 'It did not work.'}
        action={
          onApprove && (
            <Button size="sm" onClick={onApprove}>
              Try again
            </Button>
          )
        }
      >
        {errorDetail}
      </Alert>
    )
  } else if (state === 'dismissed') {
    body = (
      <p className="vp-approval-line">
        <Icon icon={X} />
        {dismissedText}
      </p>
    )
  } else {
    const running = state === 'running'
    body = (
      <div className="vp-approval-pending">
        <h3 className="vp-approval-title">{title}</h3>
        {children && <div className="vp-approval-body">{children}</div>}
        {reason && (
          <p className="vp-approval-reason">
            <Icon icon={ShieldCheck} />
            {reason}
          </p>
        )}
        <div className="vp-approval-actions">
          <Button variant={destructive ? 'danger' : 'primary'} size="sm" loading={running} onClick={onApprove}>
            {running ? (runningLabel ?? actionLabel) : actionLabel}
          </Button>
          <Button variant="ghost" size="sm" disabled={running} onClick={onDismiss}>
            {dismissLabel}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div ref={root} className={cx('vp-approval', className)} tabIndex={-1}>
      {body}
    </div>
  )
}
