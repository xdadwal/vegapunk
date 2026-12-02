import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { zoneLabel } from '../format'
import type { Fix, FixStatus, FixStep, Status } from '../types'
import { ActionApproval } from './ActionApproval'
import { Alert } from './Alert'
import { Button } from './Button'
import { ConfirmDialog } from './ConfirmDialog'
import { LogView } from './LogView'
import type { LogLine } from './LogView'
import { StatusBadge } from './StatusBadge'
import { Textarea } from './Textarea'
import { useToast } from './toast-context'

const BADGE: Record<FixStatus, { status: Status; label: string }> = {
  proposed: { status: 'unknown', label: 'Waiting for you' },
  approved: { status: 'degraded', label: 'Running' },
  running: { status: 'degraded', label: 'Running' },
  done: { status: 'online', label: 'Done' },
  failed: { status: 'offline', label: 'Failed' },
  rejected: { status: 'unknown', label: 'Rejected' },
  stopped: { status: 'unknown', label: 'Stopped' },
}

const APPROVAL = {
  proposed: 'pending',
  approved: 'running',
  running: 'running',
  done: 'done',
  failed: 'failed',
  stopped: 'failed',
  rejected: 'dismissed',
} as const

const LIVE: FixStatus[] = ['proposed', 'approved', 'running']
const UNDER_WAY: FixStatus[] = ['approved', 'running']

type Verb = 'restart' | 'stop' | 'start'

/** The one container action the fix speaks of, if exactly one is named. */
function verbOf(fix: Fix): Verb | null {
  for (const text of [fix.summary, fix.prompt]) {
    const found = new Set((text.match(/\b(restart|stop|start)\b/gi) ?? []).map((w) => w.toLowerCase() as Verb))
    if (found.size === 1) return [...found][0]
    if (found.size > 1) return null
  }
  return null
}

const name = (fix: Fix) => <span className="vp-mono">{fix.target_name}</span>

function question(fix: Fix, verb: Verb | null): ReactNode {
  if (fix.kind === 'host') return 'Run this fix on the host?'
  if (fix.kind === 'repository') return <>Change {name(fix)}&apos;s repository?</>
  if (!verb) return <>Apply this fix to {name(fix)}?</>
  return (
    <>
      {verb[0].toUpperCase() + verb.slice(1)} {name(fix)}?
    </>
  )
}

/** "restart → Restarted." from the step's JSON arguments and what the tool said. */
function stepText(step: FixStep): string {
  let args = step.input
  try {
    const parsed: unknown = JSON.parse(step.input)
    if (parsed && typeof parsed === 'object' && 'action' in parsed && typeof parsed.action === 'string') {
      args = parsed.action
    }
  } catch {
    // Not JSON: shown as stored.
  }
  return `${args} → ${step.output}`
}

function Steps({ fix }: { fix: Fix }) {
  if (fix.steps.length === 0) return null
  const tools = [...new Set(fix.steps.map((s) => s.tool))].join(', ')
  const where = fix.kind === 'host' ? 'the host' : fix.target_name
  const lines: LogLine[] = fix.steps.map((s) => ({
    time: s.at,
    level: s.ok ? 'info' : 'error',
    text: stepText(s),
  }))
  return <LogView title={`${tools} on ${where} · times in ${zoneLabel()}`} lines={lines} height={200} />
}

