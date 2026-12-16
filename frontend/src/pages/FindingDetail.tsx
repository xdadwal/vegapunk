import { Bot, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { AgentRunList } from '../components/AgentRuns'
import { AgentInline, AgentText } from '../components/AgentText'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { FixPanel } from '../components/FixPanel'
import { LogView } from '../components/LogView'
import { PageHeader } from '../components/PageHeader'
import { Skeleton } from '../components/Skeleton'
import { AgentStateNote } from '../components/AgentStateNote'
import { StatusBadge } from '../components/StatusBadge'
import { formatClockSafe, zoneLabel, errorText } from '../format'
import type { FindingDetail as Detail, FindingStatus, Status } from '../types'
import { usePolling } from '../usePolling'
import './findings.css'
import './overview.css'

const BADGE: Record<FindingStatus, { status: Status; label: string }> = {
  open: { status: 'offline', label: 'Needs you' },
  resolved: { status: 'online', label: 'Resolved' },
  reviewed: { status: 'unknown', label: 'Reviewed' },
}

export default function FindingDetail() {
  const { id = '' } = useParams()
  const { request } = useAuth()
  const [proposing, setProposing] = useState(false)
  const [fetched, setFetched] = useState<Detail['fix']>(null)
  const fastPoll =
    proposing ||
    fetched?.status === 'approved' ||
    fetched?.status === 'running' ||
    // Waiting on the administrator: no polling needed, until a command or Run all is at work.
    (fetched?.status === 'waiting' &&
      (fetched.batch_running === true || (fetched.requests ?? []).some((r) => r.state === 'running')))
  const { data, error, loading, reload } = usePolling<Detail>(`/findings/${encodeURIComponent(id)}`, {
    intervalMs: fastPoll ? 2_000 : 30_000,
  })
  const fix = data?.fix ?? null
  if (fix !== fetched) {
    setFetched(fix)
    // Only a new fix ends the wait: an old one (rejected, or ended) is still shown meanwhile.
    if (fix && fix.id !== fetched?.id) setProposing(false)
  }
  // A proposal that never shows up must not keep the page polling fast for ever.
  useEffect(() => {
    if (!proposing) return
    const timer = setTimeout(() => setProposing(false), 120_000)
    return () => clearTimeout(timer)
  }, [proposing])
  const [reviewed, setReviewed] = useState<string | null>(null)
  const [marking, setMarking] = useState(false)
  // Mark as reviewed asks first, in a dialog with the optional Why?.
  const [confirming, setConfirming] = useState(false)
  // Tied to the finding it was typed for: another finding starts with an empty field.
  const [whyDraft, setWhy] = useState<{ id: string; text: string } | null>(null)
  const why = whyDraft && whyDraft.id === id ? whyDraft.text : ''
  const [failure, setFailure] = useState<string | null>(null)

  async function markReviewed() {
    setMarking(true)
    setFailure(null)
    try {
      await request(
        `/findings/${encodeURIComponent(id)}/review`,
        why.trim() ? { method: 'POST', body: { reason: why.trim() } } : { method: 'POST' },
      )
      setReviewed(id)
      void reload() // so the reason just given shows at once, not at the next poll
    } catch (e) {
      setFailure(e instanceof ApiError ? e.detail : "Couldn't reach the server.")
    }
    setMarking(false)
    setConfirming(false)
  }

  if (!data && error?.status === 404) {
    return (
      <div className="page-stack">
        <PageHeader title="Finding" breadcrumbs={[{ label: 'Findings', to: '/findings' }, { label: 'Finding' }]} />
        <EmptyState
          title="This finding no longer exists"
          action={
            <Link className="vp-btn vp-btn-secondary" to="/findings">
              Back to findings
            </Link>
          }
        />
      </div>
    )
  }

  if (!data && error) {
    return (
      <div className="page-stack">
        <PageHeader title="Finding" breadcrumbs={[{ label: 'Findings', to: '/findings' }, { label: 'Finding' }]} />
        <EmptyState
          kind="error"
          title="Couldn't load this finding"
          action={
            <Button onClick={() => void reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(error.detail, 'The finding and its fix are not affected.')}
        </EmptyState>
      </div>
    )
  }

  if (loading || !data) {
    return (
      <div className="page-stack">
        <PageHeader title="Finding" breadcrumbs={[{ label: 'Findings', to: '/findings' }, { label: 'Finding' }]} />
        <Skeleton variant="text" lines={6} label="Loading the finding" />
      </div>
    )
  }

  const status: FindingStatus = reviewed === data.id && data.status === 'open' ? 'reviewed' : data.status
  const badge = BADGE[status]
  const trigger = data.trigger === 'scheduled' ? 'scheduled check' : 'investigation'
  const hasLog = data.evidence.some((line) => line.source === 'log')

  return (
    <div className="page-stack">
      <PageHeader
        title={<AgentInline text={data.title} />}
        breadcrumbs={[{ label: 'Findings', to: '/findings' }, { label: data.subject }]}
        meta={<StatusBadge status={badge.status} label={badge.label} />}
        description={
          <>
            on{' '}
            {data.subject_link ? (
              <Link to={data.subject_link}>{data.subject === 'host' ? 'Host' : data.subject}</Link>
            ) : (
              data.subject
            )}
            {` · since ${formatClockSafe(data.first_seen_at)} · Found by ${trigger}`}
          </>
        }
        actions={
          // One chat per finding: carry it on if it exists, otherwise start it.
          <Link
            className="vp-btn vp-btn-secondary"
            to={
              data.conversation_id
                ? `/agent?c=${encodeURIComponent(data.conversation_id)}`
                : `/agent?about=${encodeURIComponent(data.id)}`
            }
          >
            <Icon icon={Bot} />
            Ask agent
          </Link>
        }
      />
      {error && (
        <Alert tone="warning" title="Couldn't reach the server">
          Showing the last data we had.
        </Alert>
      )}
      <article className="finding-article">
        <section className="page-section" aria-labelledby="diagnosis-h">
          <h2 id="diagnosis-h">Diagnosis</h2>
          <AgentStateNote state={data.agent_state} />
          <div className="finding-text agent-blocks">
            <AgentText text={data.diagnosis} />
          </div>
          {data.agent_state === 'done' && (
            <p className="page-note">
              Written by the agent, which can be wrong. Check the diagnosis and the suggested fix against the evidence.
            </p>
          )}
        </section>
        <section className="page-section" aria-labelledby="evidence-h">
          <h2 id="evidence-h">Evidence</h2>
          <LogView
            lines={data.evidence.map((line) => ({
              time: line.at ?? undefined,
              text: line.source === 'metric' ? `Measured: ${line.text}` : line.text,
            }))}
            title={
              hasLog
                ? `docker logs ${data.subject} · times in ${zoneLabel()}`
                : `Measured by Vegapunk · times in ${zoneLabel()}`
            }
            follow={false}
            emptyText="No evidence lines were kept."
          />
        </section>
        <section className="page-section" aria-labelledby="fix-h">
          <h2 id="fix-h">Suggested fix</h2>
          <div className="finding-text agent-blocks">
            <AgentText text={data.suggested_fix || "The agent didn't suggest a fix."} />
          </div>
          <p className="page-note">Vegapunk changes nothing unless you approve a fix below.</p>
          <FixPanel
            findingId={data.id}
            findingOpen={status === 'open'}
            fix={fix}
            onChange={() => void reload()}
            proposing={proposing}
            onProposed={() => setProposing(true)}
          />
        </section>
        {/* Closing the finding, right after what can be done about it, not under the agent's runs. */}
        {failure && <Alert tone="danger" title={failure} />}
        {status === 'open' && (
          <div className="finding-review">
            <div className="finding-actions">
              <Button loading={marking} onClick={() => setConfirming(true)}>
                Mark as reviewed
              </Button>
            </div>
            <ConfirmDialog
              open={confirming}
              title="Mark this finding as reviewed?"
              confirmLabel="Mark as reviewed"
              tone="primary"
              busy={marking}
              reason={{
                label: 'Why? (optional)',
                hint: `The agent reads it in later runs about ${data.subject.toLowerCase() === 'host' ? 'this host' : 'this container'}, so it doesn't raise the same thing again.`,
                value: why,
                maxLength: 200,
                onChange: (text) => setWhy({ id, text }),
              }}
              onCancel={() => setConfirming(false)}
              onConfirm={() => void markReviewed()}
            >
              It moves to Reviewed, and a fix waiting for your approval is closed. The same problem raises no new
              finding for 24 hours, and after that only once it has cleared and come back.
            </ConfirmDialog>
          </div>
        )}
        <section className="page-section" aria-labelledby="runs-h">
          <h2 id="runs-h">Agent runs</h2>
          <AgentRunList
            query={`finding_id=${encodeURIComponent(data.id)}`}
            label="agent runs"
            emptyTitle="No agent runs recorded for this finding yet."
            refreshKey={`${fix?.id ?? ''}:${fix?.status ?? ''}`}
          />
        </section>
      </article>
      {status === 'resolved' && data.resolved_at && (
        <p className="page-note">This stopped on its own at {formatClockSafe(data.resolved_at)}.</p>
      )}
      {status === 'reviewed' && data.review_reason && <p className="page-note">Your reason: {data.review_reason}</p>}
    </div>
  )
}
