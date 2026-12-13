import { useEffect, useRef, useState } from 'react'

/** An answer arrives in bursts (a provider sends a few words, then a sentence at once), which
 * reads as jumps. `useReveal` shows it at a steady pace instead: each frame it reveals part of
 * what has arrived and not been shown, fast enough to keep up with any provider (the backlog is
 * shown within about LIVE_CATCHUP_MS) and never slower than MIN_CPS, so the text flows rather
 * than stalls. Once the answer has ended, the rest is shown within DONE_CATCHUP_MS. Text present
 * when it mounts (a saved answer) is shown at once, and with reduced motion everything is.
 * (2026-12-10) */

export const MIN_CPS = 45
export const MAX_CPS = 1500
export const LIVE_CATCHUP_MS = 1500
export const DONE_CATCHUP_MS = 400
export const DONE_MIN_CPS = 600

/** How many characters to show after `dtMs`, from `shown` of `total`. While the answer is
 * live, the pace follows the backlog (about LIVE_CATCHUP_MS to show it, at least MIN_CPS, at
 * most MAX_CPS), which evens out bursts. Once it has ended, the rest goes at five times its
 * size per DONE_CATCHUP_MS (with a floor of DONE_MIN_CPS), so it is all shown within about
 * DONE_CATCHUP_MS whatever its length. */
export function revealStep(total: number, shown: number, dtMs: number, live: boolean): number {
  if (shown >= total) return total
  const backlog = total - shown
  const cps = live
    ? Math.min(MAX_CPS, Math.max(MIN_CPS, (backlog * 1000) / LIVE_CATCHUP_MS))
    : Math.max(DONE_MIN_CPS, (5 * backlog * 1000) / DONE_CATCHUP_MS)
  const step = Math.max(1, Math.round((cps * dtMs) / 1000))
  return Math.min(total, shown + step)
}

/** The first `n` characters of `text`, ended at a word break when one is close, so a word
 * never shows half-written, and never between the two halves of a surrogate pair. */
export function cutAtWord(text: string, n: number): string {
  if (n >= text.length) return text
  let end = n
  const code = text.charCodeAt(end - 1)
  if (code >= 0xd800 && code <= 0xdbff) end -= 1
  const head = text.slice(0, end)
  const space = Math.max(head.lastIndexOf(' '), head.lastIndexOf('\n'))
  return space >= end - 24 && space > 0 ? head.slice(0, space + 1) : head
}

/** Tests set `instant` so a page shows streamed text as it arrives (`test-setup.ts`); the
 * pacing itself is tested in `useReveal.test.ts`. */
export const revealPacing = { instant: false }

function reducedMotion(): boolean {
  if (revealPacing.instant) return true
  return typeof window !== 'undefined' && !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
}

/** `text` as far as it has been revealed. `live` is whether more may still arrive. */
export function useReveal(text: string, live: boolean): string {
  const [shown, setShown] = useState(text.length)
  const total = text.length
  // How far the frames have got; kept out of render, which reads `shown`.
  const at = useRef(text.length)

  useEffect(() => {
    at.current = Math.min(at.current, total)
    if (at.current >= total || reducedMotion() || typeof requestAnimationFrame === 'undefined') {
      setShown(total)
      return
    }
    let frame = 0
    let last = performance.now()
    const tick = (now: number) => {
      const next = revealStep(total, at.current, now - last, live)
      last = now
      at.current = next
      setShown(next)
      if (next < total) frame = requestAnimationFrame(tick)
    }
    frame = requestAnimationFrame(tick)
    return () => cancelAnimationFrame(frame)
  }, [total, live])

  return cutAtWord(text, Math.min(shown, total))
}
