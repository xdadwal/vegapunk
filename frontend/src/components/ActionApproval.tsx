import { ShieldCheck, X } from 'lucide-react'
import { useEffect, useId, useRef } from 'react'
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
  /** Holds the primary button, such as while something must happen first. */
  approveDisabled?: boolean
  /** Holds Not now, such as while a request is in flight. */
  dismissDisabled?: boolean
  /** pending: a line under the buttons describing the primary one, or why it is held. */
  hint?: ReactNode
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
  approveDisabled = false,
  dismissDisabled = false,
  hint,
  className,
}: Props) {
  const root = useRef<HTMLDivElement>(null)
  const previous = useRef(state)
  const titleId = useId()
  const hintId = useId()

  // When the action finishes, focus moves to the result so keyboard users hear it.
  useEffect(() => {
    if (previous.current === 'running' && (state === 'done' || state === 'failed')) root.current?.focus()
    previous.current = state
  }, [state])

  const wrap = (stateClass: string, content: ReactNode) => (
    <div
      ref={root}
      tabIndex={-1}
      role="group"
      aria-labelledby={titleId}
      className={cx('vp-approval', stateClass, className)}
    >
      {content}
    </div>
  )

  if (state === 'done') {
    return wrap(
      'vp-approval-result',
      <Alert tone="success" title={<span id={titleId}>{result ?? actionLabel}</span>}>
        {resultDetail}
      </Alert>,
    )
  }
  if (state === 'failed') {
    return wrap(
      'vp-approval-result',
      <Alert
        tone="danger"
        title={<span id={titleId}>{error ?? 'That didn’t work'}</span>}
        action={
          onApprove && (
            <Button size="sm" onClick={onApprove}>
              Try again
            </Button>
          )
        }
      >
        {errorDetail}
      </Alert>,
    )
  }
  if (state === 'dismissed') {
    return wrap(
      'vp-approval-dismissed',
      <p id={titleId} className="vp-approval-line">
        <Icon icon={X} size={14} className="vp-icon vp-icon-muted" />
        {dismissedText}
      </p>,
    )
  }
  const running = state === 'running'
  return wrap(
    'vp-approval-pending',
    <>
      <h3 id={titleId} className="vp-approval-title">
        {title}
      </h3>
      {children && <div className="vp-approval-body">{children}</div>}
      {reason && (
        <p className="vp-approval-reason">
          <Icon icon={ShieldCheck} size={14} className="vp-icon" />
          {reason}
        </p>
      )}
      <div className="vp-approval-actions">
        <Button
          variant={destructive ? 'danger' : 'primary'}
          loading={running}
          disabled={approveDisabled}
          aria-describedby={hint ? hintId : undefined}
          onClick={onApprove}
        >
          {running ? (runningLabel ?? actionLabel) : actionLabel}
        </Button>
        <Button variant="ghost" disabled={running || dismissDisabled} onClick={onDismiss}>
          {dismissLabel}
        </Button>
      </div>
      {hint && (
        <div id={hintId} className="vp-hint">
          {hint}
        </div>
      )}
    </>,
  )
}
