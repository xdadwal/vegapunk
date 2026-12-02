import { useLayoutEffect, useRef } from 'react'
import type { ReactNode } from 'react'

import { formatSeconds } from '../format'
import { cx } from './cx'

export type LogLine = {
  /** An ISO time, shown 12-hour with seconds in the display zone; anything else is shown as given. */
  time?: string
  level?: 'debug' | 'info' | 'warn' | 'error'
  text: string
}

type Props = {
  lines: Array<string | LogLine>
  /** The source and where it ran, with the zone named once: "docker logs web · times in UTC". */
  title?: string
  /** Small buttons in the header, such as Pause. */
  toolbar?: ReactNode
  /** Max height in px before scrolling. */
  height?: number
  /** Keep scrolled to the newest line. */
  follow?: boolean
  emptyText?: string
  /** Most lines kept; older ones are dropped and the view says so. */
  max?: number
  className?: string
}

const SHOWN_LEVELS = new Set(['debug', 'warn', 'error'])

function lineTime(time: string): string {
  // A bare clock ("14:02:11") cannot be read as a moment; show it as given.
  return Number.isNaN(Date.parse(time)) ? time : formatSeconds(time)
}

/** Monospace output from a host, as plain text, following the newest line. */
export function LogView({
  lines,
  title,
  toolbar,
  height = 240,
  follow = true,
  emptyText = 'No output yet.',
  max = 1000,
  className,
}: Props) {
  const body = useRef<HTMLDivElement>(null)
  const dropped = Math.max(0, lines.length - max)
  const kept = dropped ? lines.slice(dropped) : lines

  useLayoutEffect(() => {
    const el = body.current
    if (follow && el) el.scrollTop = el.scrollHeight
  }, [follow, lines])

  return (
    <div className={cx('vp-log', className)}>
      {title && (
        <div className="vp-log-head">
          <span className="vp-mono">{title}</span>
          {toolbar && <div className="vp-row">{toolbar}</div>}
        </div>
      )}
      <div
        ref={body}
        className="vp-log-body vp-mono"
        style={{ maxHeight: height }}
        tabIndex={0}
        role="log"
        aria-live={follow ? 'polite' : 'off'}
        aria-label={title ?? 'Output'}
      >
        {dropped > 0 && (
          <div className="vp-log-empty">
            {dropped.toLocaleString('en-US')} earlier {dropped === 1 ? 'line' : 'lines'} dropped; showing the last{' '}
            {max.toLocaleString('en-US')}.
          </div>
        )}
        {kept.length === 0 && <div className="vp-log-empty">{emptyText}</div>}
        {kept.map((raw, index) => {
          const line: LogLine = typeof raw === 'string' ? { text: raw } : raw
          const level = line.level ?? 'info'
          return (
            <div key={dropped + index} className={cx('vp-log-line', `vp-log-${level}`)}>
              {line.time && <span className="vp-log-time">{lineTime(line.time)}</span>}
              {SHOWN_LEVELS.has(level) && <span className="vp-log-level">{level.toUpperCase()}</span>}
              <span className="vp-log-text">{line.text}</span>
            </div>
          )
        })}
      </div>
    </div>
  )
}
