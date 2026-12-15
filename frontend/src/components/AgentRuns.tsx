import { ChevronRight, RefreshCw } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import type { ReactNode } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatCost, formatDayTime, formatSeconds, zoneLabel } from '../format'
import type { AgentRun, AgentRunDetail, AgentRunEvent, Status } from '../types'
import { AgentInline, AgentText } from './AgentText'
import { Alert } from './Alert'
import { Button } from './Button'
import { EmptyState } from './EmptyState'
import { Icon } from './Icon'
import { Pagination } from './Pagination'
import { LogView } from './LogView'
import type { LogLine } from './LogView'
import { Skeleton } from './Skeleton'
import { StatusBadge } from './StatusBadge'
import { formatCount, outputWords, runWord, thinkingWords } from './runFormat'
import './agent-runs.css'

const OUTCOMES: Record<string, { status: Status; label: string }> = {
  done: { status: 'online', label: 'Done' },
  failed: { status: 'offline', label: 'Failed' },
  timeout: { status: 'offline', label: 'Timed out' },
  cancelled: { status: 'degraded', label: 'Cancelled' },
  interrupted: { status: 'degraded', label: 'Interrupted' },
}

function eventLine(event: AgentRunEvent): LogLine {
  const time = event.at
  switch (event.kind) {
    case 'tool_call':
      return { time, text: `→ ${event.name ?? 'tool'}(${event.text})` }
    case 'tool_result':
      return { time, text: `← ${event.name ?? 'tool'}: ${event.text}` }
    case 'error':
      return { time, level: 'error', text: event.text }
    default:
      return { time, text: event.text }
  }
}

const OUTCOME_WORDS: Record<string, string> = {
  applied: 'Applied',
  partly: 'Partly applied',
  not_applied: 'Not applied',
}

/** A fix's answer about what it achieved ({outcome, reason}), or null for any other text. */
function outcomeOf(text: string): { outcome: string; reason: string } | null {
  try {
    const parsed: unknown = JSON.parse(text)
    if (parsed === null || typeof parsed !== 'object') return null
    const { outcome, reason } = parsed as { outcome?: unknown; reason?: unknown }
    if (typeof outcome !== 'string' || !(outcome in OUTCOME_WORDS)) return null
    return { outcome, reason: typeof reason === 'string' ? reason : '' }
  } catch {
    return null
  }
}

/** What a run's structured answer said, in words: the findings a check reported, the fix a
 * proposal made. A plain answer (a fix's report) is shown as it is, followed by what the fix's
 * agent said it achieved when it was asked. Null with no answer yet. */
function resultOf(events: AgentRunEvent[]): ReactNode {
  const answers = events.filter((e) => e.kind === 'answer' && e.text.trim() !== '')
  const last = answers[answers.length - 1]
  const said = last ? outcomeOf(last.text) : null
  if (said) {
    const report = answers.length > 1 ? answers[answers.length - 2] : null
    return (
      <>
        {report && <AgentText text={report.text} />}
        <p>
          {OUTCOME_WORDS[said.outcome]}
          {said.reason ? ': ' : '.'}
          {said.reason && <AgentInline text={said.reason} />}
        </p>
      </>
    )
  }
  const answer = last
  if (!answer) return null
  let parsed: unknown
  try {
    parsed = JSON.parse(answer.text)
  } catch {
    return <AgentText text={answer.text} />
  }
  if (parsed === null || typeof parsed !== 'object') return <AgentText text={answer.text} />
  const shape = parsed as { findings?: unknown; fix?: unknown }
  if (Array.isArray(shape.findings)) {
    const found = shape.findings.filter(
      (f): f is { subject?: unknown; title: string } =>
        typeof f === 'object' && f !== null && typeof f.title === 'string',
    )
    if (found.length === 0) return <p>No problems found.</p>
    return (
      <>
        <p>{found.length === 1 ? 'Reported 1 finding:' : `Reported ${found.length} findings:`}</p>
        <ul>
          {found.map((f, i) => (
            <li key={i}>
              {typeof f.subject === 'string' && f.subject && <span className="vp-mono">{f.subject}</span>}
              {typeof f.subject === 'string' && f.subject && ': '}
              <AgentInline text={f.title} />
            </li>
          ))}
        </ul>
      </>
    )
  }
  if ('fix' in shape) {
    const fix = shape.fix as { summary?: unknown } | null
    if (fix && typeof fix.summary === 'string') return <AgentText text={`Proposed a fix: ${fix.summary}`} />
    return <p>No fix proposed.</p>
  }
  // A shape this page doesn't know: the raw log below has it.
  return null
}

