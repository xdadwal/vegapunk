import { useSearchParams } from 'react-router'

import type { Sort } from './components/table'

/** A page's view (search, filters, sort, page, tab, chart range) kept in the URL's query, so
 * coming back to the page shows it as it was left and a link can open it filtered (decided
 * 2026-12-06). Each key reads its default when it is missing; a value equal to its default is
 * left out of the URL, so an untouched page keeps its plain address. A change replaces the
 * current history entry: Back leaves the page rather than undoing a filter. Parameters the
 * page doesn't name are kept. Values are strings; `oneOf`, `pageOf` and `sortOf` read them
 * back, falling back to the default for anything unknown. */
export function useUrlState<K extends string>(
  defaults: Record<K, string>,
): [Record<K, string>, (changes: Partial<Record<K, string>>) => void] {
  const [params, setParams] = useSearchParams()
  const keys = Object.keys(defaults) as K[]
  const view = Object.fromEntries(keys.map((k) => [k, params.get(k) ?? defaults[k]])) as Record<K, string>
  const set = (changes: Partial<Record<K, string>>) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        for (const k of Object.keys(changes) as K[]) {
          const value = changes[k]
          if (value === undefined || value === defaults[k]) next.delete(k)
          else next.set(k, value)
        }
        return next
      },
      { replace: true },
    )
  return [view, set]
}

/** The value if it is one of `allowed`, else `fallback`. */
export function oneOf<T extends string>(value: string, allowed: readonly T[], fallback: T): T {
  return (allowed as readonly string[]).includes(value) ? (value as T) : fallback
}

/** A 1-based page number from the URL as a 0-based index; the first page for anything else.
 * A page past the end is the page's own business (it shows the last one). */
export function pageOf(value: string): number {
  if (!/^[1-9]\d{0,5}$/.test(value)) return 0
  return Number(value) - 1
}

/** A 0-based page index as the URL's 1-based number; the first page is left out. */
export function pageParam(index: number): string {
  return index > 0 ? String(index + 1) : ''
}

/** A sort from the URL's `sort` and `dir`, if `sort` names one of `keys` (the sortable
 * columns), else `fallback`. A missing or unknown direction is ascending. */
export function sortOf<F extends Sort | null>(
  sort: string,
  dir: string,
  keys: readonly string[],
  fallback: F,
): Sort | F {
  if (!keys.includes(sort)) return fallback
  return { key: sort, dir: dir === 'desc' ? 'desc' : 'asc' }
}

/** A sort as the URL's `sort` and `dir`, left out when it is the default. */
export function sortParams(sort: Sort | null, fallback: Sort | null): { sort: string; dir: string } {
  if (!sort || (fallback && sort.key === fallback.key && sort.dir === fallback.dir)) return { sort: '', dir: '' }
  return { sort: sort.key, dir: sort.dir }
}
