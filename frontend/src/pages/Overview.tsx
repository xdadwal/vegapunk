import { Container, Cpu, HardDrive, MemoryStick, RefreshCw, Server } from 'lucide-react'

import { Icon } from '../components/Icon'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { PageHeader } from '../components/PageHeader'
import { Bone, PageSkeleton, SectionSkeleton, StatSkeleton, TabsSkeleton } from '../components/PageSkeleton'
import { Stat } from '../components/Stat'
import { formatAgo, formatBytes, percentValue as percent, errorText } from '../format'
import type { ContainerItem, FindingList, Host, HostMetrics, Source } from '../types'
import { usePolling } from '../usePolling'
import { CaptureAlerts } from './CaptureAlerts'
import { hostStatus } from './hostStatus'
import { NeedsAttention } from './NeedsAttention'
import './overview.css'

function share(used: number, total: number): number | null {
  return total > 0 ? (used / total) * 100 : null
}

/** The hosts card's hint: the host's name while it reports, else when it last did. */
function hostHint(name: string, source: Source, now: Date): string {
  if (source.ok && !source.stale) return name
  if (!source.last_success_at) return source.error ? `${name} isn't reporting` : `${name} is starting`
  return `${name} last reported ${formatAgo(source.last_success_at, now)}`
}

function attention(count: number): string {
  return `${count} ${count === 1 ? 'needs' : 'need'} attention`
}

export default function Overview() {
  const host = usePolling<Host>('/host')
  const metrics = usePolling<HostMetrics>('/host/metrics?range=1h')
  const findings = usePolling<FindingList>('/findings?status=open')
  const containers = usePolling<{ total: number; items: ContainerItem[] }>('/containers')
  const h = host.data

  if (host.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Overview" />
        <PageSkeleton label="Loading the overview">
          <div className="overview-stats">
            <StatSkeleton />
            <StatSkeleton hint={false} />
            <StatSkeleton trend hint={false} />
            <StatSkeleton trend />
            <StatSkeleton trend />
          </div>
          <SectionSkeleton title="Needs attention">
            <TabsSkeleton count={3} width={72} />
            <div className="attention-panel">
              <Bone className="vp-bone-block" width="100%" height={64} />
              <Bone className="vp-bone-block" width="100%" height={64} />
            </div>
          </SectionSkeleton>
        </PageSkeleton>
      </div>
    )
  }

  if (!h) {
    return (
      <div className="page-stack">
        <PageHeader title="Overview" />
        <EmptyState
          kind="error"
          title="Couldn't load the overview"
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
  const { host: hostSource, docker } = h.capture.sources
  const starting = !h.latest && [hostSource, docker].every((s) => !s.ok && !s.error && !s.last_success_at)
  const hostName = h.name || h.hostname || 'This host'
  const hostOnline = hostStatus(hostSource) === 'online'
  const total = h.containers.total
  const description = [
    `1 host and ${total} ${total === 1 ? 'container' : 'containers'}`,
    h.latest && `last sync ${formatAgo(h.latest.observed_at, now)}`,
  ]
    .filter(Boolean)
    .join(' · ')

  const points = metrics.data?.points
  const trend = (pick: 'cpu_pct' | 'mem_pct' | 'disk_pct') => points?.map((p) => p[pick])
  const latest = h.latest

  return (
    <div className="page-stack">
      <PageHeader title="Overview" description={description} />
      {host.error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      <CaptureAlerts capture={h.capture} />

      {starting ? (
        <EmptyState title="Nothing to show yet">Vegapunk is starting its first capture.</EmptyState>
      ) : (
        <>
          <div className="overview-stats">
            <div className="vp-card vp-card-linked">
              <Stat
                compact
                to="/hosts/local"
                label="Hosts online"
                icon={Server}
                value={`${hostOnline ? 1 : 0} of 1`}
                hint={hostHint(hostName, hostSource, now)}
              />
            </div>
            <div className="vp-card vp-card-linked">
              <Stat
                compact
                to="/containers"
                label="Containers running"
                icon={Container}
                value={`${h.containers.running} of ${h.containers.total}`}
                hint={h.containers.needs_attention > 0 ? attention(h.containers.needs_attention) : undefined}
              />
            </div>
            <div className="vp-card">
              <Stat
                compact
                label="Average CPU"
                icon={Cpu}
                value={percent(latest?.cpu_pct ?? null)}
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
                value={percent(latest ? share(latest.mem_used, latest.mem_total) : null)}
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
                value={percent(latest ? share(latest.disk_used, latest.disk_total) : null)}
                unit="%"
                hint={latest ? `${formatBytes(latest.disk_used)} of ${formatBytes(latest.disk_total)}` : undefined}
                trend={trend('disk_pct')}
                trendLabel="Storage, last hour"
              />
            </div>
          </div>

          <NeedsAttention
            host={h}
            findings={findings.data}
            containers={containers.data?.items}
            now={now}
            findingsFailed={Boolean(findings.error)}
            containersFailed={Boolean(containers.error)}
          />
        </>
      )}
    </div>
  )
}