/** The agent's own write-up of what it looked at: its newest notes (not the "omitted" count). */
function notesOf(events: AgentRunEvent[]): string | null {
  const notes = [...events].reverse().find((e) => e.kind === 'notes' && e.name !== 'omitted' && e.text.trim())
  return notes ? notes.text : null
}

const HOST = 'Host'

/** Tool calls grouped by what they read, in the order each subject was first read, with
 * calls of no subject last; a phrase read twice is listed once. */
type StepGroup = { subject: string | null; phrases: string[]; steps: AgentRunEvent[] }

function stepGroups(steps: AgentRunEvent[]): StepGroup[] {
  const groups = new Map<string | null, StepGroup>()
  for (const step of steps) {
    const subject = step.subject ?? null
    const phrase = step.short ?? step.name ?? 'a tool'
    const group = groups.get(subject) ?? { subject, phrases: [], steps: [] }
    if (!group.phrases.includes(phrase)) group.phrases.push(phrase)
    group.steps.push(step)
    groups.set(subject, group)
  }
  const named = [...groups.values()].filter((g) => g.subject !== null)
  const other = groups.get(null)
  return other ? [...named, other] : named
}

/** One subject's steps: folded to a line of what was read; open, each call in full, in order. */
function StepGroupRow({ group }: { group: StepGroup }) {
  const [open, setOpen] = useState(false)
  const panel = useId()
  const { subject, phrases, steps } = group
  const name = subject ?? 'Other'
  const count = steps.length === 1 ? '1 step' : `${steps.length} steps`
  return (
    <li className="run-step-group">
      <button
        type="button"
        className="run-step-head"
        aria-expanded={open}
        aria-controls={panel}
        aria-label={`${name}, ${count}`}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="run-step-subject">
          <Icon icon={ChevronRight} size={14} className={open ? 'run-chevron run-chevron-open' : 'run-chevron'} />
          <span className={subject && subject !== HOST ? 'vp-mono' : undefined}>{name}</span>
        </span>
        <span className="run-step-count">{count}</span>
        {!open && <span className="run-step-what">{phrases.join(' · ')}</span>}
      </button>
      {open && (
        <ol id={panel} className="run-timeline" aria-label={`Steps for ${name}, times in ${zoneLabel()}`}>
          {steps.map((e) => (
            <li key={e.position} className="run-timeline-item">
              <span className="run-timeline-text">
                <AgentInline text={e.label ?? `Ran ${e.name ?? 'a tool'}`} />
              </span>
              <time className="run-timeline-time" dateTime={e.at}>
                {formatSeconds(e.at)}
              </time>
            </li>
          ))}
        </ol>
      )}
    </li>
  )
}

/** A folding part of an opened run: closed by default, open while the run is going. */
function RunFold({
  title,
  open,
  onToggle,
  children,
}: {
  title: string
  open: boolean
  onToggle: () => void
  children: ReactNode
}) {
  return (
    <details className="run-fold" open={open}>
      <summary
        onClick={(e) => {
          e.preventDefault()
          onToggle()
        }}
      >
        <Icon icon={ChevronRight} size={14} className="run-fold-arrow" />
        <span>{title}</span>
      </summary>
      {open && <div className="run-fold-body">{children}</div>}
    </details>
  )
}

/** How often a run that is still going is read again. */
const LIVE_MS = 2000

/** Every run's time limit is at most an hour, so a run still open after this failed to record its
 * end (it is closed as interrupted at the next start): stop reading it again. */
const LIVE_FOR_MS = 90 * 60 * 1000

function live(run: AgentRun): boolean {
  return run.outcome === null && Date.now() - Date.parse(run.started_at) < LIVE_FOR_MS
}

