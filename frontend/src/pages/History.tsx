import { ArrowLeft, Bot, FilterX, History as HistoryIcon, RefreshCw, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { plainAgentText } from '../components/agentPlain'
import { AgentInline } from '../components/AgentText'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { DataTable } from '../components/DataTable'
import { sortRows, timeValue } from '../components/table'
import type { Column, Sort } from '../components/table'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Icon } from '../components/Icon'
import { useToast } from '../components/toast-context'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Pagination } from '../components/Pagination'
import { Select } from '../components/Select'
import { formatDayTime, zoneLabel, errorText } from '../format'
import type { Conversation } from '../types'
import { usePolling } from '../usePolling'
import { pageOf, pageParam, sortOf, sortParams, useUrlState } from '../useUrlState'
import './history.css'
import './overview.css'

const PAGE = 10

/** What a conversation is about: a finding, a container or the host, if anything. */
function about(c: Conversation) {
  if (c.finding_id !== null)
    return c.finding_title ? (
      <>
        Finding: <AgentInline text={c.finding_title} />
      </>
    ) : (
      'A finding'
    )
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
  if (c.finding_id !== null) return c.finding_title ? `Finding: ${plainAgentText(c.finding_title)}` : 'A finding'
  if (c.container_name) return `Container ${c.container_name}`
  if (c.host_key) return c.host_name ? `Host ${c.host_name}` : 'The host'
  return ''
}

/** "3 chats", "1 chat". */
const count = (n: number) => `${n} ${n === 1 ? 'chat' : 'chats'}`

const DEFAULT_SORT: Sort = { key: 'updated_at', dir: 'desc' }

