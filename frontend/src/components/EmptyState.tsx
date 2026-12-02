import { Box, CircleAlert, Search } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import type { ReactNode } from 'react'

import { cx } from './cx'
import { Icon } from './Icon'

type Kind = 'empty' | 'no-results' | 'error'

const DEFAULT_ICON: Record<Kind, LucideIcon> = { empty: Box, 'no-results': Search, error: CircleAlert }

type Props = {
  title: string
  children?: ReactNode
  /** empty: nothing exists yet · no-results: a search or filter matched nothing · error: the data failed to load
   * (announced to screen readers and styled as a problem). */
  kind?: Kind
  /** The one Button that fixes it. */
  action?: ReactNode
  /** An optional ghost link, such as to the docs. */
  secondaryAction?: ReactNode
  /** The object that is missing; each kind has a default. */
  icon?: LucideIcon
  /** Inside cards, lists and tab panels. */
  compact?: boolean
  /** So the title fits the page outline (default 2). */
  headingLevel?: 2 | 3 | 4
  className?: string
}

/** Fills a page, card or list that has nothing to show, and says what to do next. */
export function EmptyState({
  title,
  children,
  kind = 'empty',
  action,
  secondaryAction,
  icon,
  compact = false,
  headingLevel = 2,
  className,
}: Props) {
  const Heading = `h${headingLevel}` as const
  return (
    <div
      className={cx('vp-empty', `vp-empty-${kind}`, compact && 'vp-empty-compact', className)}
      role={kind === 'error' ? 'alert' : undefined}
    >
      <div className="vp-empty-icon">
        <Icon icon={icon ?? DEFAULT_ICON[kind]} size={compact ? 20 : 24} />
      </div>
      <Heading className="vp-empty-title">{title}</Heading>
      {children && <div className="vp-empty-text">{children}</div>}
      {(action || secondaryAction) && (
        <div className="vp-empty-actions">
          {action}
          {secondaryAction}
        </div>
      )}
    </div>
  )
}