function RunEvents({ run }: { run: AgentRun }) {
  const { request } = useAuth()
  const [detail, setDetail] = useState<AgentRunDetail | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let ignore = false
    request<AgentRunDetail>(`/agent-runs/${run.id}`).then(
      (loaded) => {
        if (!ignore) setDetail(loaded)
      },
      (error: unknown) => {
        if (!ignore) setFailed(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
      },
    )
    return () => {
      ignore = true
    }
    // The list's copy of the run changing (it ended) reads it again for its last events.
  }, [request, run.id, run.outcome, attempt, tick])

  // A run still going is read again every LIVE_MS, so its steps show as it takes them.
  const running = detail !== null && live(detail)
  // While a run goes, its steps are open to be watched; once read, the summary comes first.
  const [stepsOpen, setStepsOpen] = useState<boolean | null>(null)
  const [logOpen, setLogOpen] = useState(false)
  // Steps watched while the run went stay open when it ends, rather than folding away.
  if (running && stepsOpen === null) setStepsOpen(true)
  useEffect(() => {
    if (!running) return
    const timer = window.setTimeout(() => setTick((n) => n + 1), LIVE_MS)
    return () => window.clearTimeout(timer)
  }, [running, detail])

  if (failed)
    return (
      <Alert
        tone="warning"
        title="Couldn't load this run"
        action={
          <Button
            size="sm"
            onClick={() => {
              setFailed(null)
              setAttempt((n) => n + 1)
            }}
          >
            <Icon icon={RefreshCw} />
            Try again
          </Button>
        }
      >
        {failed}
      </Alert>
    )
  if (!detail) return <Skeleton variant="text" lines={3} label="Loading the run" />
  const result = resultOf(detail.events)
  const notes = notesOf(detail.events)
  const steps = detail.events.filter((e) => e.kind === 'tool_call')
  const showSteps = stepsOpen ?? false
  return (
    <>
      {run.error && <Alert tone="danger" title={run.error} />}
      {result && (
        <section className="run-part">
          <h3 className="run-part-title">Result</h3>
          <div className="run-text">{result}</div>
        </section>
      )}
      {notes && (
        <section className="run-part">
          <h3 className="run-part-title">Agent's notes</h3>
          <div className="run-text">
            <AgentText text={notes} />
          </div>
        </section>
      )}
      {!result && !notes && !run.error && (
        <p className="run-empty">
          {running ? 'Working… its findings show here when it ends.' : 'No summary was recorded for this run.'}
        </p>
      )}
      {steps.length > 0 && (
        <RunFold
          title={`${running ? 'Steps so far' : 'Steps'} · ${steps.length}`}
          open={showSteps}
          onToggle={() => setStepsOpen(!showSteps)}
        >
          <ul className="run-steps" aria-label="Steps">
            {stepGroups(steps).map((group) => (
              <StepGroupRow key={group.subject ?? ''} group={group} />
            ))}
          </ul>
        </RunFold>
      )}
      <RunFold title="Raw log" open={logOpen} onToggle={() => setLogOpen((v) => !v)}>
        <LogView
          title={`${runWord(run)} · times in ${zoneLabel()}`}
          lines={detail.events.map(eventLine)}
          follow={running}
          height={320}
          emptyText="No events were recorded for this run."
        />
      </RunFold>
    </>
  )
}

