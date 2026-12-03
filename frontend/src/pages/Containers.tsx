import { Bot, Boxes, FilterX, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { Icon } from '../components/Icon'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { DataTable } from '../components/DataTable'
import { sortRows, timeValue } from '../components/table'
import type { Column, Sort } from '../components/table'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Pagination } from '../components/Pagination'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { StatusBadge } from '../components/StatusBadge'
import { containerLabel } from '../containerStatus'
import { errorText, formatBytes, formatPercent, formatUptime } from '../format'
import type { ContainerItem, Host, Status } from '../types'
import { usePolling } from '../usePolling'
import { CaptureAlerts } from './CaptureAlerts'
import './overview.css'

const STATUS_OPTIONS = [
  { value: 'any', label: 'Any status' },
  { value: 'online', label: 'Running' },
  { value: 'degraded', label: 'Restarting, paused or unhealthy' },
  { value: 'offline', label: 'Exited or dead' },
  { value: 'unknown', label: 'No status' },
]

const PAGE = 10

// Worst first: what needs attention sorts to the top.
const SEVERITY: Record<Status, number> = { offline: 0, degraded: 1, unknown: 2, online: 3 }

function columns(now: Date | null): Column<ContainerItem>[] {
  return [
    { key: 'name', header: 'Container', mono: true, sortable: true },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      sortValue: (c) => SEVERITY[c.status],
      render: (c) => <StatusBadge status={c.status} label={containerLabel(c)} />,
    },
    { key: 'image', header: 'Image', mono: true, sortable: true, width: '25%', truncate: (c) => c.image },
    {
      key: 'cpu_pct',
      header: 'CPU',
      align: 'right',
      sortable: true,
      defaultDir: 'desc',
      render: (c) => formatPercent(c.cpu_pct),
    },
    {
      key: 'mem_used',
      header: 'Memory',
      align: 'right',
      sortable: true,
      defaultDir: 'desc',
      render: (c) => (c.mem_used === null ? '—' : formatBytes(c.mem_used)),
    },
    { key: 'restart_count', header: 'Restarts', align: 'right', sortable: true, defaultDir: 'desc' },
    {
      key: 'uptime',
      header: 'Uptime',
      align: 'right',
      sortable: true,
      // Longest running last: a container that just restarted comes first.
      sortValue: (c) => {
        const at = c.status === 'online' ? timeValue(c.started_at) : null
        return at === null ? null : -at
      },
      render: (c) => (c.status === 'online' && c.started_at && now ? formatUptime(c.started_at, now) : '—'),
    },
    {
      key: 'repo',
      header: 'Repository',
      render: (c) =>
        c.repo ? (
          <>
            <span className="vp-mono">
              {c.repo.owner}/{c.repo.name}
            </span>
            {c.repo.update === 'available' && ' · newer release'}
          </>
        ) : (
          '—'
        ),
    },
    {
      key: 'agent',
      header: 'Agent',
      render: (c) =>
        c.status === 'online' ? null : (
          <Link className="vp-btn vp-btn-ghost vp-btn-sm" to={`/agent?container=${encodeURIComponent(c.name)}`}>
            <Icon icon={Bot} />
            Ask agent
          </Link>
        ),
    },
  ]
}

export default function Containers() {
  const list = usePolling<{ total: number; items: ContainerItem[] }>('/containers')
  const host = usePolling<Host>('/host')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<'any' | Status>('any')
  const [sort, setSort] = useState<Sort>({ key: 'status', dir: 'asc' })
  const [page, setPage] = useState(0)

  if (list.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Containers" />
        <Skeleton variant="service" count={5} label="Loading containers" />
      </div>
    )
  }

  if (!list.data) {
    return (
      <div className="page-stack">
        <PageHeader title="Containers" />
        <EmptyState
          kind="error"
          title="Couldn't load containers"
          action={
            <Button onClick={() => void list.reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(list.error?.detail, 'Your containers are not affected.')}
        </EmptyState>
      </div>
    )
  }

  const items = list.data.items
  const dockerRead = host.data?.capture.sources.docker.last_success_at != null
  const running = items.filter((c) => c.status === 'online').length
  const text = query.trim()
  const needle = text.toLowerCase()
  const shown = items.filter(
    (c) =>
      (!needle || c.name.toLowerCase().includes(needle) || c.image.toLowerCase().includes(needle)) &&
      (status === 'any' || c.status === status),
  )
  const reset = () => {
    setQuery('')
    setStatus('any')
    setPage(0)
  }
  const cols = columns(host.data ? new Date(host.data.now) : null)
  const sorted = sortRows(shown, cols, sort)
  // A reload or a delete can leave the page past the end: show the last one.
  const current = Math.min(page, Math.max(0, Math.ceil(sorted.length / PAGE) - 1))

  return (
    <div className="page-stack">
      <PageHeader
        title="Containers"
        description={`${items.length} Docker ${items.length === 1 ? 'container' : 'containers'} · ${running} running`}
      />
      {list.error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      {host.data && <CaptureAlerts capture={host.data.capture} />}

      {items.length === 0 ? (
        // "Docker has none" and "Docker was never read" are different facts.
        dockerRead ? (
          <EmptyState title="No containers" icon={Boxes}>
            Docker reports no containers on this host.
          </EmptyState>
        ) : (
          <EmptyState title="No containers recorded yet" icon={Boxes}>
            Vegapunk hasn't read Docker successfully yet.
          </EmptyState>
        )
      ) : (
        <>
          <FilterBar
            resetLabel="Reset search and filters"
            active={query !== '' || status !== 'any'}
            onReset={reset}
            status={<FilterCount shown={shown.length} total={items.length} />}
          >
            <Input
              label="Search containers"
              placeholder="name or image"
              mono
              autoComplete="off"
              spellCheck={false}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setPage(0)
              }}
            />
            <Select
              label="Status"
              options={STATUS_OPTIONS}
              value={status}
              onChange={(e) => {
                setStatus(e.target.value as 'any' | Status)
                setPage(0)
              }}
            />
          </FilterBar>
          {shown.length === 0 ? (
            <EmptyState
              kind="no-results"
              compact
              title={text ? `No containers match “${text}”` : 'No containers match'}
              action={
                <Button size="sm" onClick={reset}>
                  <Icon icon={FilterX} />
                  Reset search and filters
                </Button>
              }
            />
          ) : (
            <>
              <DataTable
                caption="Containers"
                columns={cols}
                rows={sorted.slice(current * PAGE, (current + 1) * PAGE)}
                rowKey={(c) => c.id}
                rowHref={(c) => `/containers/${encodeURIComponent(c.name)}`}
                sort={sort}
                onSortChange={(next) => {
                  setSort(next)
                  setPage(0)
                }}
              />
              <Pagination
                className="table-pages"
                total={sorted.length}
                pageSize={PAGE}
                page={current}
                onPageChange={setPage}
                label="Container pages"
                itemLabel="containers"
              />
            </>
          )}
        </>
      )}
    </div>
  )
}
