import {
  formatAgo,
  formatBytes,
  formatClock,
  formatClockSafe,
  formatCost,
  formatDayTime,
  formatHour,
  formatPercent,
  formatSeconds,
  formatSize,
  formatTime,
  formatUptime,
  parseSize,
  zoneLabel,
} from './format'

const NOW = new Date('2026-01-10T12:00:00Z')
const ago = (seconds: number) => new Date(NOW.getTime() - seconds * 1000).toISOString()

describe('formatBytes', () => {
  it.each([
    [0, '0 B'],
    [512, '512 B'],
    [1536, '1.5 KiB'],
    [3.9 * 1024 ** 3, '3.9 GiB'],
    [4 * 1024 ** 3, '4.0 GiB'],
    [2 * 1024 ** 4, '2.0 TiB'],
  ])('formats %d as %s', (bytes, text) => {
    expect(formatBytes(bytes)).toBe(text)
  })
})

describe('formatPercent', () => {
  it('rounds to whole numbers from 10 up and one decimal below', () => {
    expect(formatPercent(23)).toBe('23%')
    expect(formatPercent(23.6)).toBe('24%')
    expect(formatPercent(4.26)).toBe('4.3%')
    expect(formatPercent(0)).toBe('0.0%')
  })
  it('shows a dash when there is no value', () => {
    expect(formatPercent(null)).toBe('—')
  })
})

describe('formatUptime', () => {
  it.each([
    [41 * 86400, '41 days'],
    [86400, '1 day'],
    [3 * 3600, '3 hours'],
    [3600, '1 hour'],
    [12 * 60, '12 minutes'],
    [60, '1 minute'],
    [20, 'less than a minute'],
  ])('formats %d seconds as %s', (seconds, text) => {
    expect(formatUptime(ago(seconds), NOW)).toBe(text)
  })
})

describe('formatAgo', () => {
  it.each([
    [4, '4s ago'],
    [59, '59s ago'],
    [120, '2 min ago'],
    [3 * 3600, '3 h ago'],
    [86400, '1 day ago'],
    [2 * 86400, '2 days ago'],
  ])('formats %d seconds as %s', (seconds, text) => {
    expect(formatAgo(ago(seconds), NOW)).toBe(text)
  })
  it('says "just now" for a future or zero difference', () => {
    expect(formatAgo(ago(0), NOW)).toBe('just now')
    expect(formatAgo(ago(-30), NOW)).toBe('just now')
  })
})

describe('formatClock', () => {
  it('is a 12-hour clock in UTC with the zone named', () => {
    const now = new Date('2026-01-01T18:00:00Z')
    expect(formatClock('2026-01-01T15:12:00+00:00', now)).toBe('3:12 PM UTC')
    expect(formatClock('2026-01-01T00:05:00Z', now)).toBe('12:05 AM UTC')
  })

  it('gives the date of a time that is not today, so an old time never reads as today', () => {
    expect(formatClock('2026-01-01T15:12:00Z', new Date('2026-01-02T18:00:00Z'))).toBe('Jan 1, 3:12 PM UTC')
  })

  it('adds the year when the time is not in the current UTC year', () => {
    expect(formatClock('2025-12-30T15:12:00Z', new Date('2026-01-01T18:00:00Z'))).toBe('Dec 30, 2025, 3:12 PM UTC')
  })
})

describe('formatClockSafe', () => {
  it('matches formatClock for valid input and echoes invalid input', () => {
    expect(formatClockSafe('2026-11-26T15:12:00Z')).toBe('3:12 PM UTC')
    expect(formatClockSafe('not a date')).toBe('not a date')
  })
})

describe('time zone', () => {
  it('shows every time in UTC', () => {
    const at = '2026-01-10T09:42:05Z'
    const now = new Date('2026-01-10T12:00:00Z')
    expect(formatClock(at, now)).toBe('9:42 AM UTC')
    expect(formatTime(at)).toBe('9:42 AM')
    expect(formatSeconds(at)).toBe('9:42:05 AM')
    expect(formatDayTime('2026-01-10T20:00:00Z')).toBe('Jan 10, 8:00 PM')
    expect(zoneLabel()).toBe('UTC')
  })

  it('shows an hour stored in UTC as that hour', () => {
    expect(formatHour(2)).toBe('2:00 AM UTC')
    expect(formatHour(20)).toBe('8:00 PM UTC')
    expect(formatSeconds('not a time')).toBe('—')
  })
})

describe('sizes', () => {
  it('shows bytes in the largest unit that reads exactly', () => {
    expect(formatSize(2_000_000)).toBe('2 MB')
    expect(formatSize(10_000)).toBe('10 KB')
    expect(formatSize(50_000_000)).toBe('50 MB')
    expect(formatSize(2_500_000)).toBe('2.5 MB')
    expect(formatSize(1_000_000_000)).toBe('1 GB')
    expect(formatSize(999)).toBe('999 bytes')
  })

  it('reads a size with or without a unit', () => {
    expect(parseSize('2 MB')).toBe(2_000_000)
    expect(parseSize('512kb')).toBe(512_000)
    expect(parseSize('1.5 MB')).toBe(1_500_000)
    expect(parseSize('1 MiB')).toBe(1_048_576)
    expect(parseSize('2000000')).toBe(2_000_000)
    expect(parseSize('2,000,000 bytes')).toBe(2_000_000)
    expect(parseSize('2 parsecs')).toBeNull()
    expect(parseSize('lots')).toBeNull()
    expect(parseSize('0.5 bytes')).toBeNull()
  })
})

describe('formatCost', () => {
  it('names the currency and keeps 2 to 4 decimals', () => {
    expect(formatCost(0.0123, 'USD')).toBe('$0.0123')
    expect(formatCost(0.5, 'USD')).toBe('$0.50')
    expect(formatCost(0, 'USD')).toBe('$0.00')
    expect(formatCost(12.5, 'INR')).toBe('₹12.50')
    expect(formatCost(1234.56789, 'INR')).toBe('₹1,234.5679')
  })

  it('tells dollars, yen and yuan of different countries apart', () => {
    expect(formatCost(1.5, 'CAD')).toBe('CA$1.50')
    expect(formatCost(1.5, 'AUD')).toBe('A$1.50')
    expect(formatCost(1.5, 'SGD')).toBe('SGD 1.50')
    expect(formatCost(1.5, 'CNY')).toBe('CN¥1.50')
  })

  it('keeps at most 2 decimals for yen, which has none of its own', () => {
    expect(formatCost(1234, 'JPY')).toBe('¥1,234')
    expect(formatCost(3.14159, 'JPY')).toBe('¥3.14')
  })

  it('falls back to dollars for a code it does not know', () => {
    expect(formatCost(1, 'nope')).toBe('$1.00')
  })
})
