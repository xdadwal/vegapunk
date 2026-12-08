import type { ReactNode } from 'react'

import { cx } from './cx'

// The app's own skeletons for whole pages (decided 2026-12-07: a first load takes the shape of the
// page it stands in for). They reuse the real layout classes (`vp-card`, `vp-stat`, `vp-chart`,
// `vp-tablist`, the page's grids) so every box has the size and spacing of what replaces it; only
// the text is a bone. The design system's Skeleton has no stat, chart or tab shapes yet.

/** One placeholder bar, the design system's `vp-bone`. */
export function Bone({ width, height, className }: { width?: number | string; height: number; className?: string }) {
  return <span className={cx('vp-bone', className)} style={{ width, height }} />
}

/** A line of text's height with a bone in it, so the line keeps the height its text will have. */
export function Line({ height, width, bone = 10 }: { height: number; width: number | string; bone?: number }) {
  return (
    <span className="skel-line" style={{ height }}>
      <Bone width={width} height={bone} />
    </span>
  )
}

/** A loading region: busy and named for screen readers, its shapes hidden from them. Lay the
 * children out as the page does; the region stacks them with the page's own gap. */
export function PageSkeleton({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="page-stack" aria-busy="true">
      <span className="vp-sr-only">{label}</span>
      <div className="page-stack" aria-hidden="true">
        {children}
      </div>
    </div>
  )
}

/** A compact Stat in its card: label, value, an optional trend line and hint. */
export function StatSkeleton({ trend = false, hint = true }: { trend?: boolean; hint?: boolean }) {
  return (
    <div className="vp-card">
      <div className="vp-stat vp-stat-compact">
        <Line height={18} width={88} />
        <div className="vp-stat-row">
          <Line height={28} width={64} bone={18} />
          {trend && <Bone className="skel-spark" width={96} height={32} />}
        </div>
        {hint && <Line height={16} width={112} bone={8} />}
      </div>
    </div>
  )
}

/** A chart's body as TimeSeriesChart lays it out: the line above the plot, then the plot. Used in
 * a chart card while its history loads, under the card's own title. */
export function ChartBodySkeleton({ height = 200 }: { height?: number }) {
  return (
    <div className="vp-chart">
      <Line height={16} width={96} bone={8} />
      <Bone className="vp-bone-block" width="100%" height={height} />
    </div>
  )
}

/** A chart's body while its history loads, inside a chart card that is already on screen. */
export function ChartLoading({ label, height }: { label: string; height?: number }) {
  return (
    <div aria-busy="true">
      <span className="vp-sr-only">Loading {label}</span>
      <div aria-hidden="true">
        <ChartBodySkeleton height={height} />
      </div>
    </div>
  )
}

/** A DescriptionList of `rows` facts: a term and a value per row, at its line height. */
export function FactsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="vp-dl">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="vp-dl-row">
          <Line height={22} width={72} />
          <Line height={22} width={i % 2 ? '50%' : '70%'} />
        </div>
      ))}
    </div>
  )
}

/** A chart card: its title (known before the data) and the chart's body. */
export function ChartSkeleton({ title, height }: { title: string; height?: number }) {
  return (
    <div className="vp-card" aria-hidden="true">
      <h3 className="host-chart-title">{title}</h3>
      <ChartBodySkeleton height={height} />
    </div>
  )
}

/** Chart cards while their history loads, laid out by `className` as the real cards are (a
 * stack, or `host-charts` for a pair). Busy and named; the cards are hidden. */
export function ChartCardsLoading({
  label,
  titles,
  className,
}: {
  label: string
  titles: string[]
  className: string
}) {
  return (
    <div className={className} aria-busy="true">
      <span className="vp-sr-only">Loading {label}</span>
      {titles.map((t) => (
        <ChartSkeleton key={t} title={t} />
      ))}
    </div>
  )
}

/** The range tabs above a page's charts, or any row of tabs. */
export function TabsSkeleton({ count, width = 56 }: { count: number; width?: number }) {
  return (
    <div className="vp-tablist">
      {Array.from({ length: count }, (_, i) => (
        <span key={i} className="vp-tab">
          <Bone width={width} height={10} />
        </span>
      ))}
    </div>
  )
}

/** A page section: its heading (known before the data) over what it holds. */
export function SectionSkeleton({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="page-section">
      <h2>{title}</h2>
      {children}
    </section>
  )
}

/** A chat's opening turns: your question in its bubble on the right, the agent's answer below. */
export function ChatMessagesSkeleton() {
  return (
    <>
      <div className="vp-msg vp-msg-user">
        <div className="vp-msg-bubble">
          <Line height={24} width={220} />
        </div>
      </div>
      <div className="vp-msg vp-msg-assistant">
        <Line height={16} width={64} bone={8} />
        <div className="vp-msg-body skel-msg-body">
          <Line height={24} width="100%" />
          <Line height={24} width="100%" />
          <Line height={24} width="60%" />
        </div>
      </div>
    </>
  )
}

/** The message box and its Send button, at the composer's height (one line of text). */
export function ComposerSkeleton() {
  return (
    <div className="vp-composer">
      <Bone className="vp-bone-block skel-grow" height={42} />
      <Bone className="vp-bone-block" width={42} height={42} />
    </div>
  )
}

/** A DetailsPanel with its title and sections of rows (and a meter where `meter` is set). */
export function DetailsPanelSkeleton({
  title,
  sections,
  className,
}: {
  title: string
  sections: { title: string; rows?: number; meter?: boolean }[]
  className?: string
}) {
  return (
    <div className={cx('vp-panel', className)}>
      <div className="vp-panel-head">
        <span className="vp-panel-title">{title}</span>
      </div>
      {sections.map((sec) => (
        <div key={sec.title} className="vp-panel-section">
          <span className="vp-panel-label">{sec.title}</span>
          {sec.meter && <Line height={36} width="100%" bone={6} />}
          {(sec.rows ?? 0) > 0 && (
            <div className="vp-panel-list">
              {Array.from({ length: sec.rows ?? 0 }, (_, i) => (
                <div key={i} className="vp-panel-row">
                  <Line height={20} width={56} bone={8} />
                  <Line height={20} width={i % 2 ? 72 : 96} bone={8} />
                </div>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  )
}
