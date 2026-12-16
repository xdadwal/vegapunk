import { Activity, Check, FilterX, RefreshCw } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { plainAgentText } from '../components/agentPlain'
import { AgentInline } from '../components/AgentText'
import { useAuth } from '../auth/auth-context'
import { Icon } from '../components/Icon'
import { AgentRunList } from '../components/AgentRuns'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { DataTable } from '../components/DataTable'
import { sortRows, timeValue } from '../components/table'
import type { Column } from '../components/table'
import { EmptyState } from '../components/EmptyState'
import { FilterBar, FilterCount } from '../components/FilterBar'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import { Pagination } from '../components/Pagination'
import { Select } from '../components/Select'
import { Tabs } from '../components/Tabs'
import { AgentStateNote } from '../components/AgentStateNote'
import { StatusBadge } from '../components/StatusBadge'
import { useToast } from '../components/toast-context'
import { formatClockSafe, formatHour, errorText } from '../format'
import type { FindingChecks, FindingItem, FindingList, FindingStatus, Status } from '../types'
import { usePolling } from '../usePolling'
import { oneOf, pageOf, pageParam, sortOf, sortParams, useUrlState } from '../useUrlState'
import './findings.css'
import './overview.css'

const PAGE_SIZE = 10

// One tab per status, in the order they matter: what needs you, what you reviewed, what stopped.
// An empty tab reads like Overview's Needs attention: "All clear" / "No open findings." for the
// first, the same layout for the others.
const TABS: { id: FindingStatus; label: string; emptyTitle: string; emptyText: string }[] = [
  { id: 'open', label: 'Needs you', emptyTitle: 'All clear', emptyText: 'No open findings.' },
  { id: 'reviewed', label: 'Reviewed', emptyTitle: 'None reviewed', emptyText: 'No reviewed findings.' },
  { id: 'resolved', label: 'Resolved', emptyTitle: 'None resolved', emptyText: 'No resolved findings.' },
]

const BADGE: Record<FindingStatus, { status: Status; label: string }> = {
  open: { status: 'offline', label: 'Needs you' },
  resolved: { status: 'online', label: 'Resolved' },
  reviewed: { status: 'unknown', label: 'Reviewed' },
}

const STATUSES = TABS.map((t) => t.id)

const COLUMNS: Column<FindingItem>[] = [
  {
    key: 'title',
    header: 'Finding',
    sortable: true,
    width: '40%',
    render: (f) => <AgentInline text={f.title} />,
    sortValue: (f) => plainAgentText(f.title),
    truncate: (f) => plainAgentText(f.title),
  },
  {
    key: 'status',
    header: 'Status',
    render: (f) => (
      <div className="finding-status">
        <StatusBadge status={BADGE[f.status].status} label={BADGE[f.status].label} />
        <AgentStateNote state={f.agent_state} />
      </div>
    ),
  },
  {
    key: 'subject',
    header: 'Subject',
    mono: true,
    sortable: true,
    // Its own link to the subject's page; the row's click leaves links alone.
    render: (f) => (f.subject_link ? <Link to={f.subject_link}>{subjectLabel(f.subject)}</Link> : f.subject),
  },
  {
    key: 'first_seen_at',
    header: 'Found at',
    align: 'right',
    sortable: true,
    defaultDir: 'desc',
    sortValue: (f) => timeValue(f.first_seen_at),
    render: (f) => formatClockSafe(f.first_seen_at),
  },
]

/** How a subject reads in the filter and its link: the host's findings are about `host`. */
const subjectLabel = (subject: string) => (subject === 'host' ? 'Host' : subject)

function emptyDescription(checks: FindingChecks): string {
  const daily = `The agent checks once a day at ${formatHour(checks.hour, checks.minute ?? 0)}`
  if (checks.enabled && checks.watch_enabled)
    return `${daily} and investigates restarts, memory kills, high use and filling storage as they happen.`
  if (checks.enabled) return `${daily}. Investigation is off. Turn it on in Settings.`
  if (checks.watch_enabled) return 'Daily checks are off. Turn them on in Settings.'
  return 'Daily checks and investigation are off. Turn them on in Settings.'
}