function RunRow({ run }: { run: AgentRun }) {
  // A run that is still going starts open, to be watched.
  const [open, setOpen] = useState(live(run))
  const panel = useId()
  const outcome = run.outcome ? (OUTCOMES[run.outcome] ?? { status: 'unknown' as Status, label: run.outcome }) : null
  const when = `${formatDayTime(run.started_at)} ${zoneLabel()}`
  const calls = run.tool_calls
  return (
    <li className="run-item">
      <button
        type="button"
        className="run-head"
        aria-expanded={open}
        aria-controls={panel}
        aria-label={`${runWord(run)}, ${when}`}
        onClick={() => setOpen((v) => !v)}
      >
        <Icon icon={ChevronRight} className={open ? 'run-chevron run-chevron-open' : 'run-chevron'} />
        <span className="run-kind">{runWord(run)}</span>
        <span className="run-time">{when}</span>
        <span className="run-outcome">
          {outcome ? (
            <StatusBadge status={outcome.status} label={outcome.label} />
          ) : (
            <StatusBadge status="unknown" label="Running" />
          )}
        </span>
        {run.kind === 'check' && (
          <span className="run-figure">
            <span className="run-label">Findings reported</span> {formatCount(run.findings_raised)}
          </span>
        )}
        {run.kind !== 'check' && (
          <span className="run-figure">
            {calls.toLocaleString('en-US')} {calls === 1 ? 'tool call' : 'tool calls'}
          </span>
        )}
        {thinkingWords(run.thinking, run.effort) && (
          <span className="run-figure run-thinking">{thinkingWords(run.thinking, run.effort)}</span>
        )}
        <span className="run-figure run-tokens">
          {formatCount(run.input_tokens)} in · {outputWords(run.output_tokens, run.reasoning_tokens)}
        </span>
        {run.cost !== null && <span className="run-figure run-cost">{formatCost(run.cost, run.currency)}</span>}
      </button>
      {open && (
        <div id={panel} className="run-body">
          <RunEvents run={run} />
        </div>
      )}
    </li>
  )
}

type Props = {
  /** The query after `/agent-runs?`, such as `finding_id=3`. */
  query: string
  label: string
  emptyTitle: string
  /** Changing this reloads the list (a fix that moved on, say). */
  refreshKey?: string | number
  /** Re-read every LIVE_MS while true, even before the list shows a run going: a run that was
   * just started (Run check now) is recorded a moment after the page knows it started. */
  pollWhile?: boolean
}

const RUNS_PAGE = 10

/** Agent runs as expandable rows, ten to a page; expanding one reads its events. */
export function AgentRunList({ query, label, emptyTitle, refreshKey, pollWhile = false }: Props) {
  const { request } = useAuth()
  const [runs, setRuns] = useState<AgentRun[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [page, setPage] = useState(0)
  const [tick, setTick] = useState(0)

  useEffect(() => {
    let ignore = false
    request<{ runs: AgentRun[] }>(`/agent-runs?${query}`).then(
      (loaded) => {
        if (ignore) return
        setRuns(loaded.runs)
        setFailed(false)
      },
      () => {
        if (!ignore) setFailed(true)
      },
    )
    return () => {
      ignore = true
    }
  }, [request, query, refreshKey, attempt, tick])

  // While a run is going, the list is read again every LIVE_MS for its figures and its end.
  const running = (runs?.some(live) ?? false) || pollWhile
  useEffect(() => {
    if (!running) return
    const timer = window.setTimeout(() => setTick((n) => n + 1), LIVE_MS)
    return () => window.clearTimeout(timer)
  }, [running, runs, failed])

  if (runs === null && !failed) return <Skeleton variant="service" count={2} label={`Loading ${label}`} />
  if (runs === null)
    return (
      <Alert
        tone="warning"
        title={`Couldn't load ${label}`}
        action={
          <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
            <Icon icon={RefreshCw} />
            Try again
          </Button>
        }
      />
    )
  const stale = failed && <p className="vp-hint">Couldn&apos;t refresh {label}. Showing the last list; trying again.</p>
  if (runs.length === 0)
    return (
      <>
        {stale}
        <EmptyState compact headingLevel={3} title={emptyTitle} />
      </>
    )
  // A reload or a delete can leave the page past the end: show the last one.
  const current = Math.min(page, Math.max(0, Math.ceil(runs.length / RUNS_PAGE) - 1))
  return (
    <>
      {stale}
      <ul className="run-list" aria-label={label}>
        {runs.slice(current * RUNS_PAGE, (current + 1) * RUNS_PAGE).map((run) => (
          <RunRow key={run.id} run={run} />
        ))}
      </ul>
      <Pagination
        className="table-pages"
        total={runs.length}
        pageSize={RUNS_PAGE}
        page={current}
        onPageChange={setPage}
        label={`Pages of ${label}`}
        itemLabel={label}
      />
    </>
  )
}
