import { useEffect, useState } from 'react'

import { useAuth } from '../auth/auth-context'
import type { RunUsage, UsageTotals } from '../types'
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

/** What the agent used today and over the last seven days. Failing to load it says nothing: it is a courtesy. */
export function UsageSummary({ refreshKey }: { refreshKey?: string }) {
  const { request } = useAuth()
  const [usage, setUsage] = useState<RunUsage | null>(null)

  useEffect(() => {
    let ignore = false
    request<RunUsage>('/agent-runs/usage').then(
      (loaded) => {
        if (!ignore) setUsage(loaded)
      },
      () => {},
    )
    return () => {
      ignore = true
    }
  }, [request, refreshKey])

  if (!usage) return null
  return (
    <div className="usage">
      <Totals title={`Today (${usage.days_in})`} totals={usage.today} />
      <Totals title={`Last 7 days (${usage.days_in})`} totals={usage.week} />
    </div>
  )
}
