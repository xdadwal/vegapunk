import { Check, CircleAlert, Info, TriangleAlert, X } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { Button } from './Button'
import { cx } from './cx'
import { Icon } from './Icon'
import { ToastContext } from './toast-context'
import type { Tone, ToastOptions } from './toast-context'

type ToastProps = ToastOptions & {
  /** Shows the close button, and is called when the countdown ends. */
  onDismiss?: () => void
  /** Stops the countdown. */
  paused?: boolean
  className?: string
}

const ICONS: Record<Tone, { icon: LucideIcon; className?: string }> = {
  info: { icon: Info, className: 'vp-icon-muted' },
  success: { icon: Check, className: 'vp-icon-brand' },
  warning: { icon: TriangleAlert, className: 'vp-icon-accent' },
  danger: { icon: CircleAlert, className: 'vp-icon-danger' },
}

function defaultDuration(tone: Tone): number | null {
  return tone === 'info' || tone === 'success' ? 5000 : null
}

/** One toast as drawn; normally rendered by ToastProvider. */
export function Toast({
  tone = 'info',
  title,
  description,
  action,
  duration,
  onDismiss,
  paused,
  className,
}: ToastProps) {
  const ms = duration === undefined ? defaultDuration(tone) : duration
  const remaining = useRef(ms)
  const close = useRef(onDismiss)
  useEffect(() => {
    close.current = onDismiss
  })

  // The countdown keeps what is left when it is paused, and goes on from there.
  useEffect(() => {
    if (remaining.current === null || paused || !close.current) return
    const started = Date.now()
    const timer = setTimeout(() => close.current?.(), remaining.current)
    return () => {
      clearTimeout(timer)
      if (remaining.current !== null) remaining.current -= Date.now() - started
    }
  }, [paused])

  const glyph = ICONS[tone]
  return (
    <div className={cx('vp-toast', `vp-toast-${tone}`, className)}>
      <Icon icon={glyph.icon} className={cx('vp-icon', 'vp-toast-icon', glyph.className)} />
      <div className="vp-toast-body">
        <div className="vp-toast-title">{title}</div>
        {description && <div className="vp-toast-text">{description}</div>}
      </div>
      {action && (
        <div className="vp-toast-action">
          <Button
            size="sm"
            onClick={() => {
              action.onClick()
              onDismiss?.()
            }}
          >
            {action.label}
          </Button>
        </div>
      )}
      {onDismiss && (
        <button type="button" className="vp-toast-close" aria-label="Dismiss notification" onClick={onDismiss}>
          <Icon icon={X} size={16} className="vp-icon" />
        </button>
      )}
    </div>
  )
}

type Shown = ToastOptions & { id: string; version: number }
type Announcement = { text: string; urgent: boolean; n: number }
/** Wrap the app once, outside the shell. Toasts never take focus; each is announced. */
export function ToastProvider({
  children,
  max = 3,
  position = 'bottom',
}: {
  children?: ReactNode
  max?: number
  position?: 'bottom' | 'top'
}) {
  const [toasts, setToasts] = useState<Shown[]>([])
  const [said, setSaid] = useState<Announcement | null>(null)
  const [hover, setHover] = useState(false)
  const [focus, setFocus] = useState(false)
  const counter = useRef(0)
  const current = useRef(toasts)
  useEffect(() => {
    current.current = toasts
  })

  const dismiss = useCallback((id: string) => {
    const list = current.current
    const rest = list.filter((t) => t.id !== id)
    current.current = rest
    setToasts(rest)
    // The stack goes when it is empty, so it can no longer say the pointer or focus left it.
    if (rest.length === 0) {
      setHover(false)
      setFocus(false)
    }
  }, [])

  const show = useCallback(
    (options: ToastOptions) => {
      counter.current += 1
      const n = counter.current
      const id = options.id ?? `toast-${n}`
      const next: Shown = { ...options, id, version: n }
      const list = current.current
      // Showing an id again replaces that toast and makes it the newest.
      const grown = [...list.filter((t) => t.id !== id), next]
      const kept = grown.slice(Math.max(0, grown.length - max))
      current.current = kept
      setToasts(kept)
      const text = options.description ? `${options.title}. ${options.description}` : options.title
      setSaid({ text, urgent: options.tone === 'danger', n })
      return id
    },
    [max],
  )

  const api = useMemo(() => ({ show, dismiss }), [show, dismiss])

  return (
    <ToastContext.Provider value={api}>
      {children}
      <div className="vp-sr-only" aria-live="polite" aria-atomic="true">
        {said && !said.urgent && <span key={said.n}>{said.text}</span>}
      </div>
      <div className="vp-sr-only" aria-live="assertive" aria-atomic="true">
        {said?.urgent && <span key={said.n}>{said.text}</span>}
      </div>
      {toasts.length > 0 && (
        <section
          className={cx('vp-toasts', position === 'top' && 'vp-toasts-top')}
          aria-label="Notifications"
          onMouseEnter={() => setHover(true)}
          onMouseLeave={() => setHover(false)}
          onFocus={() => setFocus(true)}
          onBlur={(event) => {
            if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setFocus(false)
          }}
        >
          {toasts.map((t) => (
            <Toast
              key={`${t.id}-${t.version}`}
              {...t}
              paused={hover || focus}
              onDismiss={() => {
                // Closed from the toast itself (Dismiss, its action or the countdown); dismiss(id) is quiet.
                dismiss(t.id)
                t.onDismiss?.()
              }}
            />
          ))}
        </section>
      )}
    </ToastContext.Provider>
  )
}
