import { useEffect, useState } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatClock, formatCost } from '../format'
import type { RunUsage, UsageTotals } from '../types'
import { Alert } from './Alert'
import { Button } from './Button'
import { ConfirmDialog } from './ConfirmDialog'
import { Line } from './PageSkeleton'
import { formatCount } from './runFormat'
import { Stat } from './Stat'
import { useToast } from './toast-context'
import './agent-runs.css'

function Totals({ title, totals, currency }: { title: string; totals: UsageTotals; currency: string }) {
  return (
    <section className="usage-block" aria-label={title}>
      <h3 className="usage-title">{title}</h3>
      <div className="usage-stats">
        <Stat label="Runs" value={formatCount(totals.runs)} />
        <Stat label="Tokens in" value={formatCount(totals.input_tokens)} />
        <Stat label="Tokens out" value={formatCount(totals.output_tokens)} />
        <Stat
          label="Cost"
          value={totals.cost === null ? null : formatCost(totals.cost, currency)}
          hint={totals.cost === null ? 'Set the input and output prices to see it.' : undefined}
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

/** What the agent used today and over the last seven days, since cost metrics were last
 * reset, with the button that resets it (not part of the page's Save). */
export function UsageSummary({ refreshKey }: { refreshKey?: string }) {
  const { request } = useAuth()
  const [usage, setUsage] = useState<RunUsage | null>(null)
  const [failed, setFailed] = useState(false)
  const [asking, setAsking] = useState(false)
  const [resetting, setResetting] = useState(false)
  const [resetFailed, setResetFailed] = useState<string | null>(null)
  const toast = useToast()

  async function reset() {
    setResetting(true)
    setResetFailed(null)
    try {
      setUsage(await request<RunUsage>('/settings/ai/reset-costs', { method: 'POST' }))
      setAsking(false)
      toast.show({ tone: 'success', title: 'Cost metrics reset' })
    } catch (error) {
      setAsking(false)
      setResetFailed(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
    } finally {
      setResetting(false)
    }
  }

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
      <Totals title={`Today (${usage.days_in})`} totals={usage.today} currency={usage.currency} />
      <Totals title={`Last 7 days (${usage.days_in})`} totals={usage.week} currency={usage.currency} />
      {usage.since && <p className="usage-since">Since {formatClock(usage.since)}</p>}
      {resetFailed && (
        <Alert tone="danger" title={`Couldn\u2019t reset cost metrics. The totals are unchanged. ${resetFailed}`} />
      )}
      <div>
        <Button variant="quiet" onClick={() => setAsking(true)}>
          Reset cost metrics
        </Button>
      </div>
      <ConfirmDialog
        open={asking}
        title="Reset cost metrics?"
        confirmLabel="Reset cost metrics"
        tone="primary"
        busy={resetting}
        onCancel={() => setAsking(false)}
        onConfirm={() => void reset()}
      >
        Usage and cost totals start again from zero, and earlier runs show no cost. Each run’s token counts are kept,
        and nothing is deleted.
      </ConfirmDialog>
    </div>
  )
}
