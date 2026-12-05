import { Check, ChevronDown } from 'lucide-react'
import { useEffect, useId, useRef, useState } from 'react'
import type { FocusEventHandler, KeyboardEvent } from 'react'

import { cx } from './cx'
import { Icon } from './Icon'

export type SelectOption = { value: string; label: string; disabled?: boolean }

/** What `onChange` receives: event-like, so `e.target.value` works as with a native select. */
export type SelectChange = {
  target: { value: string; name?: string; id: string }
  currentTarget: { value: string; name?: string; id: string }
  type: 'change'
  preventDefault: () => void
  stopPropagation: () => void
}

type Props = {
  label: string
  options: (string | SelectOption)[]
  value?: string
  defaultValue?: string
  onChange?: (e: SelectChange) => void
  onBlur?: FocusEventHandler<HTMLButtonElement>
  onFocus?: FocusEventHandler<HTMLButtonElement>
  name?: string
  id?: string
  disabled?: boolean
  required?: boolean
  hint?: string
  error?: string
  className?: string
  /** Another element that describes the field, read after the hint. */
  'aria-describedby'?: string
}

const TYPEAHEAD_MS = 600
const PAGE = 8

/**
 * A labelled dropdown for a short, fixed list: the design system's select-only combobox, which
 * draws its own themed list instead of the browser's. An option with value `''` shows as a muted
 * placeholder. The trigger carries the chosen value in `data-value`.
 */
