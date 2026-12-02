import { useId } from 'react'
import type { ButtonHTMLAttributes } from 'react'

import { cx } from './cx'

type Props = Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'onChange' | 'role' | 'children'> & {
  label: string
  checked: boolean
  onChange: (checked: boolean) => void
  /** What the setting does, what it costs or what off means, when the label alone does not say. */
  hint?: string
}

/** An on/off setting. The label names the setting as something that is true when on. */
export function Switch({ label, checked, onChange, hint, className, id, ...rest }: Props) {
  const generated = useId()
  const switchId = id ?? generated
  const hintId = `${switchId}-hint`
  return (
    <div className={cx('vp-switch-block', className)}>
      <div className="vp-switch-field">
        <button
          aria-describedby={hint ? hintId : undefined}
          {...rest}
          id={switchId}
          type="button"
          role="switch"
          aria-checked={checked}
          className={cx('vp-switch', checked && 'vp-switch-on')}
          onClick={() => onChange(!checked)}
        >
          <span className="vp-switch-thumb" aria-hidden="true" />
        </button>
        <label className="vp-label" htmlFor={switchId}>
          {label}
        </label>
      </div>
      {hint && (
        <div id={hintId} className="vp-hint vp-switch-hint">
          {hint}
        </div>
      )}
    </div>
  )
}
