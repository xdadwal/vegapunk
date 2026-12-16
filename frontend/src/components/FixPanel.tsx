import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatDayTime, zoneLabel } from '../format'
import type { AgentSettings, Fix, FixRequest, FixStatus, FixStep, Host, Status, Verification } from '../types'
import { ActionApproval } from './ActionApproval'
import { AgentInline, AgentText } from './AgentText'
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
  waiting: { status: 'unknown', label: 'Waiting for you' },
  done: { status: 'online', label: 'Done' },
  failed: { status: 'offline', label: 'Failed' },
  rejected: { status: 'unknown', label: 'Rejected' },
  stopped: { status: 'unknown', label: 'Stopped' },
}

const APPROVAL = {
  proposed: 'pending',
  approved: 'running',
  running: 'running',
  waiting: 'pending',
  done: 'done',
  failed: 'failed',
  stopped: 'failed',
  rejected: 'dismissed',
} as const

const VERIFIED: Record<Verification, { status: Status; label: string }> = {
  pending: { status: 'degraded', label: 'Checking' },
  verified: { status: 'online', label: 'Verified' },
  not_verified: { status: 'offline', label: 'Not verified' },
  not_seen: { status: 'unknown', label: 'Not seen' },
  not_applicable: { status: 'unknown', label: 'Check it yourself' },
}

const REPEATED = {
  failed: 'that failed',
  rolled_back: 'that was rolled back',
  not_verified: "that wasn't verified",
  rejected: 'you rejected',
} as const

/** What the agent said its fix achieved, asked once its run ended. */
const OUTCOME_WORDS = {
  applied: 'Applied',
  partly: 'Partly applied',
  not_applied: 'Not applied',
} as const

const UPDATES = /\b(updat|upgrad|pull|recreat)/i

const LIVE: FixStatus[] = ['proposed', 'approved', 'running', 'waiting']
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

/** What each kind of step is, in words, for the steps log's title. */
const STEP_KINDS: Record<string, string> = {
  container_action: 'container actions',
  docker_cleanup: 'Docker clean-up',
  host_command: 'commands',
  root_command: 'root commands',
  verify: 'verification',
  rollback: 'rollback',
  discard_rollback: 'discarded rollback',
}

const CLEANUPS: Record<string, string> = { dangling_images: 'unused images', build_cache: 'build cache' }

