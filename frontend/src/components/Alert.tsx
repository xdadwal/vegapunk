import type { ReactNode } from 'react'

import { cx } from './cx'

type Tone = 'info' | 'success' | 'warning' | 'danger'

const MARK: Record<Tone, string> = { info: 'i', success: '✓', warning: '!', danger: '×' }

type Props = { tone: Tone; title: ReactNode; children?: ReactNode; action?: ReactNode; className?: string }

export function Alert({ tone, title, children, action, className }: Props) {
  return (
    <div
      className={cx('vp-alert', `vp-alert-${tone}`, className)}
      role={tone === 'danger' || tone === 'warning' ? 'alert' : 'status'}
    >
      <span className="vp-alert-mark" aria-hidden="true">
        {MARK[tone]}
      </span>
      <div className="vp-alert-body">
        <div className="vp-alert-title">{title}</div>
        {children && <div className="vp-alert-text">{children}</div>}
      </div>
      {action && <div className="vp-alert-action">{action}</div>}
    </div>
  )
}
