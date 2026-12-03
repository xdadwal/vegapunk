import { Bot, FilterX, History as HistoryIcon, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Icon } from '../components/Icon'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Skeleton } from '../components/Skeleton'
import { formatDayTime, zoneLabel, errorText } from '../format'
import type { Conversation } from '../types'
import { usePolling } from '../usePolling'
import './history.css'
import './overview.css'

export default function History() {
  const { request } = useAuth()
  const list = usePolling<{ items: Conversation[] }>('/agent/conversations', { intervalMs: 30_000 })
  const [query, setQuery] = useState('')
  const [confirming, setConfirming] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [deleted, setDeleted] = useState<Set<string>>(new Set())
  const [failure, setFailure] = useState<string | null>(null)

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
  const shown = text ? all.filter((c) => c.title.toLowerCase().includes(text.toLowerCase())) : all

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
            resetLabel="Reset search"
            active={query !== ''}
            onReset={() => setQuery('')}
            status={<FilterCount shown={shown.length} total={all.length} />}
          >
            <Input
              label="Search conversations"
              placeholder="words from the title"
              autoComplete="off"
              spellCheck={false}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </FilterBar>
          {shown.length === 0 ? (
            <EmptyState
              kind="no-results"
              compact
              title={`No conversations match “${text}”`}
              action={
                <Button size="sm" onClick={() => setQuery('')}>
                  <Icon icon={FilterX} />
                  Reset search
                </Button>
              }
            />
          ) : (
            <ul className="vp-list" aria-label="Conversations">
              {shown.map((c) => (
                <li key={c.id} className="vp-service vp-service-linked history-row">
                  <div className="vp-service-main">
                    <div className="vp-service-name">
                      <Link className="vp-card-link" to={`/agent?c=${encodeURIComponent(c.id)}`}>
                        {c.title}
                      </Link>
                    </div>
                    {c.finding_id !== null && (
                      <div className="vp-service-meta">
                        {c.finding_title ? `About finding: ${c.finding_title}` : 'About a finding'}
                      </div>
                    )}
                    {c.finding_id === null && c.container_name && (
                      <div className="vp-service-meta">
                        About container: <span className="vp-mono">{c.container_name}</span>
                      </div>
                    )}
                    {c.finding_id === null && !c.container_name && c.host_key && (
                      <div className="vp-service-meta">
                        {c.host_name ? (
                          <>
                            About host: <span className="vp-mono">{c.host_name}</span>
                          </>
                        ) : (
                          'About the host'
                        )}
                      </div>
                    )}
                    <div className="vp-service-meta">
                      {formatDayTime(c.updated_at)} {zoneLabel(new Date(c.updated_at))}
                      {c.answering && (
                        <>
                          {' · '}
                          <span className="history-answering">Answering…</span>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="history-actions">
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
                  </div>
                </li>
              ))}
            </ul>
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