/** "Commands, root commands and verification": the kinds of steps, in words. */
function stepKinds(fix: Fix): string {
  const kinds = [...new Set(fix.steps.map((s) => STEP_KINDS[s.tool] ?? s.tool))]
  if (kinds.length === 0) return 'Host commands'
  const text = kinds.length === 1 ? kinds[0] : `${kinds.slice(0, -1).join(', ')} and ${kinds[kinds.length - 1]}`
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** "restart → Restarted." (or "$ df -h / → Exit code 0. …") from the step's JSON arguments
 * and what the tool said; a verification is only what it found. */
function stepText(step: FixStep, approved = false, edited = false): string {
  let args = step.input
  if (step.tool === 'verify') args = ''
  else if (step.tool === 'rollback') args = 'roll back'
  else if (step.tool === 'discard_rollback') args = 'discard the kept copy'
  else {
    try {
      const parsed: unknown = JSON.parse(step.input)
      if (parsed && typeof parsed === 'object') {
        if ('action' in parsed && typeof parsed.action === 'string') args = parsed.action
        if ('command' in parsed && typeof parsed.command === 'string') args = `$ ${parsed.command}`
        if ('what' in parsed && typeof parsed.what === 'string') args = CLEANUPS[parsed.what] ?? parsed.what
      }
    } catch {
      // Not JSON: shown as stored.
    }
  }
  const text = args ? `${args} → ${step.output}` : step.output
  return `${text}${approved ? ' (approved by you)' : ''}${edited ? ' (edited)' : ''}`
}

function Steps({ fix }: { fix: Fix }) {
  const requests = fix.requests ?? []
  const skipped = requests.filter((r) => r.state === 'skipped' && r.decided_at)
  if (fix.steps.length === 0 && skipped.length === 0) return null
  const where = target(fix)
  const ran = new Map(
    requests.filter((r) => r.state === 'ran' && r.step_position !== null).map((r) => [r.step_position, r]),
  )
  const lines: LogLine[] = [
    ...fix.steps.map((s) => ({
      time: s.at,
      level: s.ok ? ('info' as const) : ('error' as const),
      text: stepText(s, ran.has(s.position), ran.get(s.position)?.edited ?? false),
    })),
    ...skipped.map((r) => ({
      time: r.decided_at as string,
      level: 'info' as const,
      text: `${r.skipped_by === 'admin' ? 'Skipped by you' : 'Skipped automatically'}: $ ${r.command}`,
    })),
  ].sort((a, b) => a.time.localeCompare(b.time))
  return <LogView title={`${stepKinds(fix)} on ${where} · times in ${zoneLabel()}`} lines={lines} height={200} />
}

/** What approving will do, under the Apply button. */
function approveHint(fix: Fix): string {
  if (fix.kind === 'host') {
    const most = fix.max_actions ?? 15
    const seconds = fix.command_limit_seconds ?? 60
    return `The agent will run shell commands on the host as the user Vegapunk runs as (on Docker Desktop, in Docker's Linux VM), one at a time: at most ${most}, each stopped after ${seconds} seconds. A command that needs root asks you again: you see every command, and confirm the list, before it runs. There is no rollback.`
  }
  if (fix.kind === 'docker') {
    return 'The agent will free Docker disk space now. Running containers, their images and volumes are not touched.'
  }
  if (UPDATES.test(`${fix.summary}\n${fix.prompt}`)) {
    return `${fix.target_name} may be recreated from the newest image of its tag, so it is down for a moment; a stopped copy is kept so you can roll back.`
  }
  return 'The agent will carry this out now, using only this container.'
}

/** Whether the fix held, once it is done: watched through its finding's signal, or judged by
 * the next daily checks when the daily check raised the finding. */
function Verified({ fix }: { fix: Fix }) {
  if (fix.status !== 'done' || !fix.verification) return null
  const badge = VERIFIED[fix.verification]
  const minutes = fix.verify_minutes ?? 10
  const byChecks = fix.verify_checks !== null && fix.verify_checks !== undefined
  const most = fix.verify_max_checks ?? 3
  const rollBack = fix.rollback_container ? ' You can roll the update back.' : ''
  const next = Math.min((fix.verify_checks ?? 0) + 1, most)
  const text = byChecks
    ? {
        pending: `Waiting for the next daily checks (${next} of ${most}). Each one looks for the problem and says whether the fix held.`,
        verified: 'A daily check saw that the problem is gone.',
        not_verified: `A daily check saw the problem again.${rollBack}`,
        not_seen: `Not seen: the problem didn't come up in ${most} daily checks, so nothing shows whether the fix held. Check it yourself if it comes back.`,
        not_applicable: 'The finding was closed before the daily checks judged this fix.',
      }[fix.verification]
    : {
        pending: `Vegapunk is watching the finding's signal for ${minutes} minutes after it clears.`,
        verified: `The finding's signal stayed clear for ${minutes} minutes.`,
        not_verified: `The finding's signal came back.${rollBack}`,
        not_seen: "The problem didn't come up, so nothing shows whether the fix held.",
        not_applicable: 'Vegapunk had nothing to watch for this fix, so check it yourself.',
      }[fix.verification]
  return (
    <>
      <div className="fix-verified">
        <StatusBadge status={badge.status} label={badge.label} />
        <span className="vp-hint">{text}</span>
      </div>
      {byChecks && fix.verify_note && (
        <p className="page-note">
          Latest daily check: <AgentInline text={fix.verify_note} />
        </p>
      )}
    </>
  )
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
  variant?: 'primary' | 'secondary' | 'quiet' | 'danger'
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

/** The host's own name and who commands run as: read only while a request waits. */
function useWaitingContext(wanted: boolean, request: ReturnType<typeof useAuth>['request']) {
  const [info, setInfo] = useState<{ host: string | null; user: string | null }>({ host: null, user: null })
  useEffect(() => {
    if (!wanted) return
    let live = true
    void request<Host>('/hosts/local')
      .then((h) => live && setInfo((i) => ({ ...i, host: h.name || h.hostname })))
      .catch(() => undefined)
    void request<AgentSettings>('/settings/agent')
      .then((a) => live && setInfo((i) => ({ ...i, user: a.host_identity?.user ?? null })))
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [wanted, request])
  return info
}

/** Why the next command comes after one that failed, in words. */
function failedTitle(failed: NonNullable<FixRequest['after_failure']>): string {
  const n = failed.position
  if (failed.outcome === 'exit') return `Command ${n} failed: exit code ${failed.exit_code}.`
  if (failed.outcome === 'refused') return `Command ${n} was refused.`
  if (failed.outcome === 'stopped') return `Command ${n} was stopped.`
  if (failed.outcome === 'interrupted') return `Command ${n} was interrupted.`
  return `Command ${n} failed.`
}

/** How a decided request ended: the first line of its step ("Exit code 0."), or who skipped it. */
function outcome(req: FixRequest, steps: FixStep[]): string {
  if (req.state === 'running') return 'Running…'
  if (req.state === 'skipped') return req.skipped_by === 'admin' ? 'Skipped by you.' : 'Skipped automatically.'
  const head = steps.find((s) => s.position === req.step_position)?.output.split('\n')[0]
  return head ? `Ran. ${head}` : 'Ran.'
}

/** Who a command runs as, in words: root, or the user by name. */
function RunsAs({ asRoot, user }: { asRoot: boolean; user: string | null }) {
  if (asRoot) return <>as root</>
  if (!user) return <>as the user</>
  return (
    <>
      as <span className="vp-mono">{user}</span>
    </>
  )
}

type CommandRowProps = {
  req: FixRequest
  steps: FixStep[]
  user: string | null
  busy: boolean
  /** A batch (or one command) is at work: rows say where they are instead of offering buttons. */
  atWork: boolean
  /** While at work, this pending row is the next to run. */
  next: boolean
  /** The command the administrator is editing (null: not editing), kept by the panel until it runs. */
  text: string | null
  onEdit: (text: string | null) => void
  onSkip: () => void
}

/** One command the agent asked to run, in its place in the list: its number, the command exactly as
 * it will run, why, and at the right Edit and Skip, or how it ended. */
function CommandRow({ req, steps, user, busy, atWork, next, text, onEdit, onSkip }: CommandRowProps) {
  const commandId = useId()
  const decided = req.state !== 'pending'
  const edited = !decided && text !== null && text !== req.command
  const n = req.position
  const status = decided ? outcome(req, steps) + (req.edited ? ' You edited the command.' : '') : null
  return (
    <li className="fix-command" aria-label={`Command ${n} of ${req.total}`} aria-describedby={commandId}>
      <span className="fix-command-n vp-mono" aria-hidden="true">
        {n}
      </span>
      <div className="fix-command-body">
        {!decided && req.after_failure && (
          <Alert tone="warning" title={failedTitle(req.after_failure)}>
            Check its output before running this one.
          </Alert>
        )}
        {!decided && text !== null ? (
          <>
            <span id={commandId} hidden>
              {req.command}
            </span>
            <Textarea
              label="Command"
              mono
              value={text}
              rows={3}
              hint="Runs exactly what you type."
              disabled={busy}
              onChange={(e) => onEdit(e.target.value)}
            />
          </>
        ) : (
          <pre id={commandId} className="fix-command-code vp-mono">
            {decided ? (req.decided_command ?? req.command) : req.command}
          </pre>
        )}
        <p className="fix-command-why">
          {req.reason}
          {edited && <span className="fix-command-note"> · edited</span>}
        </p>
        {!req.as_root && (
          <p className="fix-command-note">
            Runs <RunsAs asRoot={false} user={user} />
          </p>
        )}
        {req.folder && (
          <p className="fix-command-note">
            Starts in <span className="vp-mono">{req.folder}</span>
          </p>
        )}
      </div>
      <div className="fix-command-side">
        {status !== null ? (
          <span className="fix-command-note">{status}</span>
        ) : atWork ? (
          <span className="fix-command-note">{next ? 'Next' : 'Waiting'}</span>
        ) : (
          <>
            {text === null ? (
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Edit command ${n}`}
                disabled={busy}
                onClick={() => onEdit(req.command)}
              >
                Edit
              </Button>
            ) : (
              <Button
                variant="ghost"
                size="sm"
                aria-label={`Undo edits to command ${n}`}
                disabled={busy}
                onClick={() => onEdit(null)}
              >
                Undo edits
              </Button>
            )}
            <Button variant="ghost" size="sm" aria-label={`Skip command ${n}`} disabled={busy} onClick={onSkip}>
              Skip
            </Button>
          </>
        )}
      </div>
    </li>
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
  // A command the administrator runs holds its request open until it ends, and Stop must work meanwhile.
  const [requestBusy, setRequestBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [draft, setDraft] = useState<{ id: number; text: string } | null>(null)
  const [asking, setAsking] = useState(false)
  // Tied to the fix it was typed for, like `draft`: a later fix starts with an empty field.
  const [whyDraft, setWhy] = useState<{ id: number; text: string } | null>(null)
  // Not now opens the optional Why? field for that fix; Reject fix sends it.
  const [rejecting, setRejecting] = useState<number | null>(null)
  const [kept, setKept] = useState<'rollback' | 'discard' | null>(null)
  const [skippingRest, setSkippingRest] = useState(false)
  // Commands the administrator edited, by request id, kept until they run (or are put back).
  const [edits, setEdits] = useState<Record<number, string>>({})
  const [runningAll, setRunningAll] = useState(false)
  const waitingNow = fix?.status === 'waiting' && (fix.requests ?? []).some((r) => r.state === 'pending')
  const context = useWaitingContext(waitingNow, request)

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
    const setHeld = key.startsWith('request-')
      ? (on: boolean) => setRequestBusy(on)
      : (on: boolean) => setBusy(on ? key : null)
    setHeld(true)
    setFailure(null)
    try {
      await request(path, options)
      after?.()
    } catch (e) {
      setFailure(e instanceof ApiError ? e.detail : "Couldn't reach the server.")
    }
    setHeld(false)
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

  const requests = fix.requests ?? []
  const pending = requests.filter((r) => r.state === 'pending')
  const waitingFix = fix.status === 'waiting'
  const proposed = fix.status === 'proposed'
  const running = (fix.requests ?? []).some((r) => r.state === 'running')
  // Run all is at work: between two of its commands none is running, but it isn't done.
  const batch = waitingFix && fix.batch_running === true
  const live = UNDER_WAY.includes(fix.status) || (waitingFix && (running || batch))
  const deciding = busy !== null || requestBusy || running || batch
  const anyRoot = pending.some((r) => r.as_root)
  const commandsWord = (n: number) => `${n} ${n === 1 ? 'command' : 'commands'}`
  const counted = commandsWord(pending.length)
  const runLabel = `Run ${counted}${anyRoot ? ' as root' : ''}`
  // A batch, or one command run on its own, is at work: the list shows where it is and offers Stop.
  const atWork = waitingFix && (running || batch)
  const working = requests.filter((r) => r.state === 'running' || r.state === 'pending')
  const workRoot = working.some((r) => r.as_root)
  const runningNow = requests.find((r) => r.state === 'running')
  const nextUp = runningNow ? pending.find((r) => r.position > runningNow.position) : pending[0]
  const workAt = (runningNow ?? nextUp)?.position ?? requests.length
  const listTitle = atWork
    ? `Running ${commandsWord(working.length)}${workRoot ? ' as root' : ''}`
    : `${counted} ${
        pending.length > 0 && pending.every((r) => r.as_root)
          ? pending.length === 1
            ? 'needs root'
            : 'need root'
          : pending.length === 1
            ? 'waits for you'
            : 'wait for you'
      }`
  const edit = (id: number, text: string | null) =>
    setEdits((all) => {
      const next = { ...all }
      if (text === null) delete next[id]
      else next[id] = text
      return next
    })
  // What each pending command will run: the edit, else the agent's command.
  const final = (r: FixRequest) => edits[r.id] ?? r.command
  const runAll = () => {
    // Only a command really changed is sent: otherwise the server runs the stored one, the same text.
    const changed = Object.fromEntries(
      pending.filter((r) => final(r) !== r.command).map((r) => [String(r.id), final(r)] as const),
    )
    void run(
      'request-run-all',
      `${base}/requests/run-all`,
      Object.keys(changed).length > 0 ? { method: 'POST', body: { commands: changed } } : { method: 'POST' },
    )
  }
  const badge = atWork
    ? { ...BADGE.running, label: `Running ${commandsWord(working.length)}` }
    : waitingFix
      ? { ...BADGE.waiting, label: `Waiting for you: ${counted}` }
      : BADGE[fix.status]
  const state = busy === 'approve' ? 'running' : APPROVAL[fix.status]
  const asks = state === 'pending' || state === 'running'
  const text = draft && draft.id === fix.id ? draft.text : fix.prompt
  const why = whyDraft && whyDraft.id === fix.id ? whyDraft.text : ''
  const askWhy = proposed && rejecting === fix.id
  const reject = () =>
    void run(
      'reject',
      `${base}/reject`,
      why.trim() ? { method: 'POST', body: { reason: why.trim() } } : { method: 'POST' },
    )
  // Approve runs the saved prompt: an unsaved edit would not be what the agent follows.
  const unsaved = text !== fix.prompt
  const base = `/fixes/${fix.id}`
  const where = target(fix)
  const approvedBy =
    fix.approved_by === 'auto-fix' ? 'Approved by Auto-fix' : fix.approved_by === 'you' ? 'Approved by you' : null
  const report = fix.report && (
    <div className="vp-alert-text agent-blocks">
      <AgentText text={fix.report} />
    </div>
  )

  return (
    <div className="fix-panel">
      <div className="fix-top">
        <h3 className="fix-heading">Fix</h3>
        <StatusBadge status={badge.status} label={badge.label} />
      </div>
      {waitingFix && requests.length > 0 && (
        <section className="fix-commands" aria-labelledby={`fix-commands-${fix.id}`}>
          <header className="fix-commands-head">
            <h4 id={`fix-commands-${fix.id}`} className="fix-commands-title">
              {listTitle}
            </h4>
            <span className="fix-command-note">
              On {context.host ?? 'the host'}.{' '}
              {atWork
                ? 'You can leave this page; they keep running.'
                : 'The fix paused here, and nothing runs until you choose.'}
            </span>
          </header>
          <ol className="fix-command-list">
            {requests.map((r) => (
              <CommandRow
                key={r.id}
                req={r}
                steps={fix.steps}
                user={context.user}
                busy={deciding}
                atWork={atWork}
                next={r.id === nextUp?.id}
                text={edits[r.id] ?? null}
                onEdit={(text) => edit(r.id, text)}
                onSkip={() => void run(`request-${r.id}`, `${base}/requests/${r.id}/skip`, { method: 'POST' })}
              />
            ))}
          </ol>
          {(atWork || pending.length > 0) && (
            <footer className="fix-commands-foot">
              <span className="fix-command-note fix-commands-foot-note">
                {atWork
                  ? 'Stop ends the command at work. The rest stay waiting.'
                  : 'Runs in order and stops at the first that fails.'}
              </span>
              {atWork ? (
                <>
                  <Button variant="secondary" disabled={busy !== null} onClick={() => setAsking(true)}>
                    Stop
                  </Button>
                  <Button variant={workRoot ? 'danger' : 'primary'} loading>
                    {`Running ${workAt} of ${requests.length}…`}
                  </Button>
                </>
              ) : (
                <>
                  {pending.length > 1 && (
                    <Button variant="quiet" size="sm" disabled={deciding} onClick={() => setSkippingRest(true)}>
                      Skip all
                    </Button>
                  )}
                  <Button
                    variant={anyRoot ? 'danger' : 'primary'}
                    disabled={deciding}
                    onClick={() => setRunningAll(true)}
                  >
                    {runLabel}
                  </Button>
                </>
              )}
            </footer>
          )}
          <ConfirmDialog
            open={runningAll}
            title={`Run ${counted} on ${context.host ?? 'the host'}?`}
            confirmLabel={runLabel}
            tone={anyRoot ? 'danger' : 'primary'}
            busy={requestBusy}
            onCancel={() => setRunningAll(false)}
            onConfirm={() => {
              setRunningAll(false)
              runAll()
            }}
          >
            <ol className="fix-run-list">
              {pending.map((r) => (
                <li key={r.id}>
                  <pre className="fix-command-code vp-mono">{final(r)}</pre>
                  <span className="vp-hint">
                    <RunsAs asRoot={r.as_root} user={context.user} />
                  </span>
                </li>
              ))}
            </ol>
            <p className="fix-run-limit">
              They run in order and stop at the first that fails. Each may take up to{' '}
              {anyRoot ? '10 minutes' : '60 seconds'}.
            </p>
          </ConfirmDialog>
          <ConfirmDialog
            open={skippingRest}
            title={`Skip the ${pending.length} commands still waiting?`}
            confirmLabel={`Skip ${pending.length} commands`}
            tone="primary"
            busy={requestBusy}
            onCancel={() => setSkippingRest(false)}
            onConfirm={() => {
              setSkippingRest(false)
              void run('request-skip-rest', `${base}/requests/skip-rest`, { method: 'POST' })
            }}
          >
            Nothing more runs on {where}. The fix ends with what has run so far.
          </ConfirmDialog>
        </section>
      )}
      {(!asks || waitingFix) && (
        <div className="finding-text agent-blocks">
          <AgentText text={fix.summary} />
        </div>
      )}
      {proposed && fix.repeats && (
        <Alert tone="warning" title={`Same as an earlier fix ${REPEATED[fix.repeats.outcome]}`}>
          That fix ended on {formatDayTime(fix.repeats.at)} ({zoneLabel()}). Check what is different before you apply
          this one.
        </Alert>
      )}
      {waitingFix && <Steps fix={fix} />}
      {!waitingFix && (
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
          onDismiss={() => setRejecting(fix.id)}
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
            ) : fix.agent_outcome && fix.agent_outcome !== 'applied' ? (
              <>
                {OUTCOME_WORDS[fix.agent_outcome]}
                {fix.agent_reason ? ': ' : '.'}
                {fix.agent_reason && <AgentInline text={fix.agent_reason} />}
              </>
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
          <AgentText text={fix.summary} />
        </ActionApproval>
      )}
      <ConfirmDialog
        open={askWhy}
        title={`Reject this fix for ${where}?`}
        confirmLabel={`Reject the fix for ${where}`}
        tone="primary"
        busy={busy === 'reject'}
        reason={{
          label: 'Why? (optional)',
          hint: `The agent reads it in later runs about ${fix.kind === 'host' ? 'this host' : 'this container'}, so it doesn't propose the same thing again.`,
          value: why,
          maxLength: 200,
          onChange: (text) => setWhy({ id: fix.id, text }),
        }}
        onCancel={() => setRejecting(null)}
        onConfirm={reject}
      >
        Nothing runs. While the finding is open you can ask the agent for another fix.
      </ConfirmDialog>
      {fix.status === 'rejected' && fix.reject_reason && <p className="page-note">Your reason: {fix.reject_reason}</p>}
      {approvedBy && !proposed && <p className="page-note">{approvedBy}</p>}
      {fix.agent_outcome && fix.status !== 'failed' && (
        <p className="page-note">
          The agent says: {OUTCOME_WORDS[fix.agent_outcome]}
          {fix.agent_reason ? ': ' : '.'}
          {fix.agent_reason && <AgentInline text={fix.agent_reason} />}
        </p>
      )}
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
          {!waitingFix && <Steps fix={fix} />}
          {!waitingFix && (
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
          )}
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
            {atWork
              ? 'The command at work is stopped, and no further command runs. The rest stay waiting.'
              : 'The agent stops. An action already sent to Docker may still finish.'}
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
                fix.verification === 'verified' ||
                fix.verification === 'not_seen' ||
                fix.verification === 'not_applicable'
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
