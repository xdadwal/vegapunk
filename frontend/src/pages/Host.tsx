import { Bot, Check, Container, Cpu, HardDrive, MemoryStick, Pencil, RefreshCw, Thermometer, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { DataTable } from '../components/DataTable'
import { DescriptionList } from '../components/DescriptionList'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { OpenFindings } from '../components/OpenFindings'
import { PageHeader } from '../components/PageHeader'
import { RangeTabs } from '../components/RangeTabs'
import {
  ChartLoading,
  ChartSkeleton,
  FactsSkeleton,
  PageSkeleton,
  SectionSkeleton,
  StatSkeleton,
  TabsSkeleton,
} from '../components/PageSkeleton'
import { StatusBadge } from '../components/StatusBadge'
import { Stat } from '../components/Stat'
import { TimeSeriesChart } from '../components/TimeSeriesChart'
import type { ChartSeries, ChartUnit } from '../components/TimeSeriesChart'
import type { Column } from '../components/table'
import {
  formatAgo,
  formatBytes,
  formatDayTime,
  formatPercent,
  formatUptime,
  percentValue,
  zoneLabel,
  errorText,
} from '../format'
import { rangeBounds, RANGES, useRange } from '../ranges'
import type { RangeId } from '../ranges'
import type { Host, HostDetail, HostMetrics, HostSeries, HostSeriesMetric, Source } from '../types'

type Filesystem = HostDetail['filesystems'][number]
import { usePolling } from '../usePolling'
import { CaptureAlerts } from './CaptureAlerts'
import './host.css'
import './overview.css'

/** A chart stays readable with a few lines: the busiest instances are drawn, the table lists all. */
const MAX_LINES = 4
/** The design system's eight chart colours; a chart of every instance cycles through them. */
const COLORS = Array.from({ length: 8 }, (_, i) => `var(--chart-${i + 1})`)
const HIGH = 90
const RAISED = 75

type Sensor = HostDetail['temperatures'][number]

/** How far past its own limits a sensor is: 2 at its critical limit, 1 at its high one. */
function pastLimit(t: Sensor): number {
  if (t.temp_crit !== null && t.temp >= t.temp_crit) return 2
  if (t.temp_high !== null && t.temp >= t.temp_high) return 1
  return 0
}

/** Names of a CPU's own sensor: Intel's package and per-core sensors, AMD's Tctl/Tdie, the
 * x86 package thermal zone, and chips named for the CPU or SoC (a Raspberry Pi's `cpu_thermal`). */
const CPU_SENSOR = /package id|tctl|tdie|x86_pkg_temp|coretemp|k10temp|cpu|soc/i
/** Of a CPU's sensors, the one for the whole chip rather than one core. */
const WHOLE_CHIP = /package id|tctl|tdie|x86_pkg_temp/i

function hottestOf(sensors: Sensor[]): Sensor | null {
  return sensors.reduce<Sensor | null>((top, t) => (!top || t.temp > top.temp ? t : top), null)
}

/** The host's one temperature, for the card and the chart: the CPU's whole-chip sensor, else its
 * hottest CPU sensor, else the hottest sensor of all. One steady source reads better than a
 * changing hottest or an average of unrelated parts; the Running hot check still watches every
 * sensor against its own limits. */
export function mainSensor(sensors: Sensor[]): Sensor | null {
  const cpu = sensors.filter((t) => CPU_SENSOR.test(t.name))
  return hottestOf(cpu.filter((t) => WHOLE_CHIP.test(t.name))) ?? hottestOf(cpu) ?? hottestOf(sensors)
}

/** The card's line: the sensor's name, after "High" or "Critical" once it reaches that limit
 * of its own. */
function hottestHint(t: Sensor): string {
  const past = pastLimit(t)
  return past === 2 ? `Critical · ${t.name}` : past === 1 ? `High · ${t.name}` : t.name
}

/** The most cores the CPU chart can draw: the server sends at most this many instances of a
 * series, the busiest (`MAX_SERIES_INSTANCES` in `api/payloads.py`). */
const SERIES_MAX = 16

/** What load is, under its chart. */
const LOAD_MEANING = `Processes waiting for CPU or disk. Times in ${zoneLabel()}.`

function share(used: number, total: number): number | null {
  return total > 0 ? (used / total) * 100 : null
}

function lastValue(points: { value: number | null }[]): number {
  return points.findLast((p) => p.value !== null)?.value ?? -Infinity
}

/** The busiest instances as chart lines over one shared set of times (an instance that
 * appeared part-way has no value before then); with `all`, every instance, in name order. */
function chartLines(data: HostSeries, all = false, nameOf?: (instance: string) => string): ChartSeries[] {
  const busiest = [...data.instances].sort((a, b) => lastValue(b.points) - lastValue(a.points)).slice(0, MAX_LINES)
  const shown = all
    ? [...data.instances].sort((a, b) => a.instance.localeCompare(b.instance, undefined, { numeric: true }))
    : data.instances.filter((i) => busiest.includes(i))
  const times = [...new Set(shown.flatMap((i) => i.points.map((p) => p.ts)))].sort()
  return shown.map((instance, n) => {
    const at = new Map(instance.points.map((p) => [p.ts, p.value]))
    return {
      name: nameOf ? nameOf(instance.instance) : instance.instance || 'Host',
      color: COLORS[n % COLORS.length],
      points: times.map((ts) => ({ ts, value: at.get(ts) ?? null })),
    }
  })
}

/** The series with only `instance`, or as it is when it hasn't that one. */
function pick(data: HostSeries, instance: string): HostSeries {
  const one = data.instances.filter((i) => i.instance === instance)
  return one.length ? { ...data, instances: one } : data
}

type HistoryProps = {
  host: string
  metric: HostSeriesMetric
  range: RangeId
  title: string
  unit: ChartUnit
  yMax?: number
  /** Draw every instance, not only the busiest four. */
  all?: boolean
  /** The legend's name for an instance. */
  nameOf?: (instance: string) => string
  /** The line above the chart, in place of "Times in UTC" (say the zone in it too). */
  description?: string
  /** Draw only this instance (if the series has it). */
  only?: string
}

/** One metric's history as a chart card. */
function History({ host, metric, range, title, unit, yMax, all, nameOf, description, only }: HistoryProps) {
  const { data, error } = usePolling<HostSeries>(
    `/hosts/${encodeURIComponent(host)}/series?metric=${metric}&range=${range}`,
    { intervalMs: range === '1h' ? 15_000 : 60_000 },
  )
  const phrase = RANGES.find((r) => r.id === range)?.phrase ?? ''
  const label = `${title}, ${phrase}`
  return (
    <div className="vp-card">
      <h3 className="host-chart-title">{title}</h3>
      {data ? (
        <TimeSeriesChart
          label={label}
          unit={unit}
          yMax={yMax}
          dateAxis={range === '7d' || range === '30d'}
          {...rangeBounds(range)}
          series={chartLines(only ? pick(data, only) : data, all, nameOf)}
          description={description}
        />
      ) : error ? (
        <EmptyState kind="error" compact headingLevel={3} title="Couldn't load the chart">
          The numbers above still update. It tries again on its own.
        </EmptyState>
      ) : (
        <ChartLoading label={label} />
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

// The filesystems table, sortable like the other lists: the fullest first on Used.
const FS_COLUMNS: Column<Filesystem>[] = [
  { key: 'mount', header: 'Mounted at', mono: true, sortable: true },
  { key: 'device', header: 'Device', mono: true, sortable: true, render: (fs) => fs.device ?? '—' },
  { key: 'fstype', header: 'Type', sortable: true, render: (fs) => fs.fstype ?? '—' },
  {
    key: 'used',
    header: 'Used',
    sortable: true,
    defaultDir: 'desc',
    sortValue: (fs) => share(fs.used, fs.total),
    render: (fs) => {
      const pct = share(fs.used, fs.total) ?? 0
      return (
        <div className="host-usage">
          <Bar value={pct} label={`${fs.mount} used`} />
          <span>
            {formatPercent(pct)}, {formatBytes(fs.used)} of {formatBytes(fs.total)}
          </span>
        </div>
      )
    },
  },
]

type RenameProps = { host: string; current: string | null; reported: string | null; onDone: (saved: boolean) => void }

/** Give the host a name of your own, in place of the title. The host reports its own, but that
 * is not always the one you know it by: under Docker Desktop it is always "docker-desktop".
 * Enter saves, Escape cancels, and an empty box goes back to the reported name. */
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
    <form
      className="host-rename"
      onSubmit={save}
      noValidate
      onKeyDown={(e) => {
        if (e.key === 'Escape' && !busy) onDone(false)
      }}
    >
      <div className="host-rename-row">
        <input
          className="vp-input host-rename-input"
          aria-label="Name for this host"
          aria-describedby={failure ? 'host-rename-hint host-rename-error' : 'host-rename-hint'}
          aria-invalid={failure ? true : undefined}
          autoComplete="off"
          autoFocus
          maxLength={60}
          placeholder={reported ?? undefined}
          value={name}
          disabled={busy}
          onChange={(e) => setName(e.target.value)}
        />
        <Button type="submit" variant="ghost" size="sm" aria-label="Save" loading={busy}>
          <Icon icon={Check} />
        </Button>
        <Button variant="ghost" size="sm" aria-label="Cancel" disabled={busy} onClick={() => onDone(false)}>
          <Icon icon={X} />
        </Button>
      </div>
      <span id="host-rename-hint" className="vp-sr-only">
        {reported
          ? `The host calls itself ${reported}. Leave this empty to show that.`
          : "Leave this empty to show the host's own name."}
      </span>
      {failure && (
        <p id="host-rename-error" className="host-rename-error" role="alert">
          {failure}
        </p>
      )}
    </form>
  )
}

export default function HostPage() {
  const { host: key = '' } = useParams()
  const [range, setRange] = useRange()
  const [renaming, setRenaming] = useState(false)
  // After renaming, focus goes back to the pencil that opened it.
  const pencil = useRef<HTMLButtonElement>(null)
  const wasRenaming = useRef(false)
  useEffect(() => {
    if (wasRenaming.current && !renaming) pencil.current?.focus()
    wasRenaming.current = renaming
  }, [renaming])
  const base = `/hosts/${encodeURIComponent(key)}`
  const host = usePolling<Host>(base)
  const detail = usePolling<HostDetail>(`${base}/detail`)
  // The cards' trend lines show the last hour whatever range the charts below are set to.
  const lastHour = usePolling<HostMetrics>(`${base}/metrics?range=1h`, { intervalMs: 5000 })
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
        <PageSkeleton label="Loading the host">
          <div className="overview-stats host-stats">
            <StatSkeleton hint={false} />
            <StatSkeleton trend hint={false} />
            <StatSkeleton trend />
            <StatSkeleton trend />
            <StatSkeleton />
          </div>
          <div className="vp-card">
            <div className="host-facts">
              <div>
                <h2 className="host-facts-title">System</h2>
                <FactsSkeleton rows={5} />
              </div>
              <div>
                <h2 className="host-facts-title">Hardware</h2>
                <FactsSkeleton rows={4} />
              </div>
            </div>
          </div>
          <TabsSkeleton count={RANGES.length} width={24} />
          <SectionSkeleton title="CPU and memory">
            <ChartSkeleton title="CPU per core" />
            <div className="host-charts">
              <ChartSkeleton title="Memory used" />
              <ChartSkeleton title="Load, 1 min" />
            </div>
          </SectionSkeleton>
        </PageSkeleton>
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
  const trend = (pick: 'cpu_pct' | 'mem_pct' | 'disk_pct') => lastHour.data?.points.map((p) => p[pick])
  const needs = h.containers.needs_attention
  const hottest = d ? mainSensor(d.temperatures) : null
  // The facts in two groups, side by side: what runs on the host, and what it runs on.
  const system = [
    ...(h.name ? [{ term: 'Name', value: h.name }] : []),
    { term: 'Host name', value: h.hostname, mono: true },
    { term: 'Operating system', value: h.os },
    { term: 'Kernel', value: h.kernel, mono: true },
    { term: 'Docker', value: h.docker_version, mono: true },
    {
      term: 'Started',
      value: h.boot_time ? `${formatDayTime(h.boot_time)} ${zoneLabel()} (up ${formatUptime(h.boot_time, now)})` : null,
    },
  ]
  const hardware = [
    { term: 'Processor', value: d?.cpu_model ?? null },
    { term: 'Cores', value: h.cpu_count },
    { term: 'Memory', value: latest ? formatBytes(latest.mem_total) : null },
    {
      term: 'Swap',
      value: d?.swap
        ? d.swap.total > 0
          ? `${formatBytes(d.swap.used)} of ${formatBytes(d.swap.total)} used`
          : 'None'
        : null,
    },
  ]

  return (
    <div className="page-stack">
      <PageHeader
        title={h.name || h.hostname || 'Host'}
        mono={!h.name && Boolean(h.hostname)}
        description={[
          `${h.containers.total} ${h.containers.total === 1 ? 'container' : 'containers'}`,
          latest && `last sync ${formatAgo(latest.observed_at, now)}`,
        ]
          .filter(Boolean)
          .join(' · ')}
        titleEdit={
          renaming ? (
            <RenameHost
              host={key}
              current={h.name ?? null}
              reported={h.hostname}
              onDone={(saved) => {
                setRenaming(false)
                if (saved) void host.reload()
              }}
            />
          ) : undefined
        }
        meta={
          <>
            {!renaming && (
              <Button ref={pencil} variant="ghost" size="sm" aria-label="Rename host" onClick={() => setRenaming(true)}>
                <Icon icon={Pencil} />
              </Button>
            )}
            <HostStatus source={h.capture.sources.host} />
          </>
        }
        actions={
          <>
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
              Ask agent
            </Link>
          </>
        }
      />
      <OpenFindings subject="host" />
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

      {/* The same cards as Overview, for this host, and its load. */}
      <div className="overview-stats host-stats">
        <div className="vp-card vp-card-linked">
          <Stat
            compact
            to="/containers"
            label="Containers running"
            icon={Container}
            value={`${h.containers.running} of ${h.containers.total}`}
            hint={needs > 0 ? `${needs} ${needs === 1 ? 'needs' : 'need'} attention` : undefined}
          />
        </div>
        <div className="vp-card">
          <Stat
            compact
            label="Average CPU"
            icon={Cpu}
            value={percentValue(latest?.cpu_pct ?? null)}
            unit="%"
            trend={trend('cpu_pct')}
            trendLabel="Average CPU, last hour"
          />
        </div>
        <div className="vp-card">
          <Stat
            compact
            label="Memory used"
            icon={MemoryStick}
            value={percentValue(latest ? share(latest.mem_used, latest.mem_total) : null)}
            unit="%"
            hint={latest ? `${formatBytes(latest.mem_used)} of ${formatBytes(latest.mem_total)}` : undefined}
            trend={trend('mem_pct')}
            trendLabel="Memory, last hour"
          />
        </div>
        <div className="vp-card">
          <Stat
            compact
            label="Storage used"
            icon={HardDrive}
            value={percentValue(latest ? share(latest.disk_used, latest.disk_total) : null)}
            unit="%"
            hint={latest ? `${formatBytes(latest.disk_used)} of ${formatBytes(latest.disk_total)}` : undefined}
            trend={trend('disk_pct')}
            trendLabel="Storage, last hour"
          />
        </div>
        <div className="vp-card">
          <Stat
            compact
            label="Temperature"
            icon={Thermometer}
            value={hottest ? hottest.temp.toFixed(1) : null}
            unit={hottest ? '°C' : undefined}
            hint={hottest ? hottestHint(hottest) : d ? 'No sensors on this host' : undefined}
          />
        </div>
      </div>

      <div className="vp-card">
        <div className="host-facts" role="group" aria-label="Host facts">
          <div>
            <h2 className="host-facts-title">System</h2>
            <DescriptionList label="System" items={system} />
          </div>
          <div>
            <h2 className="host-facts-title">Hardware</h2>
            <DescriptionList label="Hardware" items={hardware} />
          </div>
        </div>
      </div>

      {/* The time range applies to the charts below, so it sits where they start. */}
      <RangeTabs value={range} onChange={setRange} />
      <section className="page-section" aria-labelledby="host-cpu-h">
        <h2 id="host-cpu-h">CPU and memory</h2>
        {/* Every core, so full width. */}
        <History
          host={key}
          metric="cpu_core"
          range={range}
          title="CPU per core"
          unit="%"
          yMax={100}
          all
          nameOf={(core) => `Core ${core}`}
          description={
            h.cpu_count !== null && h.cpu_count > SERIES_MAX
              ? `The ${SERIES_MAX} busiest of ${h.cpu_count} cores. Times in ${zoneLabel()}.`
              : undefined
          }
        />
        <div className="host-charts">
          <div className="vp-card">
            <h3 className="host-chart-title">Memory used</h3>
            {points ? (
              <TimeSeriesChart
                label={`Memory used, ${phrase}`}
                unit="%"
                yMax={100}
                dateAxis={dateAxis}
                {...rangeBounds(range)}
                series={[
                  {
                    name: 'Memory',
                    color: 'var(--chart-2)',
                    points: points.map((p) => ({ ts: p.ts, value: p.mem_pct })),
                  },
                ]}
              />
            ) : metrics.error ? (
              <EmptyState kind="error" compact headingLevel={3} title="Couldn't load the chart">
                The numbers above still update. It tries again on its own.
              </EmptyState>
            ) : (
              <ChartLoading label={`Memory used, ${phrase}`} />
            )}
          </div>
          {d?.load && (
            <History
              host={key}
              metric="load1"
              range={range}
              title="Load, 1 min"
              unit="number"
              description={LOAD_MEANING}
            />
          )}
        </div>
      </section>

      {d && (d.filesystems.length > 0 || d.disks.length > 0) && (
        <section className="page-section" aria-labelledby="host-storage-h">
          <h2 id="host-storage-h">Storage</h2>
          {d.filesystems.length > 0 && (
            <DataTable
              className="host-table"
              caption="Filesystems"
              columns={FS_COLUMNS}
              rows={d.filesystems}
              rowKey={(fs) => fs.mount}
            />
          )}
          {d.disks.length > 0 && (
            <div className="host-charts">
              <History host={key} metric="disk_read" range={range} title="Disk reads" unit="bytes/s" />
              <History host={key} metric="disk_write" range={range} title="Disk writes" unit="bytes/s" />
            </div>
          )}
        </section>
      )}

      {d && d.interfaces.length > 0 && (
        <section className="page-section" aria-labelledby="host-net-h">
          <h2 id="host-net-h">Network</h2>
          <div className="host-charts">
            <History host={key} metric="net_rx" range={range} title="Received" unit="bytes/s" />
            <History host={key} metric="net_tx" range={range} title="Sent" unit="bytes/s" />
          </div>
        </section>
      )}

      {d && d.temperatures.length > 0 && (
        <section className="page-section" aria-labelledby="host-temp-h">
          <h2 id="host-temp-h">Temperature</h2>
          <History host={key} metric="temp" range={range} title="Temperature" unit="°C" only={hottest?.name} />
        </section>
      )}
    </div>
  )
}
