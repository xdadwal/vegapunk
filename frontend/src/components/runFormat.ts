import type { RunKind } from '../types'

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

/** Thousands separators, or a dash for a count the run never recorded. */
export function formatCount(n: number | null | undefined): string {
  return n === null || n === undefined ? '—' : n.toLocaleString('en-US')
}

/** "$0.0123": four decimals, as the server rounds it. */
export function formatCost(cost: number | null): string {
  return cost === null ? '' : `$${cost.toFixed(4)}`
}
