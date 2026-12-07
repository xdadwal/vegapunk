import { Bot, Boxes, FilterX, RefreshCw } from 'lucide-react'
import type { ReactNode } from 'react'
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
import { StatusBadge } from '../components/StatusBadge'
import { containerLabel } from '../containerStatus'
import { errorText, formatAgo, formatBytes, formatPercent, formatUptime } from '../format'
import type { ContainerItem, Host, Status } from '../types'
import { usePolling } from '../usePolling'
import { oneOf, pageOf, pageParam, sortOf, sortParams, useUrlState } from '../useUrlState'
import { CaptureAlerts } from './CaptureAlerts'
import './overview.css'
import './containers.css'

const STATUS_OPTIONS = [
  { value: 'any', label: 'Any status' },
  { value: 'online', label: 'Running' },
  { value: 'degraded', label: 'Restarting, paused or unhealthy' },
  { value: 'offline', label: 'Exited or dead' },
  { value: 'unknown', label: 'No status' },
]

const PAGE = 10
const STATUSES = STATUS_OPTIONS.map((o) => o.value) as ('any' | Status)[]
const DEFAULT_SORT: Sort = { key: 'status', dir: 'asc' }

// Worst first: what needs attention sorts to the top.
const SEVERITY: Record<Status, number> = { offline: 0, degraded: 1, unknown: 2, online: 3 }

/** Under a stopped container's status: "stopped 3 h ago · code 1", leaving out a clean exit's
 * code 0. Nothing for a running container, or before the server's clock is known. */
function stopLine(c: ContainerItem, now: Date | null) {
  const parts = [
    c.stopped_at && now ? `stopped ${formatAgo(c.stopped_at, now)}` : null,
    c.exit_code !== null && c.exit_code !== 0 ? `code ${c.exit_code}` : null,
  ].filter(Boolean)
  return parts.length ? <span className="container-stop">{parts.join(' · ')}</span> : null
}

function columns(now: Date | null): Column<ContainerItem>[] {
  return [
    { key: 'name', header: 'Container', mono: true, sortable: true },
    {
      key: 'status',
      header: 'Status',
      sortable: true,
      sortValue: (c) => SEVERITY[c.status],
      render: (c) => (
        <>
          <StatusBadge status={c.status} label={containerLabel(c)} />
          {stopLine(c, now)}
        </>
      ),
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
  // Search, filter, sort and page live in the URL, so Back from a container shows the list as it was.
  const [view, setView] = useUrlState({ q: '', status: 'any', sort: '', dir: '', page: '' })
  const query = view.q
  const status = oneOf(view.status, STATUSES, 'any')
  const page = pageOf(view.page)
  const reset = () => setView({ q: '', status: 'any', page: '' })

  // The same filters while loading and after, so the page doesn't move when the list arrives.
  function filters(count?: ReactNode) {
    return (
      <FilterBar
        resetLabel="Reset search and filters"
        active={query !== '' || status !== 'any'}
        onReset={reset}
        status={count}
      >
        <Input
          label="Search containers"
          placeholder="Search by name or image"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => setView({ q: e.target.value, page: '' })}
        />
        <Select
          label="Status"
          options={STATUS_OPTIONS}
          value={status}
          onChange={(e) => setView({ status: e.target.value, page: '' })}
        />
      </FilterBar>
    )
  }

  if (!list.loading && !list.data) {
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

  // While the first list loads, the page is already laid out: header, filters and the table's
  // skeleton rows. The filters are the same element before and after, so typing isn't lost.
  const loading = list.loading
  const items = list.data?.items ?? []
  const dockerRead = host.data?.capture.sources.docker.last_success_at != null
  const running = items.filter((c) => c.status === 'online').length
  const text = query.trim()
  const needle = text.toLowerCase()
  const shown = items.filter(
    (c) =>
      (!needle || c.name.toLowerCase().includes(needle) || c.image.toLowerCase().includes(needle)) &&
      (status === 'any' || c.status === status),
  )
  const cols = columns(host.data ? new Date(host.data.now) : null)
  const sortable = cols.filter((c) => c.sortable).map((c) => c.key)
  const sort = sortOf(view.sort, view.dir, sortable, DEFAULT_SORT)
  const sorted = sortRows(shown, cols, sort)
  // A reload or a delete can leave the page past the end: show the last one.
  const current = Math.min(page, Math.max(0, Math.ceil(sorted.length / PAGE) - 1))

  return (
    <div className="page-stack">
      <PageHeader
        title="Containers"
        description={
          loading
            ? undefined
            : `${items.length} Docker ${items.length === 1 ? 'container' : 'containers'} · ${running} running`
        }
      />
      {list.error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      {host.data && <CaptureAlerts capture={host.data.capture} />}

      {!loading && items.length === 0 ? (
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
          {filters(loading ? undefined : <FilterCount shown={shown.length} total={items.length} />)}
          {loading ? (
            <DataTable caption="Containers" columns={cols} rows={[]} rowKey={(c) => c.id} loading />
          ) : shown.length === 0 ? (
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
                onSortChange={(next) => setView({ ...sortParams(next, DEFAULT_SORT), page: '' })}
              />
              <Pagination
                className="table-pages"
                total={sorted.length}
                pageSize={PAGE}
                page={current}
                onPageChange={(next) => setView({ page: pageParam(next) })}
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
