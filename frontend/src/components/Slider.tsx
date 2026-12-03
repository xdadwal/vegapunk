import { useId, useState } from 'react'

import { cx } from './cx'

type Props = {
  label: string
  /** Controlled value; omit and use defaultValue for uncontrolled. */
  value?: number
  defaultValue?: number
  onChange?: (value: number) => void
  min?: number
  max?: number
  step?: number
  /** Appended to the value, the min and max captions and the screen-reader value: "%", " GB". */
  unit?: string
  /** What the setting does, or why it is disabled. */
  hint?: string
  disabled?: boolean
  id?: string
  className?: string
}

/** A labelled range: the label with the current value, the track, the min and max, and a hint. */
export function Slider({
  label,
  value,
  defaultValue,
  onChange,
  min = 0,
  max = 100,
  step = 1,
  unit = '',
  hint,
  disabled,
  id,
  className,
}: Props) {
  const generated = useId()
  const fieldId = id ?? generated
  const hintId = `${fieldId}-hint`
  const [own, setOwn] = useState(defaultValue ?? min)
  const current = value ?? own
  const fmt = (n: number) => `${n.toLocaleString('en-US')}${unit}`
  const text = fmt(current)

  return (
    <div className={cx('vp-field', 'vp-slider-field', disabled && 'vp-slider-disabled', className)}>
      <div className="vp-slider-head">
        <label className="vp-label" htmlFor={fieldId}>
          {label}
        </label>
        <span className="vp-slider-value" aria-hidden="true">
          {text}
        </span>
      </div>
      <input
        id={fieldId}
        type="range"
        className="vp-slider"
        min={min}
        max={max}
        step={step}
        value={current}
        disabled={disabled}
        aria-valuetext={text}
        aria-describedby={hint ? hintId : undefined}
        onChange={(event) => {
          const next = Number(event.target.value)
          if (value === undefined) setOwn(next)
          onChange?.(next)
        }}
      />
      <div className="vp-slider-scale" aria-hidden="true">
        <span>{fmt(min)}</span>
        <span>{fmt(max)}</span>
      </div>
      {hint && (
        <div id={hintId} className="vp-hint">
          {hint}
        </div>
      )}
    </div>
  )
}
