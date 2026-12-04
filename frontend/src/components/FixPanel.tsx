import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatDayTime, zoneLabel } from '../format'
import type { Fix, FixStatus, FixStep, Status, Verification } from '../types'
import { ActionApproval } from './ActionApproval'
import { Alert } from './Alert'
import { Button } from './Button'
import { ConfirmDialog } from './ConfirmDialog'
import { Input } from './Input'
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

const VERIFIED: Record<Verification, { status: Status; label: string }> = {
  pending: { status: 'degraded', label: 'Checking' },
  verified: { status: 'online', label: 'Verified' },
  not_verified: { status: 'offline', label: 'Not verified' },
  not_applicable: { status: 'unknown', label: 'Check it yourself' },
}

const REPEATED = {
  failed: 'that failed',
  rolled_back: 'that was rolled back',
  not_verified: "that wasn't verified",
  rejected: 'you rejected',
} as const

const UPDATES = /\b(updat|upgrad|pull|recreat)/i

const LIVE: FixStatus[] = ['proposed', 'approved', 'running']
const UNDER_WAY: FixStatus[] = ['approved', 'running']

const name = (fix: Fix) => <span className="vp-mono">{fix.target_name}</span>

/** Where a fix acts, in words. */
function target(fix: Fix): string {
  if (fix.kind === 'host') return 'the host'
  if (fix.kind === 'docker') return 'Docker'
  return fix.target_name
}

function question(fix: Fix): ReactNode {
  if (fix.kind === 'host') return 'Run this fix on the host?'
  if (fix.kind === 'docker') return "Clean up Docker's disk space?"
  if (fix.kind === 'repository') return <>Change {name(fix)}&apos;s repository?</>
  // The executor chooses the action, so the question names the fix, not a guessed verb.
  return <>Apply this fix to {name(fix)}?</>
}

/** "restart → Restarted." (or "$ df -h / → Exit code 0. …") from the step's JSON arguments
 * and what the tool said. */
function stepText(step: FixStep): string {
  let args = step.input
  try {
    const parsed: unknown = JSON.parse(step.input)
    if (parsed && typeof parsed === 'object' && 'action' in parsed && typeof parsed.action === 'string') {
      args = parsed.action
    }
    if (parsed && typeof parsed === 'object' && 'command' in parsed && typeof parsed.command === 'string') {
      args = `$ ${parsed.command}`
    }
  } catch {
    // Not JSON: shown as stored.
  }
  return `${args} → ${step.output}`
}

function Steps({ fix }: { fix: Fix }) {
  if (fix.steps.length === 0) return null
  const tools = [...new Set(fix.steps.map((s) => s.tool))].join(', ')
  const where = target(fix)
  const lines: LogLine[] = fix.steps.map((s) => ({
    time: s.at,
    level: s.ok ? 'info' : 'error',
    text: stepText(s),
  }))
  return <LogView title={`${tools} on ${where} · times in ${zoneLabel()}`} lines={lines} height={200} />
}

/** What approving will do, under the Apply button. */
function approveHint(fix: Fix): string {
  if (fix.kind === 'host') {
    const most = fix.max_actions ?? 15
    const seconds = fix.command_limit_seconds ?? 60
    return `The agent will run shell commands as root on the host (on Docker Desktop, in Docker's Linux VM), one at a time: at most ${most}, each stopped after ${seconds} seconds. There is no rollback.`
  }
  if (fix.kind === 'docker') {
    return 'The agent will free Docker disk space now. Running containers, their images and volumes are not touched.'
  }
  if (UPDATES.test(`${fix.summary}\n${fix.prompt}`)) {
    return `${fix.target_name} may be recreated from the newest image of its tag, so it is down for a moment; a stopped copy is kept so you can roll back.`
  }
  return 'The agent will carry this out now, using only this container.'
}

