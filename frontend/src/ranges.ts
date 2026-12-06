import { oneOf, useUrlState } from './useUrlState'

export type RangeId = '1h' | '6h' | '24h' | '7d' | '30d'

export const RANGES: { id: RangeId; label: string; phrase: string }[] = [
  { id: '1h', label: '1 h', phrase: 'last hour' },
  { id: '6h', label: '6 h', phrase: 'last 6 hours' },
  { id: '24h', label: '24 h', phrase: 'last 24 hours' },
  { id: '7d', label: '7 d', phrase: 'last 7 days' },
  { id: '30d', label: '30 d', phrase: 'last 30 days' },
]

const RANGE_IDS = RANGES.map((r) => r.id)

/** The chart range, kept in the URL's `range` (1 h, the default, is left out). */
export function useRange(): [RangeId, (range: RangeId) => void] {
  const [view, setView] = useUrlState({ range: '1h' })
  return [oneOf(view.range, RANGE_IDS, '1h'), (range) => setView({ range })]
}

const RANGE_SECONDS: Record<RangeId, number> = {
  '1h': 3_600,
  '6h': 6 * 3_600,
  '24h': 24 * 3_600,
  '7d': 7 * 86_400,
  '30d': 30 * 86_400,
}

/** Where a range starts and ends (ISO times), ending now: an empty chart labels its time axis
 * with them. */
export function rangeBounds(range: RangeId, now: number = Date.now()): { from: string; to: string } {
  return { from: new Date(now - RANGE_SECONDS[range] * 1000).toISOString(), to: new Date(now).toISOString() }
}
