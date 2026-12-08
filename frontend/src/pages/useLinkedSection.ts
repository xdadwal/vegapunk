import { useEffect } from 'react'
import type { Dispatch, SetStateAction } from 'react'
import { useSearchParams } from 'react-router'

/** The element id of a folding section, so a link can scroll to it. */
export function foldId(key: string): string {
  return `fold-${key}`
}

/**
 * A link into a Settings tab can name a section to open: `/settings?tab=limits&open=sign_in`.
 * Once the tab's sections are loaded (`ready`), the named one is expanded and scrolled into
 * view. Only on its own tab (`tab`), and only for a section the tab has (`known`).
 */
export function useLinkedSection(
  tab: string,
  known: readonly string[],
  ready: boolean,
  setOpen: Dispatch<SetStateAction<ReadonlySet<string>>>,
) {
  const [params] = useSearchParams()
  const wanted = params.get('tab') === tab ? params.get('open') : null
  const has = wanted !== null && known.includes(wanted)
  useEffect(() => {
    if (!ready || !has || wanted === null) return
    setOpen((current) => (current.has(wanted) ? current : new Set([...current, wanted])))
    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    const frame = window.requestAnimationFrame(() =>
      document
        .getElementById(foldId(wanted))
        ?.scrollIntoView?.({ block: 'start', behavior: still ? 'auto' : 'smooth' }),
    )
    return () => window.cancelAnimationFrame(frame)
  }, [ready, has, wanted, setOpen])
}