export function Select({
  label,
  options,
  value: controlled,
  defaultValue,
  onChange,
  onBlur,
  onFocus,
  name,
  id,
  disabled,
  required,
  hint,
  error,
  className,
  'aria-describedby': describedBy,
}: Props) {
  const generated = useId()
  const fieldId = id ?? generated
  const listId = `${fieldId}-list`
  const hintId = `${fieldId}-hint`
  const message = error ?? hint
  const opts: SelectOption[] = options.map((o) => (typeof o === 'string' ? { value: o, label: o } : o))
  const first = opts.find((o) => !o.disabled)
  const [own, setOwn] = useState(defaultValue ?? first?.value ?? '')
  const value = controlled ?? own
  const selIdx = opts.findIndex((o) => o.value === value)
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)
  const wrapRef = useRef<HTMLDivElement>(null)
  const btnRef = useRef<HTMLButtonElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const typed = useRef({ text: '', at: 0 })

  function step(from: number, dir: 1 | -1): number {
    for (let k = 1; k <= opts.length; k++) {
      const n = from + dir * k
      if (n < 0 || n >= opts.length) return from
      if (!opts[n].disabled) return n
    }
    return from
  }
  const edge = (end: boolean) => step(end ? opts.length : -1, end ? -1 : 1)

  function show(idx?: number) {
    if (disabled) return
    setActive(idx ?? (selIdx >= 0 && !opts[selIdx].disabled ? selIdx : edge(false)))
    setOpen(true)
  }
  function close(refocus: boolean) {
    setOpen(false)
    setActive(-1)
    if (refocus) btnRef.current?.focus()
  }
  function choose(i: number) {
    const o = opts[i]
    if (!o || o.disabled) return
    if (o.value !== value) {
      setOwn(o.value)
      const t = { value: o.value, name, id: fieldId }
      onChange?.({ target: t, currentTarget: t, type: 'change', preventDefault() {}, stopPropagation() {} })
    }
    close(true)
  }
  function typeahead(ch: string): number {
    const now = Date.now()
    const t = typed.current
    t.text = (now - t.at > TYPEAHEAD_MS ? '' : t.text) + ch.toLowerCase()
    t.at = now
    const start = open ? active : selIdx
    for (let k = 1; k <= opts.length; k++) {
      const n = (start + k + opts.length) % opts.length
      if (!opts[n].disabled && opts[n].label.toLowerCase().startsWith(t.text)) return n
    }
    return -1
  }

  function onKeyDown(e: KeyboardEvent<HTMLButtonElement>) {
    const k = e.key
    const letter = k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey
    if (!open) {
      if (k === 'ArrowDown' || k === 'ArrowUp' || k === 'Enter' || k === ' ') {
        e.preventDefault()
        show()
      } else if (k === 'Home' || k === 'End') {
        e.preventDefault()
        show(edge(k === 'End'))
      } else if (letter) {
        const m = typeahead(k)
        if (m >= 0) {
          e.preventDefault()
          show(m)
        }
      }
      return
    }
    if (k === 'Escape') {
      e.preventDefault()
      close(true)
    } else if (k === 'ArrowDown') {
      e.preventDefault()
      setActive(step(active, 1))
    } else if (k === 'ArrowUp') {
      e.preventDefault()
      if (e.altKey) choose(active)
      else setActive(step(active, -1))
    } else if (k === 'Home' || k === 'End') {
      e.preventDefault()
      setActive(edge(k === 'End'))
    } else if (k === 'PageDown' || k === 'PageUp') {
      e.preventDefault()
      let n = active
      for (let p = 0; p < PAGE; p++) n = step(n, k === 'PageDown' ? 1 : -1)
      setActive(n)
    } else if (k === 'Enter' || k === ' ') {
      e.preventDefault()
      choose(active)
    } else if (k === 'Tab') {
      if (active >= 0) choose(active)
      setOpen(false)
    } else if (letter) {
      const t = typeahead(k)
      if (t >= 0) {
        e.preventDefault()
        setActive(t)
      }
    }
  }

  // A click or touch outside closes the list without choosing.
  useEffect(() => {
    if (!open) return
    function onDown(e: Event) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false)
        setActive(-1)
      }
    }
    document.addEventListener('mousedown', onDown)
    document.addEventListener('touchstart', onDown)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('touchstart', onDown)
    }
  }, [open])

  // Keep the active option in view while moving with the keyboard.
  useEffect(() => {
    if (!open || active < 0) return
    const el = listRef.current?.children[active] as HTMLElement | undefined
    el?.scrollIntoView?.({ block: 'nearest' })
  }, [open, active])

  const current = selIdx >= 0 ? opts[selIdx] : null
  const placeholder = !current || current.value === ''
  const describedByIds = [message ? hintId : undefined, describedBy].filter(Boolean).join(' ') || undefined

  return (
    <div className={cx('vp-field', className)}>
      <label className="vp-label" htmlFor={fieldId}>
        {label}
      </label>
      <div className="vp-select-wrap" ref={wrapRef} data-open={open || undefined}>
        <button
          ref={btnRef}
          id={fieldId}
          type="button"
          role="combobox"
          className={cx('vp-input', 'vp-select', placeholder && 'vp-select-placeholder')}
          aria-haspopup="listbox"
          aria-expanded={open}
          aria-controls={listId}
          aria-activedescendant={open && active >= 0 ? `${fieldId}-opt-${active}` : undefined}
          aria-invalid={error ? true : undefined}
          aria-required={required || undefined}
          aria-describedby={describedByIds}
          data-value={value}
          disabled={disabled}
          onKeyDown={onKeyDown}
          onClick={() => (open ? close(false) : show())}
          onBlur={onBlur}
          onFocus={onFocus}
        >
          <span className="vp-select-value">{current ? current.label : ' '}</span>
          <Icon icon={ChevronDown} className="vp-select-chevron" />
        </button>
        {open && (
          <ul ref={listRef} id={listId} role="listbox" className="vp-select-list" tabIndex={-1} aria-label={label}>
            {opts.map((o, i) => {
              const selected = i === selIdx
              return (
                <li
                  key={`${o.value}-${i}`}
                  id={`${fieldId}-opt-${i}`}
                  role="option"
                  aria-selected={selected}
                  aria-disabled={o.disabled || undefined}
                  data-value={o.value}
                  className={cx('vp-select-option', i === active && 'vp-select-option-active')}
                  onMouseDown={(e) => e.preventDefault()}
                  onMouseMove={() => {
                    if (!o.disabled && i !== active) setActive(i)
                  }}
                  onClick={() => choose(i)}
                >
                  <span className="vp-select-option-label">{o.label}</span>
                  {selected && <Icon icon={Check} className="vp-select-check" />}
                </li>
              )
            })}
          </ul>
        )}
        {name && <input type="hidden" name={name} value={value} />}
      </div>
      {message && (
        <div id={hintId} className={cx('vp-hint', error !== undefined && 'vp-hint-error')}>
          {message}
        </div>
      )}
    </div>
  )
}
