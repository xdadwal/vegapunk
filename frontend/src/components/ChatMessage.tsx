import { Bot, Check, ChevronRight, X } from 'lucide-react'
import { useEffect, useState } from 'react'

import type { Step } from '../types'
import { AgentInline, AgentText } from './AgentText'
import { Icon } from './Icon'
import { Spinner } from './Spinner'

const SPOKEN = { running: 'Running: ', done: 'Done: ', failed: 'Failed: ' }

function Steps({ steps }: { steps: Step[] }) {
  if (steps.length === 0) return null
  return (
    <ul className="vp-steps" aria-label="Steps">
      {steps.map((step, i) => (
        <li key={step.id ? `${step.id}` : i} className={`vp-step vp-step-${step.status}`}>
          <span className="vp-step-icon">
            {step.status === 'running' ? (
              <Spinner size={14} />
            ) : (
              <span style={{ color: step.status === 'failed' ? 'var(--danger)' : 'var(--positive)' }}>
                <Icon icon={step.status === 'failed' ? X : Check} size={14} />
              </span>
            )}
          </span>
          <span className="vp-step-label">
            <span className="vp-sr-only">{SPOKEN[step.status]}</span>
            <AgentInline text={step.label} />
          </span>
        </li>
      ))}
    </ul>
  )
}

type Props = {
  role: 'user' | 'assistant'
  text: string
  steps?: Step[]
  /** The agent's own name; "Agent" by default. */
  name?: string
  status?: 'thinking' | 'streaming'
  /** The model's reasoning, when it shows it: folded above the answer. */
  thinking?: string
  /** When the reasoning began (ms), while it is still going. */
  thinkingSince?: number
  /** How long it reasoned; unknown for a stored answer. */
  thoughtSeconds?: number
}

/** Seconds since `since`, ticking once a second while it is set. */
function useElapsed(since: number | undefined): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (since === undefined) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [since])
  return since === undefined ? 0 : Math.max(0, Math.round((now - since) / 1000))
}

/** The model's reasoning, folded: "Thinking… 12 s" while it goes, then "Thought for 42 s". */
function Thought({ text, since, seconds }: { text: string; since?: number; seconds?: number }) {
  const elapsed = useElapsed(since)
  const live = since !== undefined
  let summary = 'Show thinking'
  if (live) summary = `Thinking… ${elapsed} s`
  else if (seconds !== undefined) summary = `Thought for ${seconds} s`
  return (
    <details className="vp-msg-thought">
      <summary>
        <Icon icon={ChevronRight} size={14} className="vp-msg-thought-arrow" />
        {live && <Spinner size={14} />}
        <span>{summary}</span>
      </summary>
      <div className="vp-msg-thought-text">{text}</div>
    </details>
  )
}

/** One turn: the person's, on the right, or the agent's answer with what it looked at. */
export function ChatMessage({
  role,
  text,
  steps = [],
  name = 'Agent',
  status,
  thinking,
  thinkingSince,
  thoughtSeconds,
}: Props) {
  const busy = status === 'streaming' || status === 'thinking'
  const hasText = text.trim() !== ''

  if (role === 'user') {
    return (
      <div className="vp-msg vp-msg-user" role="article" aria-label="You">
        <div className="vp-msg-bubble">
          <div className="vp-msg-body">
            <AgentText text={text} />
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="vp-msg vp-msg-assistant" role="article" aria-label={name} aria-busy={busy || undefined}>
      <div className="vp-msg-meta">
        <Icon icon={Bot} size={14} />
        <span className="vp-msg-name">{name}</span>
      </div>
      <Steps steps={steps} />
      {thinking && <Thought text={thinking} since={thinkingSince} seconds={thoughtSeconds} />}
      {status === 'thinking' && !hasText && !thinking && (
        <div className="vp-msg-thinking">
          <Spinner size={14} />
          <span>Thinking…</span>
        </div>
      )}
      {hasText && (
        <div className="vp-msg-body">
          <AgentText text={text} caret={status === 'streaming'} />
        </div>
      )}
    </div>
  )
}
