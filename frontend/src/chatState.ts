import type { ChatEvent, Step, StoredMessage } from './types'

/** One message as the Agent page keeps it. */
export type Msg = {
  role: 'user' | 'assistant'
  text: string
  steps: Step[]
  /** Set while an answer is being written. */
  status?: 'thinking' | 'streaming'
  /** The reason an answer ended early, shown beneath it. */
  error?: string
  /** The answer was stopped on request: shown beneath it as a quiet note, not as an error. */
  stopped?: boolean
  /** The model's reasoning, when it shows it, folded above the answer. */
  thinking?: string
  /** When the reasoning began (ms), while it is still going. */
  thinkingSince?: number
  /** How long it reasoned, once the answer began. Not known for a stored answer. */
  thoughtSeconds?: number
}

function lastAssistant(messages: Msg[]): number {
  return messages.length > 0 && messages[messages.length - 1].role === 'assistant' ? messages.length - 1 : -1
}

function updateLast(messages: Msg[], change: (m: Msg) => Msg): Msg[] {
  const at = lastAssistant(messages)
  return at < 0 ? messages : messages.map((m, i) => (i === at ? change(m) : m))
}

/** The reasoning has ended (the answer began, or the stream ended): say how long it took. */
function endThinking(m: Msg, now: number): Msg {
  if (m.thinkingSince === undefined) return m
  const { thinkingSince, ...rest } = m
  return { ...rest, thoughtSeconds: Math.max(1, Math.round((now - thinkingSince) / 1000)) }
}

/** Fold one event of the stream into the conversation. Never changes its input. `now` is when
 * the event arrived, in ms. */
export function applyEvent(messages: Msg[], event: ChatEvent, now = Date.now()): Msg[] {
  switch (event.type) {
    case 'thinking':
      return updateLast(messages, (m) => ({
        ...m,
        thinking: (m.thinking ?? '') + event.text,
        thinkingSince: m.thinkingSince ?? (m.thoughtSeconds === undefined ? now : undefined),
      }))
    case 'text':
      return updateLast(messages, (m) => ({
        ...endThinking(m, now),
        text: m.text + event.text,
        status: 'streaming',
      }))
    case 'step':
      return updateLast(messages, (m) => {
        const step: Step = { id: event.id, label: event.label, status: event.status }
        const known = m.steps.some((s) => s.id === event.id)
        return { ...m, steps: known ? m.steps.map((s) => (s.id === event.id ? step : s)) : [...m.steps, step] }
      })
    case 'done':
      return updateLast(messages, ({ status: _status, ...m }) => endThinking(m, now))
    case 'error':
      if (event.code === 'stopped')
        return updateLast(messages, ({ status: _status, ...m }) => ({ ...endThinking(m, now), stopped: true }))
      return updateLast(messages, ({ status: _status, ...m }) => ({ ...endThinking(m, now), error: event.message }))
    default:
      return messages
  }
}

/** The stream has ended, however it ended: stop waiting, and say so if nothing was written
 * and nothing else explains why. */
export function finish(messages: Msg[]): Msg[] {
  return updateLast(messages, ({ status, ...m }) =>
    status && m.text === '' && !m.error && !m.stopped && m.steps.length === 0 ? { ...m, text: 'Stopped.' } : m,
  )
}

export function fromStored(stored: StoredMessage[]): Msg[] {
  return stored.map((m) => ({
    role: m.role,
    text: m.text,
    steps: m.steps,
    ...(m.thinking ? { thinking: m.thinking } : {}),
  }))
}
