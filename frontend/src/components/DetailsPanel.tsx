import type { ReactNode } from 'react'
import { X } from 'lucide-react'

import { cx } from './cx'
import { Icon } from './Icon'

export type DetailsItem = { label: string; value?: ReactNode; mono?: boolean }
export type DetailsMeter = { label: string; value: number; max: number; display: string; mark?: number; hint?: string }
export type DetailsSection = { title: string; meter?: DetailsMeter; items?: DetailsItem[]; note?: ReactNode }

const clamp = (n: number) => Math.max(0, Math.min(100, n))

/** Facts about the thing on screen, in a narrow column beside it (the design system's
 * DetailsPanel): labelled sections of short rows, an optional meter and a close button. */
export function DetailsPanel({
  title = 'Details',
  sections,
  footer,
  onClose,
  className,
}: {
  title?: string
  sections: DetailsSection[]
  footer?: ReactNode
  onClose?: () => void
  className?: string
}) {
  return (
    <aside className={cx('vp-panel', className)} aria-label={title}>
      <div className="vp-panel-head">
        <h2 className="vp-panel-title">{title}</h2>
        {onClose && (
          <button
            type="button"
            className="vp-btn vp-btn-ghost vp-btn-sm vp-panel-close"
            aria-label={`Close ${title.toLowerCase()}`}
            title="Close"
            onClick={onClose}
          >
            <Icon icon={X} />
          </button>
        )}
      </div>
      {sections.map((sec) => {
        const m = sec.meter
        const pct = m ? clamp((m.value / (m.max || 1)) * 100) : 0
        const mark = m?.mark != null ? clamp((m.mark / (m.max || 1)) * 100) : null
        return (
          <section key={sec.title} className="vp-panel-section">
            <h3 className="vp-panel-label">{sec.title}</h3>
            {m && (
              <div className="vp-panel-meter">
                <div className="vp-meter-head">
                  <span>{m.label}</span>
                  <span>{m.display}</span>
                </div>
                <div
                  className="vp-meter-track"
                  role="meter"
                  aria-label={m.label}
                  aria-valuemin={0}
                  aria-valuemax={m.max || 1}
                  aria-valuenow={m.value}
                  aria-valuetext={m.display}
                >
                  <div
                    className={cx(
                      'vp-meter-fill',
                      pct >= 90 ? 'vp-meter-danger' : pct >= 75 ? 'vp-meter-accent' : 'vp-meter-brand',
                    )}
                    style={{ width: `${pct}%` }}
                  />
                  {mark != null && <span className="vp-panel-mark" style={{ left: `${mark}%` }} aria-hidden="true" />}
                </div>
                {m.hint && <p className="vp-panel-hint">{m.hint}</p>}
              </div>
            )}
            {sec.items && sec.items.length > 0 && (
              <dl className="vp-panel-list">
                {sec.items.map((it) => (
                  <div key={it.label} className="vp-panel-row">
                    <dt>{it.label}</dt>
                    <dd className={it.mono ? 'vp-mono' : undefined}>
                      {it.value == null || it.value === '' ? '—' : it.value}
                    </dd>
                  </div>
                ))}
              </dl>
            )}
            {sec.note && <p className="vp-panel-hint">{sec.note}</p>}
          </section>
        )
      })}
      {footer && <div className="vp-panel-foot">{footer}</div>}
    </aside>
  )
}