export default function History() {
  const { request } = useAuth()
  const list = usePolling<{ items: Conversation[] }>('/agent/conversations', { intervalMs: 30_000 })
  // Search, filter, sort and page live in the URL, so Back from a chat shows the list as it was.
  const [view, setView] = useUrlState({ q: '', container: '', sort: '', dir: '', page: '' })
  const query = view.q
  const container = view.container
  const page = pageOf(view.page)
  const [confirming, setConfirming] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [deleted, setDeleted] = useState<Set<string>>(new Set())
  const [failure, setFailure] = useState<string | null>(null)
  const toast = useToast()
  // The chats ticked for a bulk delete. Not URL state: it is cleared whenever the rows shown change.
  const [picked, setPicked] = useState<string[]>([])
  const [bulkOpen, setBulkOpen] = useState(false)
  const [bulkBusy, setBulkBusy] = useState(false)
  const change = (patch: Parameters<typeof setView>[0]) => {
    setPicked([])
    setView(patch)
  }

  async function removeSelected(ids: string[]) {
    setBulkBusy(true)
    setFailure(null)
    const gone: string[] = []
    const failed: string[] = []
    for (const id of ids) {
      try {
        await request(`/agent/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
        gone.push(id)
      } catch (error) {
        if (error instanceof ApiError && error.status === 404)
          gone.push(id) // already gone
        else failed.push(id)
      }
    }
    setDeleted((current) => new Set([...current, ...gone]))
    setPicked(failed)
    setBulkOpen(false)
    setBulkBusy(false)
    if (gone.length > 0) {
      toast.show({ tone: 'success', title: `Deleted ${gone.length} ${gone.length === 1 ? 'chat' : 'chats'}` })
      void list.reload()
    }
    if (failed.length > 0)
      setFailure(`Couldn't delete ${failed.length} ${failed.length === 1 ? 'chat' : 'chats'}. They are still selected.`)
  }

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
      description="List of old chats with agent."
      actions={
        <Link className="vp-btn vp-btn-quiet" to="/agent">
          <Icon icon={ArrowLeft} />
          Back to the agent
        </Link>
      }
    />
  )

  const columns: Column<Conversation>[] = [
    {
      key: 'title',
      header: 'Title',
      sortable: true,
      width: '45%',
      render: (c) => <AgentInline text={c.title} />,
      sortValue: (c) => plainAgentText(c.title),
      truncate: (c) => plainAgentText(c.title),
    },
    { key: 'about', header: 'About', render: about, width: '30%', truncate: aboutText },
    {
      key: 'updated_at',
      header: 'Last message',
      sortable: true,
      defaultDir: 'desc',
      sortValue: (c) => timeValue(c.updated_at),
      render: (c) => (
        <>
          {formatDayTime(c.updated_at)} {zoneLabel()}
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
          className="row-delete"
          aria-label={`Delete “${plainAgentText(c.title)}”`}
          title="Delete chat"
          onClick={() => setConfirming(c.id)}
        >
          <Icon icon={Trash2} />
        </Button>
      ),
    },
  ]
  const sort = sortOf(
    view.sort,
    view.dir,
    columns.filter((c) => c.sortable).map((c) => c.key),
    DEFAULT_SORT,
  )
  const reset = () => change({ q: '', container: '', page: '' })
  const searchInput = (
    <Input
      label="Search chats"
      placeholder="Search by chat title"
      autoComplete="off"
      spellCheck={false}
      value={query}
      onChange={(e) => change({ q: e.target.value, page: '' })}
    />
  )

  if (!list.loading && !list.data) {
    return (
      <div className="page-stack">
        {header}
        <EmptyState
          kind="error"
          title="Couldn't load chats"
          action={
            <Button onClick={() => void list.reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(list.error?.detail, 'Your chats are not affected.')}
        </EmptyState>
      </div>
    )
  }

  // While the first list loads, the page is already laid out: header, search and the table's
  // skeleton rows. The search is the same element before and after, so typing isn't lost.
  const loading = list.loading
  const all = (list.data?.items ?? []).filter((c) => !deleted.has(c.id))
  // Chats that left the list (deleted elsewhere, or by the 30 s refresh) drop out of the selection.
  const selection = picked.filter((id) => all.some((c) => c.id === id))
  const selectedChats = selection.flatMap((id) => all.find((c) => c.id === id) ?? [])
  const asking = confirming === null ? undefined : all.find((c) => c.id === confirming)
  const text = query.trim()
  // The containers conversations were started from, to filter by; a pick no longer in the list
  // (its conversations deleted) stays offered so the filter can be seen and cleared.
  const containers = [...new Set([...all.flatMap((c) => (c.container_name ? [c.container_name] : [])), container])]
    .filter(Boolean)
    .sort()
  const shown = all.filter(
    (c) =>
      (!text || plainAgentText(c.title).toLowerCase().includes(text.toLowerCase())) &&
      (!container || c.container_name === container),
  )
  const sorted = sortRows(shown, columns, sort)

  // A reload or a delete can leave the page past the end: show the last one.
  const current = Math.min(page, Math.max(0, Math.ceil(sorted.length / PAGE) - 1))
  return (
    <div className="page-stack">
      {header}
      {failure && <Alert tone="danger" title={failure} />}

      {!loading && all.length === 0 ? (
        <EmptyState
          title="No chats yet"
          icon={HistoryIcon}
          action={
            <Link className="vp-btn vp-btn-primary" to="/agent">
              <Icon icon={Bot} />
              Ask agent
            </Link>
          }
        >
          Chats with the agent are kept here so you can pick one up again.
        </EmptyState>
      ) : (
        <>
          <FilterBar
            resetLabel="Reset search and filters"
            active={query !== '' || container !== ''}
            onReset={reset}
            status={loading ? undefined : <FilterCount shown={shown.length} total={all.length} />}
          >
            {searchInput}
            {/* Shown while the list loads too (its choices come with it), so the bar doesn't change
             * when the list arrives; after that, only when some chat is about a container. */}
            {(loading || containers.length > 0) && (
              <Select
                label="Container"
                options={[{ value: '', label: 'Any container' }, ...containers.map((n) => ({ value: n, label: n }))]}
                value={container}
                disabled={loading}
                onChange={(e) => change({ container: e.target.value, page: '' })}
              />
            )}
          </FilterBar>
          {loading ? (
            <DataTable caption="Chats" columns={columns} rows={[]} rowKey={(c) => c.id} sort={sort} loading />
          ) : shown.length === 0 ? (
            <EmptyState
              kind="no-results"
              compact
              title={text ? `No chats match “${text}”` : 'No chats match'}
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
                caption="Chats"
                columns={columns}
                rows={sorted.slice(current * PAGE, (current + 1) * PAGE)}
                rowKey={(c) => c.id}
                rowHref={(c) => `/agent?c=${encodeURIComponent(c.id)}`}
                sort={sort}
                onSortChange={(next) => change({ ...sortParams(next, DEFAULT_SORT), page: '' })}
                selectable
                selected={selection}
                onSelectionChange={setPicked}
                rowLabel={(c) => plainAgentText(c.title)}
                hideClear
                bulkActions={() => (
                  <Button variant="danger" size="sm" onClick={() => setBulkOpen(true)}>
                    <Icon icon={Trash2} />
                    {`Delete ${count(selection.length)}`}
                  </Button>
                )}
              />
              <Pagination
                className="table-pages"
                total={sorted.length}
                pageSize={PAGE}
                page={current}
                onPageChange={(next) => change({ page: pageParam(next) })}
                label="Chat pages"
                itemLabel="chats"
              />
            </>
          )}
          <ConfirmDialog
            open={bulkOpen && selection.length > 0}
            title={`Delete ${count(selection.length)}?`}
            confirmLabel={`Delete ${count(selection.length)}`}
            tone="danger"
            busy={bulkBusy}
            onCancel={() => !bulkBusy && setBulkOpen(false)}
            onConfirm={() => void removeSelected(selection)}
          >
            <ul className="history-bulk-list">
              {selectedChats.slice(0, 10).map((c) => (
                <li key={c.id}>{plainAgentText(c.title)}</li>
              ))}
              {selectedChats.length > 10 && <li>and {selectedChats.length - 10} more</li>}
            </ul>
            Their messages, and the log lines the agent read for them, are deleted. This can't be undone.
          </ConfirmDialog>
          <ConfirmDialog
            open={asking !== undefined}
            title={`Delete “${plainAgentText(asking?.title ?? '')}”?`}
            confirmLabel="Delete chat"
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
