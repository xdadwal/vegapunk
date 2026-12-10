import { ArrowDown } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode, WheelEvent } from 'react'

import { Button } from './Button'
import { Icon } from './Icon'

type Props = {
  children: ReactNode
  composer?: ReactNode
  label?: string
  /** Changing it (a new question sent) follows the newest content again, wherever the reader was. */
  followKey?: unknown
}

const NEAR_BOTTOM = 48

/** The scrolling conversation with its composer beneath. It follows the newest content
 * while the reader is at the bottom, and offers "Jump to latest" when they have scrolled up.
 *
 * Following is the reader's choice, not a distance (app addition, 2026-12-10): any scroll up,
 * however small, stops it, as does a finger on the screen, and only coming back within
 * NEAR_BOTTOM of the end (or Jump to latest, or `followKey` changing) starts it again. Judged by
 * distance alone, a reader who scrolled up a few lines while an answer streamed was pulled back
 * down by the next word. */
export function ChatThread({ children, composer, label = 'Agent chat', followKey }: Props) {
  const logRef = useRef<HTMLDivElement>(null)
  const [showJump, setShowJump] = useState(false)
  const following = useRef(true)
  const touching = useRef(false)
  // Where the last scroll left the log, to tell up from down; and where the last scroll this
  // component made put it, so the scroll event that move fires isn't taken for the reader's.
  const lastTop = useRef(0)
  const ownTop = useRef<number | null>(null)

  function toEnd(el: HTMLDivElement) {
    el.scrollTop = el.scrollHeight
    ownTop.current = el.scrollTop
    lastTop.current = el.scrollTop
  }

  useEffect(() => {
    const el = logRef.current
    if (!el || typeof MutationObserver === 'undefined') return
    toEnd(el)
    const observer = new MutationObserver(() => {
      if (following.current && !touching.current) {
        toEnd(el)
        setShowJump(false)
      } else if (el.scrollHeight > el.clientHeight) setShowJump(true)
    })
    observer.observe(el, { childList: true, subtree: true, characterData: true })
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    if (followKey === undefined) return
    const el = logRef.current
    // The question just sent is new content, so the observer hides Jump to latest.
    following.current = true
    if (el) toEnd(el)
  }, [followKey])

  function onScroll() {
    const el = logRef.current
    if (!el) return
    const top = el.scrollTop
    if (ownTop.current !== null && top === ownTop.current) {
      ownTop.current = null
      lastTop.current = top
      return
    }
    ownTop.current = null
    const movedUp = top < lastTop.current - 1
    lastTop.current = top
    const near = el.scrollHeight - top - el.clientHeight < NEAR_BOTTOM
    following.current = near && !movedUp
    if (following.current) setShowJump(false)
  }

  function onWheel(e: WheelEvent) {
    // The wheel says which way before the scroll lands; new text arriving in between must not
    // pull the reader back down.
    if (e.deltaY < 0) following.current = false
  }

  function onTouchEnd() {
    touching.current = false
    onScroll()
  }

  function jump() {
    const el = logRef.current
    following.current = true
    if (el) toEnd(el)
    setShowJump(false)
  }

  return (
    <div className="vp-chat">
      <div
        ref={logRef}
        className="vp-chat-log"
        role="log"
        aria-live="polite"
        aria-relevant="additions"
        aria-label={label}
        tabIndex={0}
        onScroll={onScroll}
        onWheel={onWheel}
        onTouchStart={() => (touching.current = true)}
        onTouchEnd={onTouchEnd}
        onTouchCancel={onTouchEnd}
      >
        {children}
      </div>
      {showJump && (
        <div className="vp-chat-jump">
          <Button size="sm" onClick={jump}>
            <Icon icon={ArrowDown} />
            Jump to latest
          </Button>
        </div>
      )}
      {composer && <div className="vp-chat-composer">{composer}</div>}
    </div>
  )
}