export default function Findings() {
  const { request } = useAuth()
  const toast = useToast()
  const list = usePolling<FindingList>('/findings')
  // Search, filter, sort and page live in the URL, so Back from a finding shows the list as it was.
  const [view, setView] = useUrlState({ q: '', status: 'open', subject: '', sort: '', dir: '', page: '' })
  const query = view.q
  // One container's findings (or the host's), as its page's "See all" opens them.
  const subject = view.subject
  const status = oneOf(view.status, STATUSES, 'open')
  const page = pageOf(view.page)
  // No sort until a column is picked: then grouped by status (see `sorted` below).
  const sort = sortOf(
    view.sort,
    view.dir,
    COLUMNS.filter((c) => c.sortable).map((c) => c.key),
    null,
  )
  const [starting, setStarting] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function runCheck() {
    setStarting(true)
    setRefusal(null)
    try {
      await request('/findings/check', { method: 'POST' })
      toast.show({
        tone: 'success',
        title: 'Check started',
        description: 'New findings show up here when it finishes.',
      })
    } catch (error) {
      setRefusal(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
    }
    setStarting(false)
    void list.reload()
  }

  // Reset clears the search and the subject; the tab is where you are, not a filter.
  const reset = () => setView({ q: '', subject: '', page: '' })

  // The same filters while loading and after, so the page doesn't move when the list arrives.
  function filters(count?: ReactNode, subjects: string[] = []) {
    return (
      <FilterBar
        resetLabel="Reset search and filters"
        active={query !== '' || subject !== ''}
        onReset={reset}
        status={count}
      >
        <Input
          label="Search findings"
          placeholder="Search by title or container"
          autoComplete="off"
          spellCheck={false}
          value={query}
          onChange={(e) => setView({ q: e.target.value, page: '' })}
        />
        <Select
          label="Subject"
          options={[
            { value: '', label: 'Any subject' },
            ...subjects.map((n) => ({ value: n, label: subjectLabel(n) })),
          ]}
          value={subject}
          disabled={count === undefined}
          onChange={(e) => setView({ subject: e.target.value, page: '' })}
        />
      </FilterBar>
    )
  }

  if (!list.loading && !list.data) {
    return (
      <div className="page-stack">
        <PageHeader title="Findings" />
        <EmptyState
          kind="error"
          title="Couldn't load findings"
          action={
            <Button onClick={() => void list.reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(list.error?.detail, 'Checks and investigations keep running.')}
        </EmptyState>
      </div>
    )
  }

  // While the first list loads, the page is already laid out: header, filters and the table's
  // skeleton rows. The filters are the same element before and after, so typing isn't lost.
  const loading = list.loading
  const items = list.data?.items ?? []
  const checks = list.data?.checks
  const text = query.trim()
  const needle = text.toLowerCase()
  const matching = items.filter(
    (f) =>
      (!subject || f.subject === subject) &&
      (!needle || plainAgentText(f.title).toLowerCase().includes(needle) || f.subject.toLowerCase().includes(needle)),
  )
  // Every subject with a finding, the host first; a pick with none left stays offered so the
  // filter can be seen and cleared.
  const subjects = [...new Set([...items.map((f) => f.subject), subject])]
    .filter(Boolean)
    .sort((a, b) => (a === 'host' ? -1 : b === 'host' ? 1 : a.localeCompare(b)))
  // Each tab counts what the search leaves in it, so a search shows which tabs hold a match.
  const count = (id: FindingStatus) => matching.filter((f) => f.status === id).length
  const tab = TABS.find((t) => t.id === status) ?? TABS[0]
  const inTab = items.filter((f) => f.status === status)
  const shown = matching.filter((f) => f.status === status)
  // Newest first, as the server sends them, until a column is picked.
  const sorted = sortRows(shown, COLUMNS, sort)
  const last = Math.max(0, Math.ceil(sorted.length / PAGE_SIZE) - 1)
  const current = Math.min(page, last)
  const visible = sorted.slice(current * PAGE_SIZE, (current + 1) * PAGE_SIZE)
  const settings = <Link to="/settings">Settings</Link>
  const description = checks?.last_run_at
    ? `What the agent noticed in container logs, metrics and storage · last scheduled check ${formatClockSafe(checks.last_run_at)}`
    : 'What the agent noticed in container logs, metrics and storage'

  return (
    <div className="page-stack">
      <PageHeader
        title="Findings"
        description={description}
        actions={
          <Button loading={starting || checks?.running} disabled={!checks} onClick={() => void runCheck()}>
            <Icon icon={Activity} />
            {starting || checks?.running ? 'Checking…' : 'Run check now'}
          </Button>
        }
      />
      {refusal && <Alert tone="warning" title={refusal} />}
      {list.error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      {checks?.skipped === 'off' && (
        <Alert tone="info" title="The agent is off">
          Connect an AI provider in {settings}, or switch the agent on there, so it can check for problems. Monitoring
          keeps working without it.
        </Alert>
      )}
      {checks?.skipped === 'key_rejected' && (
        <Alert tone="danger" title="Your AI provider rejected the API key">
          Checks are paused. Save a working key in {settings}.
        </Alert>
      )}
      {checks?.skipped === 'unsupported' && (
        <Alert tone="warning" title="Your AI provider can't give structured answers">
          Checks can't run with this model. Change the model in {settings}.
        </Alert>
      )}
      {checks?.last_error && (
        <Alert tone="danger" title="The last check failed">
          {checks.last_error}
        </Alert>
      )}

      {checks && items.length === 0 ? (
        <EmptyState title="No findings yet" icon={Check}>
          {emptyDescription(checks)}
        </EmptyState>
      ) : (
        <>
          <Tabs
            label="Findings by status"
            idBase="findings"
            value={status}
            onChange={(id) => setView({ status: id, page: '', sort: '', dir: '' })}
            tabs={TABS.map((t) => ({ id: t.id, label: t.label, note: loading ? undefined : String(count(t.id)) }))}
          />
          {filters(loading ? undefined : <FilterCount shown={shown.length} total={inTab.length} />, subjects)}
          <div
            className={!loading && inTab.length === 0 ? 'findings-panel attention-panel-message' : 'findings-panel'}
            role="tabpanel"
            id={`findings-panel-${status}`}
            aria-labelledby={`findings-tab-${status}`}
          >
            {loading ? (
              <DataTable caption="Findings" columns={COLUMNS} rows={[]} rowKey={(f) => f.id} loading />
            ) : inTab.length === 0 ? (
              <EmptyState compact headingLevel={3} icon={Check} title={tab.emptyTitle}>
                {tab.emptyText}
              </EmptyState>
            ) : shown.length === 0 ? (
              <EmptyState
                kind="no-results"
                compact
                title={text ? `No findings match “${text}”` : `No findings about ${subjectLabel(subject)} here`}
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
                  caption="Findings"
                  columns={COLUMNS}
                  rows={visible}
                  rowKey={(f) => f.id}
                  rowHref={(f) => `/findings/${encodeURIComponent(f.id)}`}
                  sort={sort}
                  onSortChange={(next) => setView({ ...sortParams(next, null), page: '' })}
                />
                <Pagination
                  className="table-pages"
                  page={current}
                  pageSize={PAGE_SIZE}
                  total={shown.length}
                  itemLabel="findings"
                  onPageChange={(next) => setView({ page: pageParam(next) })}
                />
              </>
            )}
          </div>
        </>
      )}
      <section className="page-section" aria-labelledby="checks-h">
        <h2 id="checks-h">Recent system checks</h2>
        <AgentRunList
          query="kind=check&limit=30"
          label="system checks"
          emptyTitle="No system checks recorded yet."
          refreshKey={`${checks?.last_run_at ?? ''}:${checks?.running ?? false}`}
          pollWhile={starting || Boolean(checks?.running)}
        />
      </section>
    </div>
  )
}
