import { useId, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatSeconds } from '../format'
import type { AgentState, Fix, FixStatus, Status } from '../types'
import { Alert } from './Alert'
import { Button } from './Button'
import { StatusBadge } from './StatusBadge'
import { Textarea } from './Textarea'

const BADGE: Record<FixStatus, { status: Status; label: string }> = {
  proposed: { status: 'unknown', label: 'Waiting for you' },
  approved: { status: 'degraded', label: 'Running' },
  running: { status: 'degraded', label: 'Running' },
  done: { status: 'online', label: 'Done' },
  failed: { status: 'offline', label: 'Failed' },
  rejected: { status: 'unknown', label: 'Rejected' },
  stopped: { status: 'unknown', label: 'Stopped' },
}

const LIVE: FixStatus[] = ['proposed', 'approved', 'running']

const KIND: Record<Fix['kind'], string> = {
  container: 'Container',
  host: 'Host',
  repository: 'Repository of',
}

function target(fix: Fix): string {
  if (fix.kind === 'host') return 'Host'
  return fix.kind === 'container' ? `Container: ${fix.target_name}` : `${KIND.repository} ${fix.target_name}`
}

/** A button with its hint under it, linked the way a field's hint is. */
function Action({
  hint,
  children,
  onClick,
  disabled,
  loading,
  variant,
}: {
  hint: string
  children: ReactNode
  onClick: () => void
  disabled?: boolean
  loading?: boolean
  variant?: 'primary' | 'secondary'
}) {
  const hintId = useId()
  return (
    <div className="fix-action">
      <Button variant={variant} disabled={disabled} loading={loading} onClick={onClick} aria-describedby={hintId}>
        {children}
      </Button>
      <div id={hintId} className="vp-hint">
        {hint}
      </div>
    </div>
  )
}

type Props = {
  findingId: string
  findingOpen: boolean
  fix: Fix | null
  onChange: () => void
  onProposed?: () => void
  /** The page is waiting for a proposal to show up. */
  proposing?: boolean
  /** Where the agent is on the finding; `off` means it cannot be asked for a fix. */
  agentState?: AgentState
}

export function FixPanel({ findingId, findingOpen, fix, onChange, onProposed, proposing = false, agentState }: Props) {
  const { request } = useAuth()
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [draft, setDraft] = useState<{ id: number; text: string } | null>(null)

  async function run(name: string, path: string, options: { method: string; body?: unknown }, after?: () => void) {
    setBusy(name)
    setFailure(null)
    try {
      await request(path, options)
      after?.()
    } catch (e) {
      setFailure(e instanceof ApiError ? e.detail : "Couldn't reach the server.")
    }
    setBusy(null)
    onChange()
  }

  const error = failure && <Alert tone="danger" title={failure} />

  // Another fix can be asked for while the finding is open and its fix, if any, is history,
  // unless the agent is off (no provider, or investigations switched off).
  const offerAnother = findingOpen && agentState !== 'off' && (!fix || !LIVE.includes(fix.status))
  const another =
    offerAnother &&
    (proposing ? (
      <p className="page-note" role="status">
        The agent is working on a fix.
      </p>
    ) : (
      <Action
        hint="Asks the agent for a fix you can review before anything runs."
        disabled={busy !== null}
        loading={busy === 'propose'}
        onClick={() =>
          void run('propose', `/findings/${encodeURIComponent(findingId)}/fix`, { method: 'POST' }, () => {
            onProposed?.()
          })
        }
      >
        Propose a fix
      </Action>
    ))

  if (!fix) {
    if (!offerAnother) return null
    return (
      <div className="fix-panel">
        <h3 className="fix-heading">Fix</h3>
        {error}
        {another}
      </div>
    )
  }

  const badge = BADGE[fix.status]
  const proposed = fix.status === 'proposed'
  const live = fix.status === 'approved' || fix.status === 'running'
  const text = draft && draft.id === fix.id ? draft.text : fix.prompt
  // Approve runs the saved prompt: an unsaved edit would not be what the agent follows.
  const unsaved = text !== fix.prompt
  const base = `/fixes/${fix.id}`

  return (
    <div className="fix-panel">
      <div className="fix-top">
        <h3 className="fix-heading">Fix</h3>
        <StatusBadge status={badge.status} label={badge.label} />
        <span className="page-note">{target(fix)}</span>
      </div>
      <p className="finding-text">{fix.summary}</p>
      {fix.prompt_edited && <p className="page-note">Edited by you</p>}
      <details className="fix-prompt">
        <summary>What the agent will be told</summary>
        {proposed ? (
          <>
            <Textarea
              label="Prompt"
              hint="The agent follows this when you approve. Edit it if it should do something different."
              value={text}
              rows={6}
              onChange={(e) => setDraft({ id: fix.id, text: e.target.value })}
            />
            <Action
              hint="Keeps your changes. Nothing runs until you approve."
              disabled={busy !== null || !unsaved || text.trim() === ''}
              loading={busy === 'save'}
              onClick={() => void run('save', base, { method: 'PUT', body: { prompt: text } }, () => setDraft(null))}
            >
              Save prompt
            </Action>
          </>
        ) : (
          <pre className="fix-prompt-text">{fix.prompt}</pre>
        )}
      </details>
      {error}
      {proposed && (
        <div className="fix-actions">
          <Action
            variant="primary"
            hint={
              fix.cannot_approve ??
              (unsaved
                ? 'Save the prompt first, so the agent follows what you see.'
                : 'The agent will carry this out now, using only this container.')
            }
            disabled={busy !== null || !fix.can_approve || unsaved}
            loading={busy === 'approve'}
            onClick={() => void run('approve', `${base}/approve`, { method: 'POST' })}
          >
            Approve
          </Action>
          <Action
            hint="Throws this proposal away. Nothing runs."
            disabled={busy !== null}
            loading={busy === 'reject'}
            onClick={() => void run('reject', `${base}/reject`, { method: 'POST' })}
          >
            Reject
          </Action>
        </div>
      )}
      {live && (
        <Action
          hint="Stops the agent. An action already sent to Docker may still finish."
          disabled={busy !== null}
          loading={busy === 'stop'}
          onClick={() => void run('stop', `${base}/stop`, { method: 'POST' })}
        >
          Stop
        </Action>
      )}
      {fix.report && <p className="finding-text">{fix.report}</p>}
      {fix.steps.length > 0 && (
        <ol className="fix-steps" aria-label="Steps">
          {fix.steps.map((step) => (
            <li key={step.position} className="fix-step">
              <div className="fix-step-head">
                <span className="fix-step-time">{formatSeconds(step.at)}</span>
                <span className="fix-step-tool">{step.tool}</span>
                <span>{step.ok ? 'OK' : 'Failed'}</span>
              </div>
              <pre className="fix-step-text">{step.input}</pre>
              <pre className="fix-step-text">{step.output}</pre>
            </li>
          ))}
        </ol>
      )}
      {another}
    </div>
  )
}
