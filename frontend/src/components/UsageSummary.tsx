import { useEffect, useState } from 'react'

import { useAuth } from '../auth/auth-context'
import type { RunUsage, UsageTotals } from '../types'
import { Line } from './PageSkeleton'
import { formatCost, formatCount } from './runFormat'
import { Stat } from './Stat'
import './agent-runs.css'

function Totals({ title, totals }: { title: string; totals: UsageTotals }) {
  return (
    <section className="usage-block" aria-label={title}>
      <h3 className="usage-title">{title}</h3>
      <div className="usage-stats">
        <Stat label="Runs" value={formatCount(totals.runs)} />
        <Stat label="Tokens in" value={formatCount(totals.input_tokens)} />
        <Stat label="Tokens out" value={formatCount(totals.output_tokens)} />
        <Stat
          label="Cost"
          value={totals.cost === null ? null : formatCost(totals.cost)}
          hint={totals.cost === null ? 'Set both prices to see it.' : undefined}
        />
      </div>
    </section>
  )
}

const STATS = ['Runs', 'Tokens in', 'Tokens out', 'Cost']

/** The two blocks of figures before they arrive, at their size, so nothing moves when they do. */
function UsageLoading() {
  return (
    <div className="usage" aria-busy="true">
      <span className="vp-sr-only">Loading usage</span>
      {['Today', 'Last 7 days'].map((title) => (
        <section key={title} className="usage-block" aria-hidden="true">
          <h3 className="usage-title">
            <Line height={20} width={140} />
          </h3>
          <div className="usage-stats">
            {STATS.map((s) => (
              <div key={s} className="vp-stat">
                <Line height={18} width={64} />
                <Line height={26} width={56} bone={18} />
              </div>
            ))}
          </div>
        </section>
      ))}
    </div>
  )
}

/** What the agent used today and over the last seven days. */
export function UsageSummary({ refreshKey }: { refreshKey?: string }) {
  const { request } = useAuth()
  const [usage, setUsage] = useState<RunUsage | null>(null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let ignore = false
    request<RunUsage>('/agent-runs/usage').then(
      (loaded) => {
        if (ignore) return
        setUsage(loaded)
        setFailed(false)
      },
      () => {
        if (!ignore) setFailed(true)
      },
    )
    return () => {
      ignore = true
    }
  }, [request, refreshKey])

  if (!usage && failed)
    return <p className="page-note usage">Couldn&rsquo;t load what the agent used. Your settings are not affected.</p>
  if (!usage) return <UsageLoading />
  return (
    <div className="usage">
      <Totals title={`Today (${usage.days_in})`} totals={usage.today} />
      <Totals title={`Last 7 days (${usage.days_in})`} totals={usage.week} />
    </div>
  )
}
