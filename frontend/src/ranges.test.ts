import { describe, expect, it } from 'vitest'

import { rangeBounds } from './ranges'

describe('rangeBounds', () => {
  it('gives the start and end of each range, ending now', () => {
    const now = Date.UTC(2026, 11, 6, 12, 0)
    expect(rangeBounds('1h', now)).toEqual({ from: '2026-12-06T11:00:00.000Z', to: '2026-12-06T12:00:00.000Z' })
    expect(rangeBounds('30d', now).from).toBe('2026-11-06T12:00:00.000Z')
  })
})
