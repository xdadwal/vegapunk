import { Link } from 'react-router'

import type { DetailsSection } from '../components/DetailsPanel'
import { formatClock, formatCost } from '../format'
import type { ChatDetails, Effort, Thinking } from '../types'

/** "950", "18.2k", "1.4M": token counts short enough for a narrow column. */
export function compactTokens(n: number): string {
  if (n < 1000) return String(n)
  if (n < 1_000_000) return `${(n / 1000).toFixed(n < 10_000 ? 1 : 0).replace(/\.0$/, '')}k`
  return `${(n / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`
}

const whole = (n: number) => n.toLocaleString('en-US')

/** "On, high effort", "Off", "Model default". */
export function thinkingText(thinking: Thinking | null | undefined, effort: Effort | null | undefined): string {
  const effortText = effort ? `${effort} effort` : null
  if (thinking === 'off') return 'Off'
  if (thinking === 'on') return effortText ? `On, ${effortText}` : 'On'
  return effortText ? `Model default, ${effortText}` : 'Model default'
}

function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`
  const m = Math.floor(seconds / 60)
  const s = Math.round(seconds % 60)
  return s ? `${m} min ${s} s` : `${m} min`
}

/** The Agent page's "Chat details": the model, how full the context is, token use and cost,
 * and the answers. `details` is null for a chat with nothing recorded yet (a new one), when
 * only the configured model is known. */
export function chatSections(
  details: ChatDetails | null,
  fallback: { model?: string; thinking?: Thinking | null; effort?: Effort | null },
): DetailsSection[] {
  const d = details
  const model = d?.model ?? fallback.model ?? null
  const thinking =
    d && d.answers > 0 ? thinkingText(d.thinking, d.effort) : thinkingText(fallback.thinking, fallback.effort)
  const sections: DetailsSection[] = [
    {
      title: 'Model',
      items: [
        { label: 'Model', value: model, mono: true },
        { label: 'Thinking', value: thinking },
      ],
    },
  ]
  const ctx = d?.context
  if (ctx && ctx.used != null) {
    const pct = Math.round(ctx.compact_at * 100)
    sections.push({
      title: 'Context',
      meter: {
        label: 'Used',
        value: ctx.used,
        max: ctx.budget,
        mark: ctx.budget * ctx.compact_at,
        display: `${compactTokens(ctx.used)} of ${compactTokens(ctx.budget)} tokens`,
        hint: `Older messages are summarised at the line (${pct}%).`,
      },
    })
  } else {
    sections.push({
      title: 'Context',
      items: [{ label: 'Used', value: null }],
      note: 'Shown after the next answer.',
    })
  }
  const t = d?.tokens
  sections.push({
    title: 'Usage',
    items: [
      { label: 'Tokens in', value: t ? whole(t.input + t.cached) : null },
      { label: 'From cache', value: t ? whole(t.cached) : null },
      { label: 'Tokens out', value: t ? whole(t.output) : null },
      ...(t && t.reasoning > 0 ? [{ label: 'Thinking', value: whole(t.reasoning) }] : []),
      {
        label: 'Cost',
        value:
          d?.cost != null ? (
            formatCost(d.cost, d.currency)
          ) : d && !d.priced ? (
            <Link to="/settings">Set prices</Link>
          ) : null,
      },
    ],
    ...(d?.since ? { note: `Since ${formatClock(d.since)}` } : {}),
  })
  sections.push({
    title: 'Answers',
    items: [
      {
        label: 'Answers',
        value: d ? (d.failed ? `${whole(d.answers)} (${whole(d.failed)} failed)` : whole(d.answers)) : '0',
      },
      { label: 'Average time', value: d?.average_seconds != null ? duration(d.average_seconds) : null },
      { label: 'Speed', value: d?.tokens_per_second != null ? `${d.tokens_per_second.toFixed(1)} tokens/s` : null },
      { label: 'Started', value: d?.first_at ? formatClock(d.first_at) : null },
      { label: 'Last answer', value: d?.last_at ? formatClock(d.last_at) : null },
    ],
  })
  return sections
}
