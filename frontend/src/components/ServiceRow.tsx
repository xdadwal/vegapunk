import type { ReactNode } from 'react'
import { Link } from 'react-router'

import type { Status } from '../types'
import { cx } from './cx'
import { StatusBadge } from './StatusBadge'

type Props = {
  /** Service or container name, shown in mono. */
  name: string
  host?: string
  port?: number
  status?: Status
  /** Small ghost buttons. */
  actions?: ReactNode
  /** Makes the row a link to this path; the name is the link text. */
  to?: string
  className?: string
}

/** One service in a `vp-list`, as the design system's ServiceRow draws it. */
export function ServiceRow({ name, host, port, status = 'unknown', actions, to, className }: Props) {
  return (
    <div className={cx('vp-service', to && 'vp-service-linked', className)} role="row">
      <div className="vp-service-main" role="cell">
        <div className="vp-service-name vp-mono">
          {to ? (
            <Link className="vp-card-link" to={to}>
              {name}
            </Link>
          ) : (
            name
          )}
        </div>
        {(host || port) && (
          <div className="vp-service-meta vp-mono">{[host, port ? `:${port}` : null].filter(Boolean).join('')}</div>
        )}
      </div>
      <div className="vp-service-status" role="cell">
        <StatusBadge status={status} />
      </div>
      {actions && (
        <div className="vp-service-actions" role="cell">
          {actions}
        </div>
      )}
    </div>
  )
}
