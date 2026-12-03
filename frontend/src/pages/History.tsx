import { Bot, FilterX, History as HistoryIcon, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { DataTable } from '../components/DataTable'
import { sortRows, timeValue } from '../components/table'
import type { Column, Sort } from '../components/table'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Icon } from '../components/Icon'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Pagination } from '../components/Pagination'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { formatDayTime, zoneLabel, errorText } from '../format'
import type { Conversation } from '../types'
import { usePolling } from '../usePolling'
import './history.css'
import './overview.css'

const PAGE = 10

/** What a conversation is about: a finding, a container or the host, if anything. */
function about(c: Conversation) {
  if (c.finding_id !== null) return c.finding_title ? `Finding: ${c.finding_title}` : 'A finding'
  if (c.container_name)
    return (
      <>
        Container <span className="vp-mono">{c.container_name}</span>
      </>
    )
  if (c.host_key)
    return c.host_name ? (
      <>
        Host <span className="vp-mono">{c.host_name}</span>
      </>
    ) : (
      'The host'
    )
  return '—'
}

/** The same, as plain text for the cell's tooltip. */
function aboutText(c: Conversation): string {
  if (c.finding_id !== null) return c.finding_title ? `Finding: ${c.finding_title}` : 'A finding'
  if (c.container_name) return `Container ${c.container_name}`
  if (c.host_key) return c.host_name ? `Host ${c.host_name}` : 'The host'
  return ''
}

export default function History() {
  const { request } = useAuth()
  const list = usePolling<{ items: Conversation[] }>('/agent/conversations', { intervalMs: 30_000 })
  const [query, setQuery] = useState('')
  const [container, setContainer] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [deleted, setDeleted] = useState<Set<string>>(new Set())
  const [failure, setFailure] = useState<string | null>(null)
  const [sort, setSort] = useState<Sort>({ key: 'updated_at', dir: 'desc' })
  const [page, setPage] = useState(0)

  async function remove(id: string) {
    setBusy(id)
    setFailure(null)
    try {
      await request(`/agent/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
      setDeleted((current) => new Set(current).add(id))
      void list.reload()
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        setDeleted((current) => new Set(current).add(id)) // already gone: that is what was asked
        void list.reload()
      } else {
        setFailure(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
      }
    } finally {
      setBusy(null)
      setConfirming(null)
    }
  }

  const header = (
    <PageHeader
      title="History"
      description="Past conversations with the agent, newest first"
      actions={
        <Link className="vp-btn vp-btn-quiet" to="/agent">
          <Icon icon={Bot} />
          Back to the agent
        </Link>
      }
    />
  )

  if (list.loading) {
    return (
      <div className="page-stack">
        {header}
        <Skeleton variant="service" count={5} label="Loading conversations" />
      </div>
    )
  }

  if (!list.data) {
    return (
      <div className="page-stack">
        {header}
        <EmptyState
          kind="error"
          title="Couldn't load conversations"
          action={
            <Button onClick={() => void list.reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(list.error?.detail, 'Your conversations are not affected.')}
        </EmptyState>
      </div>
    )
  }

  const all = list.data.items.filter((c) => !deleted.has(c.id))
  const asking = confirming === null ? undefined : all.find((c) => c.id === confirming)
  const text = query.trim()
  // The containers conversations were started from, to filter by; a pick no longer in the list
  // (its conversations deleted) stays offered so the filter can be seen and cleared.
  const containers = [...new Set([...all.flatMap((c) => (c.container_name ? [c.container_name] : [])), container])]
    .filter(Boolean)
    .sort()
  const shown = all.filter(
    (c) =>
      (!text || c.title.toLowerCase().includes(text.toLowerCase())) && (!container || c.container_name === container),
  )
  const reset = () => {
    setQuery('')
    setContainer('')
    setPage(0)
  }
  const columns: Column<Conversation>[] = [
    { key: 'title', header: 'Conversation', sortable: true, width: '45%', truncate: (c) => c.title },
    { key: 'about', header: 'About', render: about, width: '30%', truncate: aboutText },
    {
      key: 'updated_at',
      header: 'Last message',
      align: 'right',
      sortable: true,
      defaultDir: 'desc',
      sortValue: (c) => timeValue(c.updated_at),
      render: (c) => (
        <>
          {formatDayTime(c.updated_at)} {zoneLabel(new Date(c.updated_at))}
          {c.answering && <span className="history-answering"> · Answering…</span>}
        </>
      ),
    },
    {
      key: 'delete',
      header: 'Delete',
      align: 'right',
      render: (c) => (
        <Button
          size="sm"
          variant="ghost"
          loading={busy === c.id}
          disabled={busy !== null}
          aria-label={`Delete “${c.title}”`}
          onClick={() => setConfirming(c.id)}
        >
          Delete
        </Button>
      ),
    },
  ]
  const sorted = sortRows(shown, columns, sort)

  // A reload or a delete can leave the page past the end: show the last one.
  const current = Math.min(page, Math.max(0, Math.ceil(sorted.length / PAGE) - 1))
  return (
    <div className="page-stack">
      {header}
      {failure && <Alert tone="danger" title={failure} />}

      {all.length === 0 ? (
        <EmptyState
          title="No conversations yet"
          icon={HistoryIcon}
          action={
            <Link className="vp-btn vp-btn-primary" to="/agent">
              Ask the agent
            </Link>
          }
        >
          Conversations with the agent are kept here so you can pick one up again.
        </EmptyState>
      ) : (
        <>
          <FilterBar
            resetLabel="Reset search and filters"
            active={query !== '' || container !== ''}
            onReset={reset}
            status={<FilterCount shown={shown.length} total={all.length} />}
          >
            <Input
              label="Search conversations"
              placeholder="words from the title"
              autoComplete="off"
              spellCheck={false}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setPage(0)
              }}
            />
            {containers.length > 0 && (
              <Select
                label="Container"
                options={[{ value: '', label: 'Any container' }, ...containers.map((n) => ({ value: n, label: n }))]}
                value={container}
                onChange={(e) => {
                  setContainer(e.target.value)
                  setPage(0)
                }}
              />
            )}
          </FilterBar>
          {shown.length === 0 ? (
            <EmptyState
              kind="no-results"
              compact
              title={text ? `No conversations match “${text}”` : 'No conversations match'}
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
                caption="Conversations"
                columns={columns}
                rows={sorted.slice(current * PAGE, (current + 1) * PAGE)}
                rowKey={(c) => c.id}
                rowHref={(c) => `/agent?c=${encodeURIComponent(c.id)}`}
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
                label="Conversation pages"
                itemLabel="conversations"
              />
            </>
          )}
          <ConfirmDialog
            open={asking !== undefined}
            title={`Delete “${asking?.title ?? ''}”?`}
            confirmLabel="Delete conversation"
            tone="danger"
            busy={busy !== null}
            onCancel={() => setConfirming(null)}
            onConfirm={() => asking && void remove(asking.id)}
          >
            Its messages, and the log lines the agent read for it, are deleted. This can't be undone.
          </ConfirmDialog>
        </>
      )}
    </div>
  )
}
