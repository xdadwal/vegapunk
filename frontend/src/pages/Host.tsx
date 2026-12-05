import { Bot, Cpu, Gauge, HardDrive, MemoryStick, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { DescriptionList } from '../components/DescriptionList'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { Input } from '../components/Input'
import { OpenFindings } from '../components/OpenFindings'
import { PageHeader } from '../components/PageHeader'
import { RangeTabs } from '../components/RangeTabs'
import { Skeleton } from '../components/Skeleton'
import { StatusBadge } from '../components/StatusBadge'
import { Stat } from '../components/Stat'
import { TimeSeriesChart } from '../components/TimeSeriesChart'
import type { ChartSeries, ChartUnit } from '../components/TimeSeriesChart'
import {
  formatAgo,
  formatBytes,
  formatCelsius,
  formatDayTime,
  formatNumber,
  formatPercent,
  formatRate,
  formatUptime,
  percentValue,
  zoneLabel,
  errorText,
} from '../format'
import { RANGES } from '../ranges'
import type { RangeId } from '../ranges'
import type { Host, HostDetail, HostMetrics, HostSeries, HostSeriesMetric, Source } from '../types'
import { usePolling } from '../usePolling'
import { CaptureAlerts } from './CaptureAlerts'
import './host.css'
import './overview.css'

/** A chart stays readable with a few lines: the busiest instances are drawn, the table lists all. */
const MAX_LINES = 4
const COLORS = ['var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)']
const HIGH = 90
const RAISED = 75
// What Docker reports as the operating system when it is Docker Desktop's own VM.
const DOCKER_DESKTOP = 'Docker Desktop'

function share(used: number, total: number): number | null {
  return total > 0 ? (used / total) * 100 : null
}

function lastValue(points: { value: number | null }[]): number {
  return points.findLast((p) => p.value !== null)?.value ?? -Infinity
}

/** The busiest instances as chart lines over one shared set of times (an instance that
 * appeared part-way has no value before then). */
function chartLines(data: HostSeries): ChartSeries[] {
  const busiest = [...data.instances].sort((a, b) => lastValue(b.points) - lastValue(a.points)).slice(0, MAX_LINES)
  const shown = data.instances.filter((i) => busiest.includes(i))
  const times = [...new Set(shown.flatMap((i) => i.points.map((p) => p.ts)))].sort()
  return shown.map((instance, n) => {
    const at = new Map(instance.points.map((p) => [p.ts, p.value]))
    return {
      name: instance.instance || 'Host',
      color: COLORS[n],
      points: times.map((ts) => ({ ts, value: at.get(ts) ?? null })),
    }
  })
}

type HistoryProps = {
  host: string
  metric: HostSeriesMetric
  range: RangeId
  title: string
  unit: ChartUnit
  yMax?: number
}

/** One metric's history as a chart card. */
function History({ host, metric, range, title, unit, yMax }: HistoryProps) {
  const { data, error } = usePolling<HostSeries>(
    `/hosts/${encodeURIComponent(host)}/series?metric=${metric}&range=${range}`,
    { intervalMs: range === '1h' ? 15_000 : 60_000 },
  )
  const phrase = RANGES.find((r) => r.id === range)?.phrase ?? ''
  const label = `${title}, ${phrase}`
  return (
    <div className="vp-card">
      <h3 className="host-chart-title">{label}</h3>
      {data ? (
        <TimeSeriesChart
          label={label}
          unit={unit}
          yMax={yMax}
          dateAxis={range === '7d' || range === '30d'}
          series={chartLines(data)}
        />
      ) : error ? (
        <EmptyState kind="error" compact headingLevel={3} title="Couldn't load the chart">
          The numbers above still update. It tries again on its own.
        </EmptyState>
      ) : (
        <Skeleton variant="block" height={200} label={`Loading ${label}`} />
      )}
    </div>
  )
}

/** A usage bar, as the design system's meter: grey, ink from 75%, pastel red from 90%. The number
 * is always shown beside it, so the colour is never the only signal. */
function Bar({ value, label }: { value: number; label: string }) {
  const shown = Math.max(0, Math.min(100, value))
  const tone = shown >= HIGH ? 'danger' : shown >= RAISED ? 'accent' : 'brand'
  return (
    <div
      className="vp-meter-track host-bar"
      role="meter"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(shown)}
    >
      <div className={`vp-meter-fill vp-meter-${tone}`} style={{ width: `${shown}%` }} />
    </div>
  )
}

/** Whether the host is being read: Online while capture succeeds, Stale when it has gone quiet,
 * Offline when the last read failed. */