/** A button with its hint under it, linked the way a field's hint is. */
function Action({
  hint,
  children,
  onClick,
  disabled,
  loading,
}: {
  hint: string
  children: ReactNode
  onClick: () => void
  disabled?: boolean
  loading?: boolean
}) {
  const hintId = useId()
  return (
    <div className="fix-action">
      <Button disabled={disabled} loading={loading} onClick={onClick} aria-describedby={hintId}>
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
}

export function FixPanel({ findingId, findingOpen, fix, onChange, onProposed, proposing = false }: Props) {
  const { request } = useAuth()
  const toast = useToast()
  const [busy, setBusy] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [draft, setDraft] = useState<{ id: number; text: string } | null>(null)
  const [asking, setAsking] = useState(false)

  // A fix this page saw under way that has now ended is announced, wherever the reader is.
  const seen = useRef<{ id: number; status: FixStatus } | null>(null)
  const fixId = fix?.id
  const fixStatus = fix?.status
  const fixTarget = fix?.target_name
  useEffect(() => {
    const before = seen.current
    seen.current = fixId === undefined || fixStatus === undefined ? null : { id: fixId, status: fixStatus }
    if (!before || before.id !== fixId || !UNDER_WAY.includes(before.status)) return
    if (fixStatus === 'done') toast.show({ tone: 'success', title: `Fix on ${fixTarget} finished` })
    else if (fixStatus === 'failed') toast.show({ tone: 'danger', title: `Fix on ${fixTarget} failed` })
    else if (fixStatus === 'stopped') toast.show({ tone: 'info', title: `Fix on ${fixTarget} stopped` })
  }, [fixId, fixStatus, fixTarget, toast])

  async function run(key: string, path: string, options: { method: string; body?: unknown }, after?: () => void) {
    setBusy(key)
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

  // Another fix can be asked for while the finding is open and its fix, if any, is history.
  const offerAnother = findingOpen && (!fix || !LIVE.includes(fix.status))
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
  const live = UNDER_WAY.includes(fix.status)
  const state = busy === 'approve' ? 'running' : APPROVAL[fix.status]
  const asks = state === 'pending' || state === 'running'
  const text = draft && draft.id === fix.id ? draft.text : fix.prompt
  // Approve runs the saved prompt: an unsaved edit would not be what the agent follows.
  const unsaved = text !== fix.prompt
  const base = `/fixes/${fix.id}`
  const verb = fix.kind === 'container' ? verbOf(fix) : null
  const where = fix.kind === 'host' ? 'the host' : fix.target_name
  const report = fix.report && <p className="finding-text">{fix.report}</p>

  return (
    <div className="fix-panel">
      <div className="fix-top">
        <h3 className="fix-heading">Fix</h3>
        <StatusBadge status={badge.status} label={badge.label} />
      </div>
      {!asks && <p className="finding-text">{fix.summary}</p>}
      <ActionApproval
        state={state}
        title={question(fix, verb)}
        reason={verb === 'stop' ? 'Stopping a container always asks.' : 'Vegapunk asks before every fix.'}
        actionLabel="Apply fix"
        runningLabel="Applying…"
        destructive={verb === 'stop'}
        approveDisabled={busy !== null || !fix.can_approve || unsaved}
        dismissDisabled={busy !== null}
        hint={
          proposed
            ? (fix.cannot_approve ??
              (unsaved
                ? 'Save the prompt first, so the agent follows what you see.'
                : 'The agent will carry this out now, using only this container.'))
            : undefined
        }
        onApprove={asks ? () => void run('approve', `${base}/approve`, { method: 'POST' }) : undefined}
        onDismiss={() => void run('reject', `${base}/reject`, { method: 'POST' })}
        result={fix.report ?? <>Applied the fix to {name(fix)}.</>}
        resultDetail={<Steps fix={fix} />}
        error={fix.status === 'stopped' ? 'Stopped by you.' : <>The fix on {name(fix)} failed.</>}
        errorDetail={
          <>
            {report}
            <Steps fix={fix} />
          </>
        }
        dismissedText="Not applied. Nothing ran."
      >
        {fix.summary}
      </ActionApproval>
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
      {live && (
        <>
          <Steps fix={fix} />
          <Action
            hint="Stops the agent. An action already sent to Docker may still finish."
            disabled={busy !== null}
            loading={busy === 'stop'}
            onClick={() => setAsking(true)}
          >
            Stop
          </Action>
          <ConfirmDialog
            open={asking}
            title={`Stop the fix on ${where}?`}
            confirmLabel="Stop the fix"
            tone="danger"
            busy={busy !== null}
            onCancel={() => setAsking(false)}
            onConfirm={() => {
              setAsking(false)
              void run('stop', `${base}/stop`, { method: 'POST' })
            }}
          >
            The agent stops. An action already sent to Docker may still finish.
          </ConfirmDialog>
        </>
      )}
      {another}
    </div>
  )
}
