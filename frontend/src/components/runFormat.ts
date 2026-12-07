import type { AgentRun, RunKind } from '../types'

const KIND_WORDS: Record<RunKind, string> = {
  check: 'Daily check',
  investigation: 'Investigation',
  proposal: 'Fix proposal',
  fix: 'Fix',
  chat: 'Chat answer',
  title: 'Title',
}

export function kindWord(kind: RunKind): string {
  return KIND_WORDS[kind] ?? kind
}

/** What a run is called: a check started with "Run check now" is an "On-demand check", so it
 * is never taken for the daily one. */
export function runWord(run: Pick<AgentRun, 'kind' | 'on_demand'>): string {
  return run.kind === 'check' && run.on_demand ? 'On-demand check' : kindWord(run.kind)
}

/** Thousands separators, or a dash for a count the run never recorded. */
export function formatCount(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : n.toLocaleString('en-US')
}

/** "Thinking on · Effort high", or '' when the run left both to the model. */
export function thinkingWords(thinking?: string | null, effort?: string | null): string {
  const parts: string[] = []
  if (thinking) parts.push(`Thinking ${thinking}`)
  if (effort) parts.push(`Effort ${effort}`)
  return parts.join(' · ')
}

/** "2,310 out (1,880 thinking)": the thinking share only when the provider reported it. */
export function outputWords(output: number | null, reasoning: number | null): string {
  const out = `${formatCount(output)} out`
  return reasoning ? `${out} (${formatCount(reasoning)} thinking)` : out
}

/** "$0.0123": four decimals, as the server rounds it. */
export function formatCost(cost: number | null): string {
  return cost === null ? '' : `$${cost.toFixed(4)}`
}