function HostStatus({ source }: { source: Source }) {
  // No capture yet, no error, and not overdue: Vegapunk has just started.
  if (!source.ok && source.error === null && source.last_success_at === null && !source.stale)
    return <StatusBadge status="unknown" label="Starting" />
  if (!source.ok) return <StatusBadge status="offline" label="Not reporting" />
  if (source.stale) return <StatusBadge status="degraded" label="Stale" />
  return <StatusBadge status="online" />
}

const rate = (value: number | null) => (value === null ? '—' : formatRate(value))

type RenameProps = { host: string; current: string | null; reported: string | null; onDone: (saved: boolean) => void }

/** Give the host a name of your own. The host reports its own, but that is not always the one
 * you know it by: under Docker Desktop it is always "docker-desktop". */
function RenameHost({ host, current, reported, onDone }: RenameProps) {
  const { request } = useAuth()
  const [name, setName] = useState(current ?? '')
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  async function save(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setFailure(null)
    try {
      await request(`/hosts/${encodeURIComponent(host)}`, { method: 'PUT', body: { name: name.trim() || null } })
      onDone(true)
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
      setBusy(false)
    }
  }

  return (
    <form className="vp-card host-rename" onSubmit={save} noValidate>
      <Input
        label="Name for this host"
        autoComplete="off"
        maxLength={60}
        value={name}
        onChange={(e) => setName(e.target.value)}
        error={failure ?? undefined}
        hint={
          reported
            ? `The host calls itself ${reported}. Leave this empty to show that.`
            : "Leave this empty to show the host's own name."
        }
      />
      <div className="host-rename-actions">
        <Button type="submit" variant="primary" loading={busy}>
          Save
        </Button>
        <Button disabled={busy} onClick={() => onDone(false)}>
          Cancel
        </Button>
      </div>
    </form>
  )
}

