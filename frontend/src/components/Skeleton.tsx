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
  const items = times(count).map((i) => {
    if (variant === 'host') {
      return (
        <div key={i} className="vp-card vp-host vp-skel-card">
          <div className="vp-host-head">
            <div className="vp-skel-col">
              <Bone width={96} height={14} />
              <Bone width={160} height={10} />
            </div>
            <Bone className="vp-bone-pill" width={64} height={22} />
          </div>
          <div className="vp-skel-col">
            <Bone width="100%" height={10} />
            <Bone width="100%" height={4} />
            <Bone width="100%" height={10} />
            <Bone width="100%" height={4} />
          </div>
          <div className="vp-host-foot">
            <Bone width={72} height={10} />
            <Bone width={64} height={10} />
          </div>
        </div>
      )
    }
    if (variant === 'service') {
      return (
        <div key={i} className="vp-service">
          <div className="vp-service-main vp-skel-col">
            <Bone width={120} height={12} />
            <Bone width={96} height={10} />
          </div>
          <Bone className="vp-bone-pill" width={64} height={22} />
        </div>
      )
    }
    if (variant === 'block') {
      return <Bone key={i} className="vp-bone-block" width={width ?? '100%'} height={height} />
    }
    return (
      <div key={i} className="vp-skel-col vp-skel-text">
        {times(lines).map((n) => (
          <Bone key={n} width={n === lines - 1 && lines > 1 ? '60%' : (width ?? '100%')} height={10} />
        ))}
      </div>
    )
  })
  const wrap = variant === 'host' ? 'vp-grid' : variant === 'service' ? 'vp-list' : 'vp-skel-col'
  return (
    <div className={className} aria-busy="true">
      <span className="vp-sr-only">{label}</span>
      <div className={cx('vp-skeleton', wrap)} aria-hidden="true">
        {items}
      </div>
    </div>
  )
}
