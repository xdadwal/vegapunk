import { ChevronRight } from 'lucide-react'
import type { ReactNode } from 'react'

import { Icon } from './Icon'

type Props = {
  title: string
  /** The element's id, so a link can scroll to it. */
  id?: string
  /** How many settings in it differ from their default; shown as "n changed" when above 0. */
  changed: number
  open: boolean
  onToggle: () => void
  children: ReactNode
}

/** A folding card for one group of settings (the app's own; the design system has no
 * disclosure). The page holds whether it is open, so reloading the data never folds it. */
export function FoldSection({ title, id, changed, open, onToggle, children }: Props) {
  return (
    <details id={id} className="vp-card fold-section" open={open}>
      <summary
        onClick={(e) => {
          e.preventDefault()
          onToggle()
        }}
      >
        <Icon icon={ChevronRight} size={16} className="fold-section-arrow" />
        <span className="fold-section-title">{title}</span>
        {changed > 0 && <span className="fold-section-count"> · {changed} changed</span>}
      </summary>
      <div className="profile-form fold-section-body">{children}</div>
    </details>
  )
}

/** Which sections are open, by key. */
export function toggled(current: ReadonlySet<string>, key: string): ReadonlySet<string> {
  const next = new Set(current)
  if (next.has(key)) next.delete(key)
  else next.add(key)
  return next
}
