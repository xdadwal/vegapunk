import { Boxes, FilterX, RefreshCw } from 'lucide-react'
import { useState } from 'react'

import { Icon } from '../components/Icon'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ContainerRow } from '../components/ContainerRow'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { errorText } from '../format'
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

export default function Containers() {
  const list = usePolling<{ total: number; items: ContainerItem[] }>('/containers')
  const host = usePolling<Host>('/host')
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<'any' | Status>('any')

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
  }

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
              onChange={(e) => setQuery(e.target.value)}
            />
            <Select
              label="Status"
              options={STATUS_OPTIONS}
              value={status}
              onChange={(e) => setStatus(e.target.value as 'any' | Status)}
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
            <div className="vp-list" role="table" aria-label="Containers">
              {shown.map((c) => (
                <ContainerRow key={c.id} container={c} />
              ))}
            </div>
          )}
        </>
      )}
    </div>
  )
}
