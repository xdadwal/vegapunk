import { act, renderHook } from '@testing-library/react'

import { cutAtWord, DONE_CATCHUP_MS, MIN_CPS, revealPacing, revealStep, useReveal } from './useReveal'

describe('revealStep', () => {
  it('never goes past what has arrived', () => {
    expect(revealStep(10, 9, 1000, true)).toBe(10)
    expect(revealStep(10, 10, 16, true)).toBe(10)
  })

  it('keeps a steady minimum pace for a small backlog', () => {
    // 16 ms at MIN_CPS is under one character: it still moves by one.
    expect(revealStep(5, 0, 16, true)).toBe(1)
    expect(revealStep(1000, 0, 1000, true)).toBeGreaterThanOrEqual(MIN_CPS)
  })

  it('speeds up with the backlog, so a fast provider is never left far behind', () => {
    const small = revealStep(100, 0, 100, true)
    const large = revealStep(3000, 0, 100, true)
    expect(large).toBeGreaterThan(small * 5)
  })

  it('shows the rest quickly once the answer has ended', () => {
    let shown = 0
    let elapsed = 0
    while (shown < 6000 && elapsed < 2000) {
      shown = revealStep(6000, shown, 16, false)
      elapsed += 16
    }
    expect(shown).toBe(6000)
    expect(elapsed).toBeLessThanOrEqual(DONE_CATCHUP_MS * 1.5)
  })
})

describe('cutAtWord', () => {
  it('ends at a word break when one is close', () => {
    expect(cutAtWord('The disk is filling up', 14)).toBe('The disk is ')
  })

  it('keeps the whole text once all of it is shown', () => {
    expect(cutAtWord('All is well.', 12)).toBe('All is well.')
  })

  it('cuts mid-word only in a long run with no break, and never inside a surrogate pair', () => {
    expect(cutAtWord('a'.repeat(60), 40)).toBe('a'.repeat(40))
    expect(cutAtWord('ok 😀', 4)).toBe('ok ')
  })
})

describe('useReveal', () => {
  beforeEach(() => {
    revealPacing.instant = false
  })

  it('shows text present when it mounts at once (a saved answer)', () => {
    const { result } = renderHook(() => useReveal('Saved answer.', false))
    expect(result.current).toBe('Saved answer.')
  })

  it('reveals new text over several frames, then all of it', async () => {
    const { result, rerender } = renderHook(({ text, live }) => useReveal(text, live), {
      initialProps: { text: '', live: true },
    })
    const answer = 'The container ran out of memory and was restarted three times. '.repeat(4)
    rerender({ text: answer, live: true })
    expect(result.current).toBe('')
    await act(async () => {
      await new Promise((r) => setTimeout(r, 120))
    })
    expect(result.current.length).toBeGreaterThan(0)
    expect(result.current.length).toBeLessThan(answer.length)
    rerender({ text: answer, live: false })
    await act(async () => {
      await new Promise((r) => setTimeout(r, DONE_CATCHUP_MS + 300))
    })
    expect(result.current).toBe(answer)
  })
})
