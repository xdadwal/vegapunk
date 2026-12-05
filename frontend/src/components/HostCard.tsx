import type { ReactNode } from 'react'
import { Link } from 'react-router'

import type { Status } from '../types'
import { cx } from './cx'
import { StatusBadge } from './StatusBadge'

type Props = {
  /** Hostname, shown in mono. */
  name: string
  address?: string
  os?: string
  status?: Status
  /** CPU use, 0 to 100. */
  cpu?: number
  /** Memory use, 0 to 100. */
  memory?: number
  /** How many containers the host runs. */
  containers?: number
  /** When the host last reported, e.g. "12s ago". */
  lastSeen?: string
  actions?: ReactNode
  /** Makes the whole card a link to the host's page; the hostname is the link text. */
  to?: string
  className?: string
}

/** A bar with its number: grey, ink from 75%, pastel red from 90%. */
function Meter({ label, value }: { label: string; value: number }) {
  const v = Math.max(0, Math.min(100, Math.round(value)))
  const tone = v >= 90 ? 'danger' : v >= 75 ? 'accent' : 'brand'
  return (
    <div className="vp-meter">
      <div className="vp-meter-head">
        <span>{label}</span>
        <span className="vp-mono">{v}%</span>
      </div>
      <div
        className="vp-meter-track"
        role="meter"
        aria-label={label}
        aria-valuenow={v}
        aria-valuemin={0}
        aria-valuemax={100}
      >
        <div className={`vp-meter-fill vp-meter-${tone}`} style={{ width: `${v}%` }} />
      </div>
    </div>
  )
}

/** One machine: name, health, load and containers, as the design system's HostCard draws it. */
export function HostCard({
  name,
  address,
  os,
  status = 'unknown',
  cpu,
  memory,
  containers,
  lastSeen,
  actions,
  to,
  className,
}: Props) {
  const meters = [
    typeof cpu === 'number' && <Meter key="cpu" label="CPU" value={cpu} />,
    typeof memory === 'number' && <Meter key="mem" label="Memory" value={memory} />,
  ].filter(Boolean)
  return (
    <article className={cx('vp-card', 'vp-host', to && 'vp-card-linked', className)}>
      <header className="vp-host-head">
        <div className="vp-host-id">
          <div className="vp-host-name vp-mono">
            {to ? (
              <Link className="vp-card-link" to={to}>
                {name}
              </Link>
            ) : (
              name
            )}
          </div>
          {(address || os) && <div className="vp-host-meta">{[address, os].filter(Boolean).join(' · ')}</div>}
        </div>
        <StatusBadge status={status} />
      </header>
      {meters.length > 0 && <div className="vp-host-metrics">{meters}</div>}
      {(typeof containers === 'number' || lastSeen) && (
        <div className="vp-host-foot">
          {typeof containers === 'number' && (
            <span>
              {containers} {containers === 1 ? 'container' : 'containers'}
            </span>
          )}
          {lastSeen && <span>Seen {lastSeen}</span>}
        </div>
      )}
      {actions && <div className="vp-host-actions">{actions}</div>}
    </article>
  )
}
