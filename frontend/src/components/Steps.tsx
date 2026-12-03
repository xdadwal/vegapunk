import { Check } from 'lucide-react'
import type { ReactNode } from 'react'

import { cx } from './cx'
import { Icon } from './Icon'

export type StepItem = { label: ReactNode; detail?: ReactNode; state?: 'done' | 'current' | 'upcoming' }

const SAID = { done: 'Done: ', current: 'Current step: ', upcoming: 'Not started: ' }

/** Numbered progress for setup; the current step gets aria-current="step". */
export function Steps({ steps, label, className }: { steps: StepItem[]; label?: string; className?: string }) {
  return (
    <ol className={cx('vp-steps', className)} aria-label={label}>
      {steps.map((step, i) => {
        const state = step.state ?? 'upcoming'
        return (
          <li key={i} className={`vp-step vp-step-${state}`} aria-current={state === 'current' ? 'step' : undefined}>
            <span className="vp-step-mark" aria-hidden="true">
              {state === 'done' ? <Icon icon={Check} /> : i + 1}
            </span>
            <div className="vp-step-text">
              <div className="vp-step-label">
                <span className="vp-sr-only">{SAID[state]}</span>
                {step.label}
              </div>
              {step.detail && <div className="vp-step-detail">{step.detail}</div>}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
