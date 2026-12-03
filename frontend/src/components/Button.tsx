import { Children } from 'react'
import type { ButtonHTMLAttributes, Ref } from 'react'

import { cx } from './cx'
import { Icon } from './Icon'
import { Spinner } from './Spinner'

type Props = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'ghost' | 'quiet' | 'danger'
  size?: 'md' | 'sm'
  loading?: boolean
  ref?: Ref<HTMLButtonElement>
}

export function Button({
  variant = 'secondary',
  size = 'md',
  loading = false,
  className,
  type = 'button',
  disabled,
  children,
  ...rest
}: Props) {
  // While loading, the spinner takes the place of a leading icon, as in the design system.
  const kids = Children.toArray(children)
  const leadingIcon =
    kids.length > 1 && typeof kids[0] === 'object' && kids[0] !== null && 'type' in kids[0] && kids[0].type === Icon
  const shown = loading && leadingIcon ? kids.slice(1) : children
  return (
    <button
      {...rest}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={cx(
        'vp-btn',
        `vp-btn-${variant}`,
        size === 'sm' && 'vp-btn-sm',
        loading && 'vp-btn-loading',
        className,
      )}
    >
      {loading && <Spinner size={size === 'sm' ? 14 : 16} />}
      {shown}
    </button>
  )
}
