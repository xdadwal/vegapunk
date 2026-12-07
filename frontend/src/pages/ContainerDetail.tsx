import { Bot, Clock, Cpu, MemoryStick, RefreshCw, RotateCw } from 'lucide-react'
import { Link, useParams } from 'react-router'

import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ContainerRepo } from '../components/ContainerRepo'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { OpenFindings } from '../components/OpenFindings'
import { PageHeader } from '../components/PageHeader'
import { RangeTabs } from '../components/RangeTabs'
import {
  ChartCardsLoading,
  ChartSkeleton,
  PageSkeleton,
  SectionSkeleton,
  StatSkeleton,
  TabsSkeleton,
} from '../components/PageSkeleton'
import { Stat } from '../components/Stat'
import { StatusBadge } from '../components/StatusBadge'
import { containerLabel } from '../containerStatus'
import { TimeSeriesChart } from '../components/TimeSeriesChart'
import type { ChartUnit } from '../components/TimeSeriesChart'
import { rangeBounds, RANGES, useRange } from '../ranges'
import { formatAgo, formatBytes, formatDayTime, formatUptime, percentValue, zoneLabel, errorText } from '../format'
import type { ContainerDetail as Detail } from '../types'
import { usePolling } from '../usePolling'
import './overview.css'
import './host.css'

type Point = Detail['metrics']['points'][number]
type Metric = Exclude<keyof Point, 'ts'>

/** Whether the container gave any of these readings in the range: a container with host
 * networking gets no Network section; one without block I/O stats at all, no Disk section. */
function has(points: Point[], ...metrics: Metric[]): boolean {
  return points.some((p) => metrics.some((m) => p[m] !== null))
}

/** One reading's history as a chart card, titled without the range (the tabs show it). */
function Chart({
  title,
  phrase,
  unit,
  dateAxis,
  bounds,
  points,
  pick,
  color,
}: {
  title: string
  phrase: string
  unit: ChartUnit
  dateAxis: boolean
  /** The range's start and end, for an empty chart's time axis. */
  bounds: { from: string; to: string }
  points: Point[]
  pick: Metric
  color: string
}) {
  return (
    <div className="vp-card">
      <h3 className="host-chart-title">{title}</h3>
      <TimeSeriesChart
        label={`${title}, ${phrase}`}
        unit={unit}
        dateAxis={dateAxis}
        {...bounds}
        series={[{ name: title, color, points: points.map((p) => ({ ts: p.ts, value: p[pick] })) }]}
      />
    </div>
  )
}

