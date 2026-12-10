import '@testing-library/jest-dom/vitest'
import { cleanup, configure } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

import { revealPacing } from './useReveal'

// "Today" is the fixtures' day, so times in them read as today's ("3:12 PM UTC") and a time
// on another day shows its date. Only Date is faked: timers stay real.
beforeEach(() => {
  // Streamed text shows as it arrives in tests; useReveal.test.ts turns the pacing back on.
  revealPacing.instant = true
  vi.useFakeTimers({ toFake: ['Date'], now: new Date('2026-11-26T16:00:00Z'), shouldAdvanceTime: true })
})

// Under the parallel full-suite load a findBy can need more than the default second.
configure({ asyncUtilTimeout: 5000 })

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})
