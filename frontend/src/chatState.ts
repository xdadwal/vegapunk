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
}

function lastAssistant(messages: Msg[]): number {
  return messages.length > 0 && messages[messages.length - 1].role === 'assistant' ? messages.length - 1 : -1
}

function updateLast(messages: Msg[], change: (m: Msg) => Msg): Msg[] {
  const at = lastAssistant(messages)
  return at < 0 ? messages : messages.map((m, i) => (i === at ? change(m) : m))
}

/** Fold one event of the stream into the conversation. Never changes its input. */
export function applyEvent(messages: Msg[], event: ChatEvent): Msg[] {
  switch (event.type) {
    case 'text':
      return updateLast(messages, (m) => ({ ...m, text: m.text + event.text, status: 'streaming' }))
    case 'step':
      return updateLast(messages, (m) => {
        const step: Step = { id: event.id, label: event.label, status: event.status }
        const known = m.steps.some((s) => s.id === event.id)
        return { ...m, steps: known ? m.steps.map((s) => (s.id === event.id ? step : s)) : [...m.steps, step] }
      })
    case 'done':
      return updateLast(messages, ({ status: _status, ...m }) => m)
    case 'error':
      if (event.code === 'stopped')
        return updateLast(messages, ({ status: _status, ...m }) => ({ ...m, stopped: true }))
      return updateLast(messages, ({ status: _status, ...m }) => ({ ...m, error: event.message }))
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
  return stored.map((m) => ({ role: m.role, text: m.text, steps: m.steps }))
}

/** The caption under each finished answer, by message index: "1,200 in · 80 out tokens". The runs are the
 * conversation's chat runs, newest first. An answer has no record of its own run, so they are matched by
 * order from the newest end: an older answer that left no run (one that failed before it began) is the
 * only thing that can shift them, and then the captions simply stop at the oldest run. */
export function usageFooters(
  messages: Msg[],
  runs: { input_tokens: number | null; output_tokens: number | null }[],
): Map<number, string> {
  const footers = new Map<number, string>()
  const fmt = (n: number | null) => (n ?? 0).toLocaleString('en-US')
  let next = 0
  for (let i = messages.length - 1; i >= 0 && next < runs.length; i--) {
    const m = messages[i]
    if (m.role !== 'assistant' || m.status) continue
    const run = runs[next++]
    if (run.input_tokens === null && run.output_tokens === null) continue
    footers.set(i, `${fmt(run.input_tokens)} in · ${fmt(run.output_tokens)} out tokens`)
  }
  return footers
}