/** Whether the fix held, once it is done. */
function Verified({ fix }: { fix: Fix }) {
  if (fix.status !== 'done' || !fix.verification) return null
  const badge = VERIFIED[fix.verification]
  const minutes = fix.verify_minutes ?? 10
  const text = {
    pending: `Vegapunk is watching the finding's signal for ${minutes} minutes after it clears.`,
    verified: `The finding's signal stayed clear for ${minutes} minutes.`,
    not_verified: fix.rollback_container
      ? "The finding's signal came back. You can roll the update back."
      : "The finding's signal came back.",
    not_applicable: 'This finding came from the daily check, so Vegapunk has no signal to watch.',
  }[fix.verification]
  return (
    <div className="fix-verified">
      <StatusBadge status={badge.status} label={badge.label} />
      <span className="vp-hint">{text}</span>
    </div>
  )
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
  // Tied to the fix it was typed for, like `draft`: a later fix starts with an empty field.
  const [whyDraft, setWhy] = useState<{ id: number; text: string } | null>(null)
  const [kept, setKept] = useState<'rollback' | 'discard' | null>(null)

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
  const why = whyDraft && whyDraft.id === fix.id ? whyDraft.text : ''
  // Approve runs the saved prompt: an unsaved edit would not be what the agent follows.
  const unsaved = text !== fix.prompt
  const base = `/fixes/${fix.id}`
  const where = target(fix)
  const approvedBy =
    fix.approved_by === 'auto-fix' ? 'Approved by Auto-fix' : fix.approved_by === 'you' ? 'Approved by you' : null
  const report = fix.report && <p className="vp-alert-text">{fix.report}</p>

  return (
    <div className="fix-panel">
      <div className="fix-top">
        <h3 className="fix-heading">Fix</h3>
        <StatusBadge status={badge.status} label={badge.label} />
      </div>
      {!asks && <p className="finding-text">{fix.summary}</p>}
      {proposed && fix.repeats && (
        <Alert tone="warning" title={`Same as an earlier fix ${REPEATED[fix.repeats.outcome]}`}>
          That fix ended on {formatDayTime(fix.repeats.at)} ({zoneLabel()}). Check what is different before you apply
          this one.
        </Alert>
      )}
      {proposed && (
        <Input
          label="Why? (optional)"
          hint="Sent with Not now. The agent reads it in later runs about this container, so it doesn't propose the same thing again."
          value={why}
          maxLength={200}
          onChange={(e) => setWhy({ id: fix.id, text: e.target.value })}
        />
      )}
      <ActionApproval
        state={state}
        title={question(fix)}
        reason={fix.approval_reason ?? 'Vegapunk asks before every fix.'}
        actionLabel={`Apply fix to ${where}`}
        runningLabel="Applying…"
        approveDisabled={busy !== null || !fix.can_approve || unsaved}
        dismissDisabled={busy !== null}
        hint={
          proposed
            ? (fix.cannot_approve ??
              (unsaved ? 'Save the prompt first, so the agent follows what you see.' : approveHint(fix)))
            : undefined
        }
        onApprove={asks ? () => void run('approve', `${base}/approve`, { method: 'POST' }) : undefined}
        onDismiss={() =>
          void run(
            'reject',
            `${base}/reject`,
            why.trim() ? { method: 'POST', body: { reason: why.trim() } } : { method: 'POST' },
          )
        }
        result={fix.kind === 'container' ? <>Applied the fix to {name(fix)}.</> : <>Applied the fix to {where}.</>}
        resultDetail={
          <>
            {report}
            <Steps fix={fix} />
          </>
        }
        error={
          fix.status === 'stopped' ? (
            'Stopped by you.'
          ) : fix.kind === 'container' ? (
            <>The fix on {name(fix)} failed.</>
          ) : (
            <>The fix on {where} failed.</>
          )
        }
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
      {fix.status === 'rejected' && fix.reject_reason && <p className="page-note">Your reason: {fix.reject_reason}</p>}
      {approvedBy && !proposed && <p className="page-note">{approvedBy}</p>}
      <Verified fix={fix} />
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
            hint={
              fix.kind === 'host'
                ? 'Stops the agent and kills the running command, with everything it started.'
                : 'Stops the agent. An action already sent to Docker may still finish.'
            }
            disabled={busy !== null}
            loading={busy === 'stop'}
            onClick={() => setAsking(true)}
          >
            Stop
          </Action>
          <ConfirmDialog
            open={asking}
            title={`Stop the fix on ${where}?`}
            confirmLabel={`Stop the fix on ${where}`}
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
      {fix.rollback_container && !live && (
        <div className="fix-kept">
          <p className="finding-text">
            A stopped copy of {name(fix)} from before the update is kept as{' '}
            <span className="vp-mono">{fix.rollback_container}</span>.
          </p>
          <div className="fix-actions">
            <Action
              hint="Puts the copy from before the update back in place of the updated container. Volumes are not touched."
              disabled={busy !== null || !fix.can_rollback}
              loading={busy === 'rollback'}
              onClick={() => setKept('rollback')}
            >
              Roll back
            </Action>
            <Action
              hint={
                fix.verification === 'verified' || fix.verification === 'not_applicable'
                  ? `Removes the copy now. Otherwise it goes ${fix.rollback_keep_hours ?? 24} hours after the fix.`
                  : 'Removes the copy. You can no longer roll back after this.'
              }
              disabled={busy !== null || !fix.can_discard_rollback}
              loading={busy === 'discard'}
              onClick={() => setKept('discard')}
            >
              Discard rollback
            </Action>
          </div>
          <ConfirmDialog
            open={kept === 'rollback'}
            title={`Roll ${fix.target_name} back?`}
            confirmLabel={`Roll back ${fix.target_name}`}
            tone="danger"
            busy={busy !== null}
            onCancel={() => setKept(null)}
            onConfirm={() => {
              setKept(null)
              void run('rollback', `${base}/rollback`, { method: 'POST' })
            }}
          >
            The updated container is stopped and removed, and the copy from before the update is started under its name.
            Its volumes are not touched. This can&apos;t be undone.
          </ConfirmDialog>
          <ConfirmDialog
            open={kept === 'discard'}
            title={`Remove the kept copy of ${fix.target_name}?`}
            confirmLabel={`Remove the kept copy of ${fix.target_name}`}
            tone="danger"
            busy={busy !== null}
            onCancel={() => setKept(null)}
            onConfirm={() => {
              setKept(null)
              void run('discard', `${base}/discard-rollback`, { method: 'POST' })
            }}
          >
            The stopped copy and its own files are removed, so you can no longer roll back. Volumes are kept.
          </ConfirmDialog>
        </div>
      )}
      {another}
    </div>
  )
}
