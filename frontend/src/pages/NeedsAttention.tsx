import { Bot } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { Alert } from '../components/Alert'
import { HostCard } from '../components/HostCard'
import { Icon } from '../components/Icon'
import { Pagination } from '../components/Pagination'
import { ServiceRow } from '../components/ServiceRow'
import { Tabs } from '../components/Tabs'
import { formatAgo } from '../format'
import type { ContainerItem, FindingList, Host, Status } from '../types'
import { hostStatus } from './hostStatus'

const PAGE_SIZE = 5
const WORST_FIRST: Record<Status, number> = { offline: 0, degraded: 1, unknown: 2, online: 3 }

type TabId = 'findings' | 'hosts' | 'containers'

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`
}

type Props = {
  host: Host
  findings: FindingList | undefined
  containers: ContainerItem[] | undefined
  now: Date
}

/** Open findings, hosts and containers that need a look, a tab each, five to a page. Shows
 * nothing when every list is empty (or couldn't be read). */
export function NeedsAttention({ host, findings, containers, now }: Props) {
  const [tab, setTab] = useState<TabId>('findings')
  const [page, setPage] = useState(0)

  const openFindings = findings?.items ?? []
  const status = hostStatus(host.capture.sources.host)
  const hosts = status === 'online' ? [] : [host]
  const badContainers = (containers ?? [])
    .filter((c) => !c.removed && c.status !== 'online')
    .sort((a, b) => WORST_FIRST[a.status] - WORST_FIRST[b.status])

  const counts: Record<TabId, number> = {
    findings: openFindings.length,
    hosts: hosts.length,
    containers: badContainers.length,
  }
  if (counts.findings + counts.hosts + counts.containers === 0) return null

  const from = page * PAGE_SIZE
  const to = from + PAGE_SIZE
  const lead: Record<TabId, string> = {
    findings: plural(counts.findings, 'open finding', 'open findings'),
    hosts: `${counts.hosts} of 1 hosts need attention`,
    containers: `${counts.containers} of ${host.containers.total} containers need attention`,
  }
  const empty: Record<TabId, string> = {
    findings: 'No open findings.',
    hosts: 'The host is reporting.',
    containers: 'Every container is online.',
  }
  const latest = host.latest
  const lastSuccess = host.capture.sources.host.last_success_at

  return (
    <section className="page-section" aria-labelledby="attention-h">
      <h2 id="attention-h">Needs attention</h2>
      <Tabs
        label="Needs attention"
        idBase="attention"
        value={tab}
        onChange={(id) => {
          setTab(id)
          setPage(0)
        }}
        tabs={[
          { id: 'findings', label: 'Findings', note: String(counts.findings) },
          { id: 'hosts', label: 'Hosts', note: String(counts.hosts) },
          { id: 'containers', label: 'Containers', note: String(counts.containers) },
        ]}
      />
      <div className="attention-bar">
        <p className="page-note">{lead[tab]}</p>
        <Pagination
          total={counts[tab]}
          pageSize={PAGE_SIZE}
          page={page}
          onPageChange={setPage}
          label={{ findings: 'Findings pages', hosts: 'Host pages', containers: 'Container pages' }[tab]}
          itemLabel={tab}
        />
      </div>
      <div
        className="attention-panel"
        role="tabpanel"
        id={`attention-panel-${tab}`}
        aria-labelledby={`attention-tab-${tab}`}
      >
        {counts[tab] === 0 ? (
          <p className="page-note">{empty[tab]}</p>
        ) : tab === 'findings' ? (
          openFindings.slice(from, to).map((f) => (
            <Alert
              key={f.id}
              tone="info"
              title={f.title}
              action={
                <Link className="vp-btn vp-btn-secondary vp-btn-sm" to={`/findings/${encodeURIComponent(f.id)}`}>
                  Open finding
                </Link>
              }
            >
              <code className="vp-mono">{f.subject}</code> · first seen {formatAgo(f.first_seen_at, now)}
            </Alert>
          ))
        ) : tab === 'hosts' ? (
          <div className="vp-grid">
            {hosts.slice(from, to).map((x) => (
              <HostCard
                key={x.key ?? 'local'}
                to="/hosts/local"
                name={x.name || x.hostname || 'This host'}
                os={x.os ?? undefined}
                status={status}
                cpu={latest?.cpu_pct ?? undefined}
                memory={latest && latest.mem_total > 0 ? (latest.mem_used / latest.mem_total) * 100 : undefined}
                containers={x.containers.total}
                lastSeen={lastSuccess ? formatAgo(lastSuccess, now) : undefined}
              />
            ))}
          </div>
        ) : (
          <div className="vp-list" role="table" aria-label="Containers that need attention">
            {badContainers.slice(from, to).map((c) => (
              <ServiceRow
                key={c.id}
                name={c.name}
                to={`/containers/${encodeURIComponent(c.name)}`}
                status={c.status}
                actions={
                  <Link className="vp-btn vp-btn-ghost vp-btn-sm" to={`/agent?container=${encodeURIComponent(c.name)}`}>
                    <Icon icon={Bot} />
                    Ask agent
                  </Link>
                }
              />
            ))}
          </div>
        )}
      </div>
    </section>
  )
}
