import { Bot, Clock, Cpu, MemoryStick, RefreshCw, RotateCw } from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router'

import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ContainerRepo } from '../components/ContainerRepo'
import { DescriptionList } from '../components/DescriptionList'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { OpenFindings } from '../components/OpenFindings'
import { PageHeader } from '../components/PageHeader'
import { RangeTabs } from '../components/RangeTabs'
import { Skeleton } from '../components/Skeleton'
import { Stat } from '../components/Stat'
import { StatusBadge } from '../components/StatusBadge'
import { containerLabel } from '../containerStatus'
import { TimeSeriesChart } from '../components/TimeSeriesChart'
import { RANGES } from '../ranges'
import type { RangeId } from '../ranges'
import { formatAgo, formatBytes, formatDayTime, formatUptime, percentValue, zoneLabel, errorText } from '../format'
import type { ContainerDetail as Detail } from '../types'
import { usePolling } from '../usePolling'
import './overview.css'

export default function ContainerDetail() {
  const { name = '' } = useParams()
  const [range, setRange] = useState<RangeId>('1h')
  // A day or more of history changes slowly, so it is refreshed less often.
  const { data, error, loading, reload } = usePolling<Detail>(
    `/containers/${encodeURIComponent(name)}?range=${range}`,
    { intervalMs: range === '1h' ? 5000 : 30_000 },
  )
  const phrase = RANGES.find((r) => r.id === range)?.phrase ?? ''
  const crumbs = [{ label: 'Containers', to: '/containers' }, { label: name }]

  if (!data && error?.status === 404) {
    return (
      <div className="page-stack">
        <PageHeader title={name} mono breadcrumbs={crumbs} />
        <EmptyState
          title={`No container named “${name}”`}
          action={
            <Link className="vp-btn vp-btn-secondary" to="/containers">
              Back to containers
            </Link>
          }
        />
      </div>
    )
  }

  if (!data && error) {
    return (
      <div className="page-stack">
        <PageHeader title={name} mono breadcrumbs={crumbs} />
        <EmptyState
          kind="error"
          title="Couldn't load this container"
          action={
            <Button onClick={() => void reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(error.detail, 'The container itself is not affected.')}
        </EmptyState>
      </div>
    )
  }

  const now = data ? new Date(data.now) : null
  // One conversation per container: carry it on if it exists, otherwise start it.
  const askAgent = data && (
    <Link
      className="vp-btn vp-btn-secondary"
      to={
        data.conversation_id
          ? `/agent?c=${encodeURIComponent(data.conversation_id)}`
          : `/agent?container=${encodeURIComponent(name)}`
      }
    >
      <Icon icon={Bot} />
      {data.conversation_id ? 'Continue with the agent' : 'Ask agent about this container'}
    </Link>
  )
  const running = !data?.removed && data?.state === 'running'
  const facts = data
    ? [
        { term: 'Image', value: data.image, mono: true },
        {
          term: 'State',
          value: data.removed ? 'Removed' : data.health ? `${data.state} (${data.health})` : data.state,
        },
        {
          term: 'Started',
          value:
            data.started_at && now
              ? `${formatDayTime(data.started_at)} ${zoneLabel(new Date(data.started_at))} (${formatAgo(data.started_at, now)})`
              : null,
        },
        {
          term: 'Memory limit',
          value: data.mem_limit !== null ? formatBytes(data.mem_limit) : data.mem_used !== null ? 'No limit' : null,
        },
      ]
    : []

  return (
    <div className="page-stack">
      <PageHeader
        title={name}
        mono
        breadcrumbs={crumbs}
        meta={data && <StatusBadge status={data.status} label={containerLabel(data)} />}
        actions={askAgent}
      />
      <RangeTabs value={range} onChange={setRange} />

      {loading || !data || !now ? (
        <Skeleton variant="block" height={200} label="Loading the container" />
      ) : (
        <>
          <OpenFindings subject={name} />
          {data.removed && <Alert tone="info" title="This container was removed from the host." />}
          {!data.removed && !running && (
            <Alert
              tone={data.status === 'offline' ? 'danger' : data.status === 'degraded' ? 'warning' : 'info'}
              title="This container isn't running."
            />
          )}
          {error && (
            <Alert tone="warning" title="Couldn't reach the server">
              Showing the last data we had.
            </Alert>
          )}

          <div className="overview-stats">
            <div className="vp-card">
              <Stat label="CPU" icon={Cpu} value={percentValue(data.cpu_pct)} unit="%" />
            </div>
            <div className="vp-card">
              <Stat
                label="Memory used"
                icon={MemoryStick}
                value={data.mem_used === null ? null : formatBytes(data.mem_used)}
                hint={
                  data.mem_used === null
                    ? undefined
                    : data.mem_limit === null
                      ? 'no limit'
                      : `of ${formatBytes(data.mem_limit)}`
                }
              />
            </div>
            <div className="vp-card">
              <Stat label="Restarts" icon={RotateCw} value={data.restart_count} />
            </div>
            <div className="vp-card">
              <Stat
                label="Uptime"
                icon={Clock}
                value={running && data.started_at ? formatUptime(data.started_at, now) : null}
              />
            </div>
          </div>

          <div className="vp-card">
            <DescriptionList label="Container facts" items={facts} />
          </div>

          {data.repo_link && (
            <section className="page-section" aria-labelledby="repo-h">
              <h2 id="repo-h">Repository</h2>
              <div className="vp-card">
                <ContainerRepo container={name} link={data.repo_link} onChanged={() => void reload()} />
              </div>
            </section>
          )}

          <section className="page-section" aria-labelledby="cpu-h">
            <h2 id="cpu-h">CPU, {phrase}</h2>
            <div className="vp-card">
              <TimeSeriesChart
                label={`CPU, ${phrase}`}
                unit="%"
                dateAxis={range === '7d' || range === '30d'}
                series={[
                  {
                    name: 'CPU',
                    color: 'var(--chart-1)',
                    points: data.metrics.points.map((p) => ({
                      ts: p.ts,
                      value: p.cpu_pct,
                    })),
                  },
                ]}
              />
            </div>
          </section>
          <section className="page-section" aria-labelledby="mem-h">
            <h2 id="mem-h">Memory, {phrase}</h2>
            <div className="vp-card">
              <TimeSeriesChart
                label={`Memory, ${phrase}`}
                unit="bytes"
                dateAxis={range === '7d' || range === '30d'}
                series={[
                  {
                    name: 'Memory used',
                    color: 'var(--chart-2)',
                    points: data.metrics.points.map((p) => ({
                      ts: p.ts,
                      value: p.mem_used,
                    })),
                  },
                ]}
              />
            </div>
          </section>
        </>
      )}
    </div>
  )
}
