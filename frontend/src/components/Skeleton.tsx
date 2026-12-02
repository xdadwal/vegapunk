import type { CSSProperties } from 'react'

import { cx } from './cx'

type Props = {
  /** text: paragraph lines · block: a chart or panel · host: HostCard shapes · service: ServiceRow shapes. */
  variant?: 'text' | 'block' | 'host' | 'service'
  /** How many cards, rows or blocks; match what usually loads. */
  count?: number
  /** text only: number of lines. */
  lines?: number
  width?: number | string
  /** block only. */
  height?: number | string
  /** Read to screen readers in place of the shapes: "Loading containers". */
  label?: string
  className?: string
}

function Bone({ width, height, className }: { width?: number | string; height?: number | string; className?: string }) {
  const style: CSSProperties = { width, height }
  return <span className={cx('vp-bone', className)} style={style} />
}

function times(n: number): number[] {
  return Array.from({ length: Math.max(1, n) }, (_, i) => i)
}

/** Placeholder shapes for a first load. The region is busy and named; the shapes are hidden. */
export function Skeleton({
  variant = 'text',
  count = 1,
  lines = 3,
  width,
  height = 96,
  label = 'Loading',
  className,
}: Props) {
  let shapes
  if (variant === 'host') {
    shapes = (
      <div className="vp-grid">
        {times(count).map((i) => (
          <div key={i} className="vp-card vp-host vp-skel-card">
            <div className="vp-host-head">
              <div className="vp-skel-col">
                <Bone width={120} height={16} />
                <Bone width={160} height={12} />
              </div>
              <Bone className="vp-bone-pill" width={64} height={22} />
            </div>
            <div className="vp-host-metrics">
              <Bone width="100%" height={4} />
              <Bone width="100%" height={4} />
            </div>
            <div className="vp-host-foot">
              <Bone width={80} height={12} />
              <Bone width={56} height={12} />
            </div>
          </div>
        ))}
      </div>
    )
  } else if (variant === 'service') {
    shapes = (
      <div className="vp-list">
        {times(count).map((i) => (
          <div key={i} className="vp-service">
            <div className="vp-service-main vp-skel-col">
              <Bone width={140} height={14} />
              <Bone width={200} height={12} />
            </div>
            <Bone className="vp-bone-pill vp-bone-right" width={64} height={22} />
          </div>
        ))}
      </div>
    )
  } else if (variant === 'block') {
    shapes = (
      <div className="vp-skel-col">
        {times(count).map((i) => (
          <Bone key={i} className="vp-bone-block" width={width ?? '100%'} height={height} />
        ))}
      </div>
    )
  } else {
    shapes = (
      <div className="vp-skel-col">
        {times(count).map((i) => (
          <div key={i} className="vp-skel-col vp-skel-text" style={{ width }}>
            {times(lines).map((n) => (
              <Bone key={n} width={n === lines - 1 ? '60%' : '100%'} height={12} />
            ))}
          </div>
        ))}
      </div>
    )
  }
  return (
    <div className={className} aria-busy="true">
      <span className="vp-sr-only">{label}</span>
      <div aria-hidden="true">{shapes}</div>
    </div>
  )
}
