import { useId } from 'react'
import type { SelectHTMLAttributes } from 'react'

import { cx } from './cx'

type Option = { value: string; label: string }

type Props = Omit<SelectHTMLAttributes<HTMLSelectElement>, 'children'> & {
  label: string
  options: Option[]
  hint?: string
}

/** A labelled native dropdown for a short, fixed list. */
export function Select({ label, options, hint, className, id, ...rest }: Props) {
  const generated = useId()
  const fieldId = id ?? generated
  return (
    <div className={cx('vp-field', className)}>
      <label className="vp-label" htmlFor={fieldId}>
        {label}
      </label>
      <div className="vp-select-wrap">
        <select
          aria-describedby={hint ? `${fieldId}-hint` : undefined}
          {...rest}
          id={fieldId}
          className="vp-input vp-select"
        >
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>
      {hint && (
        <div id={`${fieldId}-hint`} className="vp-hint">
          {hint}
        </div>
      )}
    </div>
  )
}