export default function ContainerDetail() {
  const { name = '' } = useParams()
  const [range, setRange] = useRange()
  // A day or more of history changes slowly, so it is refreshed less often.
  const { data, error, loading, reload } = usePolling<Detail>(
    `/containers/${encodeURIComponent(name)}?range=${range}`,
    { intervalMs: range === '1h' ? 5000 : 30_000 },
  )
  // The cards' trend lines show the last hour whatever range the charts are set to.
  const lastHour = usePolling<Detail>(`/containers/${encodeURIComponent(name)}?range=1h`, { intervalMs: 5000 })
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

  // The container's own facts are the same at every range: while another range's history
  // loads, the last hour's copy keeps the cards and the range tabs on screen.
  const info = data ?? lastHour.data
  const now = info ? new Date(info.now) : null
  // One conversation per container: carry it on if it exists, otherwise start it.
  const askAgent = info && (
    <Link
      className="vp-btn vp-btn-secondary"
      to={
        info.conversation_id
          ? `/agent?c=${encodeURIComponent(info.conversation_id)}`
          : `/agent?container=${encodeURIComponent(name)}`
      }
    >
      <Icon icon={Bot} />
      {info.conversation_id ? 'Chat with agent' : 'Chat with agent'}
    </Link>
  )
  const running = !info?.removed && info?.state === 'running'
  const stopped = !info?.removed && (info?.state === 'exited' || info?.state === 'dead')
  // The image and the last sync under the name, as Host gives its count and last sync.
  const description = info
    ? [info.image, info.seen_at && now && `last sync ${formatAgo(info.seen_at, now)}`].filter(Boolean).join(' · ')
    : undefined
  const trend = (pick: 'cpu_pct' | 'mem_used') => lastHour.data?.metrics.points.map((p) => p[pick])
  const dateAxis = range === '7d' || range === '30d'
  const bounds = rangeBounds(range)

  return (
    <div className="page-stack">
      <PageHeader
        title={name}
        mono
        breadcrumbs={crumbs}
        description={description}
        meta={info && <StatusBadge status={info.status} label={containerLabel(info)} />}
        actions={askAgent}
      />

      {!info || !now ? (
        <PageSkeleton label="Loading the container">
          <div className="overview-stats host-stats">
            <StatSkeleton trend hint={false} />
            <StatSkeleton trend />
            <StatSkeleton />
            <StatSkeleton />
          </div>
          <TabsSkeleton count={RANGES.length} width={24} />
          <SectionSkeleton title="CPU and memory">
            <ChartSkeleton title="CPU" />
            <ChartSkeleton title="Memory used" />
          </SectionSkeleton>
          <SectionSkeleton title="Disk">
            <div className="host-charts">
              <ChartSkeleton title="Disk reads" />
              <ChartSkeleton title="Disk writes" />
            </div>
          </SectionSkeleton>
          <SectionSkeleton title="Network">
            <div className="host-charts">
              <ChartSkeleton title="Received" />
              <ChartSkeleton title="Sent" />
            </div>
          </SectionSkeleton>
        </PageSkeleton>
      ) : (
        <>
          <OpenFindings subject={name} />
          {info.removed && <Alert tone="info" title="This container was removed from the host." />}
          {error && (
            <Alert tone="warning" title="Couldn't reach the server">
              Showing the last data we had.
            </Alert>
          )}

          <div className="overview-stats host-stats">
            <div className="vp-card">
              <Stat
                compact
                label="CPU"
                icon={Cpu}
                value={percentValue(info.cpu_pct)}
                unit="%"
                trend={trend('cpu_pct')}
                trendLabel="CPU trend, last hour"
              />
            </div>
            <div className="vp-card">
              <Stat
                compact
                label="Memory used"
                icon={MemoryStick}
                value={info.mem_used === null ? null : formatBytes(info.mem_used)}
                hint={
                  info.mem_used === null
                    ? undefined
                    : info.mem_limit === null
                      ? 'no limit'
                      : `of ${formatBytes(info.mem_limit)}`
                }
                trend={trend('mem_used')}
                trendLabel="Memory trend, last hour"
              />
            </div>
            <div className="vp-card">
              <Stat
                compact
                label="Restarts"
                icon={RotateCw}
                value={info.restart_count}
                hint={info.restarts_24h > 0 ? `${info.restarts_24h} in the last 24 h` : 'none in the last 24 h'}
              />
            </div>
            <div className="vp-card">
              {stopped ? (
                <Stat
                  compact
                  label="Stopped"
                  icon={Clock}
                  value={info.stopped_at ? formatAgo(info.stopped_at, now) : null}
                  hint={info.exit_code !== null && info.exit_code !== 0 ? `code ${info.exit_code}` : undefined}
                />
              ) : (
                <Stat
                  compact
                  label="Uptime"
                  icon={Clock}
                  value={running && info.started_at ? formatUptime(info.started_at, now) : null}
                  hint={
                    running && info.started_at ? `since ${formatDayTime(info.started_at)} ${zoneLabel()}` : undefined
                  }
                />
              )}
            </div>
          </div>

          {info.repo_link && (
            <section className="page-section" aria-labelledby="repo-h">
              <h2 id="repo-h">Repository</h2>
              <div className="vp-card">
                <ContainerRepo container={name} link={info.repo_link} onChanged={() => void reload()} />
              </div>
            </section>
          )}

          <RangeTabs value={range} onChange={setRange} />
          <section className="page-section" aria-labelledby="usage-h">
            <h2 id="usage-h">CPU and memory</h2>
            {loading || !data ? (
              <ChartCardsLoading
                className="page-stack"
                label={`CPU and memory, ${phrase}`}
                titles={['CPU', 'Memory used']}
              />
            ) : (
              <div className="page-stack">
                <Chart
                  title="CPU"
                  phrase={phrase}
                  unit="%"
                  dateAxis={dateAxis}
                  bounds={bounds}
                  points={data.metrics.points}
                  pick="cpu_pct"
                  color="var(--chart-1)"
                />
                <Chart
                  title="Memory used"
                  phrase={phrase}
                  unit="bytes"
                  dateAxis={dateAxis}
                  bounds={bounds}
                  points={data.metrics.points}
                  pick="mem_used"
                  color="var(--chart-2)"
                />
              </div>
            )}
          </section>
          {has((data ?? info).metrics.points, 'disk_read', 'disk_write') && (
            <section className="page-section" aria-labelledby="disk-h">
              <h2 id="disk-h">Disk</h2>
              {data ? (
                <div className="host-charts">
                  <Chart
                    title="Disk reads"
                    phrase={phrase}
                    unit="bytes/s"
                    dateAxis={dateAxis}
                    bounds={bounds}
                    points={data.metrics.points}
                    pick="disk_read"
                    color="var(--chart-3)"
                  />
                  <Chart
                    title="Disk writes"
                    phrase={phrase}
                    unit="bytes/s"
                    dateAxis={dateAxis}
                    bounds={bounds}
                    points={data.metrics.points}
                    pick="disk_write"
                    color="var(--chart-4)"
                  />
                </div>
              ) : (
                <ChartCardsLoading
                  className="host-charts"
                  label={`Disk, ${phrase}`}
                  titles={['Disk reads', 'Disk writes']}
                />
              )}
            </section>
          )}
          {has((data ?? info).metrics.points, 'net_rx', 'net_tx') && (
            <section className="page-section" aria-labelledby="net-h">
              <h2 id="net-h">Network</h2>
              {data ? (
                <div className="host-charts">
                  <Chart
                    title="Received"
                    phrase={phrase}
                    unit="bytes/s"
                    dateAxis={dateAxis}
                    bounds={bounds}
                    points={data.metrics.points}
                    pick="net_rx"
                    color="var(--chart-5)"
                  />
                  <Chart
                    title="Sent"
                    phrase={phrase}
                    unit="bytes/s"
                    dateAxis={dateAxis}
                    bounds={bounds}
                    points={data.metrics.points}
                    pick="net_tx"
                    color="var(--chart-6)"
                  />
                </div>
              ) : (
                <ChartCardsLoading className="host-charts" label={`Network, ${phrase}`} titles={['Received', 'Sent']} />
              )}
            </section>
          )}
        </>
      )}
    </div>
  )
}