export default function HostPage() {
  const { host: key = '' } = useParams()
  const [range, setRange] = useState<RangeId>('1h')
  const [renaming, setRenaming] = useState(false)
  const base = `/hosts/${encodeURIComponent(key)}`
  const host = usePolling<Host>(base)
  const detail = usePolling<HostDetail>(`${base}/detail`)
  const metrics = usePolling<HostMetrics>(`${base}/metrics?range=${range}`, {
    intervalMs: range === '1h' ? 5000 : 30_000,
  })
  const phrase = RANGES.find((r) => r.id === range)?.phrase ?? ''
  const h = host.data
  const d = detail.data

  if (!h && host.error?.status === 404) {
    return (
      <div className="page-stack">
        <PageHeader title="Host" />
        <EmptyState
          title={`No host named “${key}”`}
          action={
            <Link className="vp-btn vp-btn-secondary" to="/">
              Back to the overview
            </Link>
          }
        />
      </div>
    )
  }

  if (host.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Host" />
        <Skeleton variant="block" count={2} label="Loading the host" />
      </div>
    )
  }

  if (!h) {
    return (
      <div className="page-stack">
        <PageHeader title="Host" />
        <EmptyState
          kind="error"
          title="Couldn't load the host"
          action={
            <Button onClick={() => void host.reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(host.error?.detail, 'Capture keeps running, and your containers are not affected.')}
        </EmptyState>
      </div>
    )
  }

  const now = new Date(h.now)
  const latest = h.latest
  const points = metrics.data?.points
  const dateAxis = range === '7d' || range === '30d'
  const swapShare = d?.swap ? share(d.swap.used, d.swap.total) : null
  const facts = [
    ...(h.name ? [{ term: 'Name', value: h.name }] : []),
    { term: 'Host name', value: h.hostname, mono: true },
    { term: 'Operating system', value: h.os },
    { term: 'Kernel', value: h.kernel, mono: true },
    { term: 'Processor', value: d?.cpu_model ?? null },
    { term: 'Cores', value: h.cpu_count },
    { term: 'Memory', value: latest ? formatBytes(latest.mem_total) : null },
    { term: 'Swap', value: d?.swap ? (d.swap.total > 0 ? formatBytes(d.swap.total) : 'None') : null },
    { term: 'Docker', value: h.docker_version, mono: true },
    {
      term: 'Started',
      value: h.boot_time
        ? `${formatDayTime(h.boot_time)} ${zoneLabel(new Date(h.boot_time))} (up ${formatUptime(h.boot_time, now)})`
        : null,
    },
  ]

  return (
    <div className="page-stack">
      <PageHeader
        title={h.name || h.hostname || 'Host'}
        mono={!h.name && Boolean(h.hostname)}
        description={[h.name ? h.hostname : null, h.os].filter(Boolean).join(' · ') || undefined}
        meta={<HostStatus source={h.capture.sources.host} />}
        actions={
          <>
            <Button onClick={() => setRenaming(true)}>Rename</Button>
            {/* One conversation per host: carry it on if it exists, otherwise start it. */}
            <Link
              className="vp-btn vp-btn-secondary"
              to={
                h.conversation_id
                  ? `/agent?c=${encodeURIComponent(h.conversation_id)}`
                  : `/agent?host=${encodeURIComponent(key)}`
              }
            >
              <Icon icon={Bot} />
              {h.conversation_id ? 'Continue with the agent' : 'Ask agent about this host'}
            </Link>
          </>
        }
      />
      <OpenFindings subject="host" />
      {renaming && (
        <RenameHost
          host={key}
          current={h.name ?? null}
          reported={h.hostname}
          onDone={(saved) => {
            setRenaming(false)
            if (saved) void host.reload()
          }}
        />
      )}
      {host.error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      <CaptureAlerts capture={h.capture} />
      {d?.error && (
        <Alert tone="danger" title="Can't read the host's details">
          {d.error}
        </Alert>
      )}
      {d && !d.configured && (
        <Alert tone="info" title="Only the totals are captured">
          Filesystems, disks, network, load and temperatures need the host mounted read-only into Vegapunk. The install
          guide has the three lines to add to <code>compose.yaml</code>.
        </Alert>
      )}
      {h.os === DOCKER_DESKTOP && (
        <Alert tone="info" title="This is Docker Desktop's virtual machine, not your computer">
          Docker Desktop runs containers inside a small Linux machine of its own, and that machine is all Vegapunk can
          see. The name, processor, memory, filesystems, disks and network on this page are its, not your
          computer&apos;s. What each container uses is real. Rename the host to show your computer&apos;s name.
        </Alert>
      )}
      {latest && <p className="page-note">Last capture {formatAgo(latest.observed_at, now)}</p>}

      <div className="overview-stats">
        <div className="vp-card">
          <Stat label="CPU" icon={Cpu} value={percentValue(latest?.cpu_pct ?? null)} unit="%" />
        </div>
        <div className="vp-card">
          <Stat
            label="Memory used"
            icon={MemoryStick}
            value={percentValue(latest ? share(latest.mem_used, latest.mem_total) : null)}
            unit="%"
            hint={latest ? `${formatBytes(latest.mem_used)} of ${formatBytes(latest.mem_total)}` : undefined}
          />
        </div>
        <div className="vp-card">
          <Stat
            label="Load, 1 min"
            icon={Gauge}
            value={d?.load ? formatNumber(d.load['1']) : null}
            hint={
              d?.load ? `${formatNumber(d.load['5'])} over 5 min, ${formatNumber(d.load['15'])} over 15` : undefined
            }
          />
        </div>
        <div className="vp-card">
          <Stat
            label="Swap used"
            icon={HardDrive}
            value={percentValue(swapShare)}
            unit="%"
            hint={
              d?.swap
                ? d.swap.total > 0
                  ? `${formatBytes(d.swap.used)} of ${formatBytes(d.swap.total)}`
                  : 'no swap'
                : undefined
            }
          />
        </div>
      </div>

      <div className="vp-card">
        <DescriptionList label="Host facts" items={facts} />
      </div>

      {/* The time range applies to the charts below, so it sits where they start. */}
      <RangeTabs value={range} onChange={setRange} />
      <section className="page-section" aria-labelledby="host-cpu-h">
        <h2 id="host-cpu-h">CPU and memory, {phrase}</h2>
        {points ? (
          <div className="vp-card">
            <TimeSeriesChart
              label={`CPU and memory, ${phrase}`}
              unit="%"
              yMax={100}
              dateAxis={dateAxis}
              series={[
                { name: 'CPU', color: 'var(--chart-1)', points: points.map((p) => ({ ts: p.ts, value: p.cpu_pct })) },
                {
                  name: 'Memory',
                  color: 'var(--chart-2)',
                  points: points.map((p) => ({ ts: p.ts, value: p.mem_pct })),
                },
              ]}
            />
          </div>
        ) : metrics.error ? (
          <EmptyState kind="error" compact headingLevel={3} title="Couldn't load the chart">
            The numbers above still update. It tries again on its own.
          </EmptyState>
        ) : (
          <Skeleton variant="block" height={200} label="Loading the chart" />
        )}
        {d && d.cores.length > 0 && (
          <div className="vp-card">
            <h3 className="host-chart-title">Each core, now</h3>
            <div className="host-cores">
              {d.cores.map((core) => (
                <div key={core.name} className="host-core">
                  <span className="host-core-name">{core.name}</span>
                  <Bar value={core.pct} label={`Core ${core.name}`} />
                  <span className="host-core-value">{formatPercent(core.pct)}</span>
                </div>
              ))}
            </div>
          </div>
        )}
        {d?.load && <History host={key} metric="load1" range={range} title="Load, 1 min" unit="number" />}
      </section>

      {d && d.filesystems.length > 0 && (
        <section className="page-section" aria-labelledby="host-fs-h">
          <h2 id="host-fs-h">Filesystems</h2>
          <div className="vp-card host-table-wrap">
            <table className="vp-table">
              <caption className="vp-sr-only">Filesystems</caption>
              <thead>
                <tr>
                  <th scope="col">Mounted at</th>
                  <th scope="col">Device</th>
                  <th scope="col">Type</th>
                  <th scope="col">Used</th>
                </tr>
              </thead>
              <tbody>
                {d.filesystems.map((fs) => {
                  const pct = share(fs.used, fs.total) ?? 0
                  return (
                    <tr key={fs.mount}>
                      <th scope="row" className="vp-mono">
                        {fs.mount}
                      </th>
                      <td className="vp-mono">{fs.device ?? '—'}</td>
                      <td>{fs.fstype ?? '—'}</td>
                      <td>
                        <div className="host-usage">
                          <Bar value={pct} label={`${fs.mount} used`} />
                          <span>
                            {formatPercent(pct)}, {formatBytes(fs.used)} of {formatBytes(fs.total)}
                          </span>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <History host={key} metric="fs_pct" range={range} title="Storage used" unit="%" yMax={100} />
        </section>
      )}

      {d && d.disks.length > 0 && (
        <section className="page-section" aria-labelledby="host-disk-h">
          <h2 id="host-disk-h">Disks</h2>
          <div className="vp-card host-table-wrap">
            <table className="vp-table">
              <caption className="vp-sr-only">Disks</caption>
              <thead>
                <tr>
                  <th scope="col">Disk</th>
                  <th scope="col" className="host-num">
                    Reading
                  </th>
                  <th scope="col" className="host-num">
                    Writing
                  </th>
                </tr>
              </thead>
              <tbody>
                {d.disks.map((disk) => (
                  <tr key={disk.name}>
                    <th scope="row" className="vp-mono">
                      {disk.name}
                    </th>
                    <td className="host-num">{rate(disk.disk_read)}</td>
                    <td className="host-num">{rate(disk.disk_write)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="host-charts">
            <History host={key} metric="disk_read" range={range} title="Disk reads" unit="bytes/s" />
            <History host={key} metric="disk_write" range={range} title="Disk writes" unit="bytes/s" />
          </div>
        </section>
      )}

      {d && d.interfaces.length > 0 && (
        <section className="page-section" aria-labelledby="host-net-h">
          <h2 id="host-net-h">Network</h2>
          <div className="vp-card host-table-wrap">
            <table className="vp-table">
              <caption className="vp-sr-only">Network interfaces</caption>
              <thead>
                <tr>
                  <th scope="col">Interface</th>
                  <th scope="col" className="host-num">
                    Receiving
                  </th>
                  <th scope="col" className="host-num">
                    Sending
                  </th>
                </tr>
              </thead>
              <tbody>
                {d.interfaces.map((link) => (
                  <tr key={link.name}>
                    <th scope="row" className="vp-mono">
                      {link.name}
                    </th>
                    <td className="host-num">{rate(link.net_rx)}</td>
                    <td className="host-num">{rate(link.net_tx)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="host-charts">
            <History host={key} metric="net_rx" range={range} title="Received" unit="bytes/s" />
            <History host={key} metric="net_tx" range={range} title="Sent" unit="bytes/s" />
          </div>
        </section>
      )}

      {d && d.temperatures.length > 0 && (
        <section className="page-section" aria-labelledby="host-temp-h">
          <h2 id="host-temp-h">Temperatures</h2>
          <div className="vp-card">
            <DescriptionList
              label="Temperatures now"
              items={d.temperatures.map((t) => ({ term: t.name, value: formatCelsius(t.temp) }))}
            />
          </div>
          <History host={key} metric="temp" range={range} title="Temperatures" unit="°C" />
        </section>
      )}
    </div>
  )
}
