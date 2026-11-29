import { useRef } from 'react'
import type { KeyboardEvent } from 'react'

import { cx } from './cx'

export type Tab<Id extends string> = { id: Id; label: string; note?: string }

type Props<Id extends string> = {
  label: string
  tabs: Tab<Id>[]
  value: Id
  onChange: (id: Id) => void
  /** The id prefix shared with the panels: tab `x` is `${idBase}-tab-x`, its panel `${idBase}-panel-x`. */
  idBase: string
}

/** Tabs over the parts of a page. Arrow keys, Home and End move between them. A tab's `note`
 * (such as "edited") is shown beside its label. */
export function Tabs<Id extends string>({ label, tabs, value, onChange, idBase }: Props<Id>) {
  const refs = useRef<Record<string, HTMLButtonElement | null>>({})

  function onKeyDown(event: KeyboardEvent) {
    const at = tabs.findIndex((t) => t.id === value)
    const next =
      event.key === 'ArrowRight'
        ? at + 1
        : event.key === 'ArrowLeft'
          ? at - 1
          : event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? tabs.length - 1
              : null
    if (next === null) return
    event.preventDefault()
    const target = tabs[(next + tabs.length) % tabs.length]
    onChange(target.id)
    refs.current[target.id]?.focus()
  }

  return (
    <div className="vp-tablist" role="tablist" aria-label={label} onKeyDown={onKeyDown}>
      {tabs.map((tab) => {
        const selected = tab.id === value
        return (
          <button
            key={tab.id}
            ref={(el) => {
              refs.current[tab.id] = el
            }}
            type="button"
            role="tab"
            id={`${idBase}-tab-${tab.id}`}
            aria-controls={`${idBase}-panel-${tab.id}`}
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            className={cx('vp-tab', selected && 'vp-tab-on')}
            onClick={() => onChange(tab.id)}
          >
            {tab.label}
            {tab.note && <span className="vp-tab-count">{tab.note}</span>}
          </button>
        )
      })}
    </div>
  )
}
