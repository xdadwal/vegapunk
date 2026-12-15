/** Intl can put a narrow no-break space before AM/PM depending on the ICU version. */
function plain(text: string): string {
  return text.replace(/[  ]/g, ' ')
}

/** Every time is shown in UTC, like every time Vegapunk stores, the agent writes and host
 * commands print (decided 2026-12-06). */
const zone = 'UTC'

const FORMATS = {
  clock: { hour: 'numeric', minute: '2-digit', hour12: true, timeZoneName: 'short' },
  clockOnly: { hour: 'numeric', minute: '2-digit', hour12: true },
  seconds: { hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true },
  dayOnly: { month: 'short', day: 'numeric' },
  dayYear: { month: 'short', day: 'numeric', year: 'numeric' },
  yearOnly: { year: 'numeric' },
} satisfies Record<string, Intl.DateTimeFormatOptions>

const formatters = new Map<string, Intl.DateTimeFormat>()

function formatter(kind: keyof typeof FORMATS): Intl.DateTimeFormat {
  const key = `${zone} ${kind}`
  let found = formatters.get(key)
  if (!found) {
    found = new Intl.DateTimeFormat('en-US', { ...FORMATS[kind], timeZone: zone })
    formatters.set(key, found)
  }
  return found
}

/** The zone's name, for a label beside times shown without it: always "UTC". */
export function zoneLabel(): string {
  return zone
}

/** "3:12 PM UTC": 12-hour clock with the zone named; "Nov 26, 3:12 PM UTC" for a time that
 * is not today (in UTC), so an old time never reads as today's; "Nov 26, 2025, 3:12 PM UTC"
 * when it is not in the current UTC year. */
export function formatClock(iso: string, now: Date = new Date()): string {
  const at = new Date(iso)
  const clock = plain(formatter('clock').format(at))
  const day = formatter('dayOnly')
  if (day.format(at) === day.format(now)) return clock
  const year = formatter('yearOnly')
  const shown = year.format(at) === year.format(now) ? day : formatter('dayYear')
  return `${plain(shown.format(at))}, ${clock}`
}

/** "1:48:02 PM", or a dash for a time that cannot be read. */
export function formatSeconds(iso: string): string {
  if (Number.isNaN(new Date(iso).getTime())) return '—'
  return plain(formatter('seconds').format(new Date(iso)))
}

/** "3:12 PM", for chart axes where the zone is stated once elsewhere. */
export function formatTime(iso: string): string {
  return plain(formatter('clockOnly').format(new Date(iso)))
}

/** "Nov 26", for chart axes over days. */
export function formatDay(iso: string): string {
  return plain(formatter('dayOnly').format(new Date(iso)))
}

/** "Nov 26, 3:00 PM", for reading a single point on a chart that spans days. */
export function formatDayTime(iso: string): string {
  return `${formatDay(iso)}, ${formatTime(iso)}`
}

const UNITS = ['KiB', 'MiB', 'GiB', 'TiB']

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${Math.round(bytes)} B`
  let value = bytes
  let unit = -1
  while (value >= 1024 && unit < UNITS.length - 1) {
    value /= 1024
    unit += 1
  }
  return `${value.toFixed(1)} ${UNITS[unit]}`
}

/** "1.2 MiB/s", for a rate in bytes per second. */
export function formatRate(bytesPerSecond: number): string {
  return `${formatBytes(bytesPerSecond)}/s`
}

/** "0.47", "12.3": a plain number such as a load average. */
export function formatNumber(value: number): string {
  return value < 10 ? value.toFixed(2) : value.toFixed(1)
}

/** "45.5 °C". */
export function formatCelsius(value: number): string {
  return `${value.toFixed(1)} °C`
}

/** A percentage without its sign, for a Stat that shows the unit separately: "23", "4.3", or null. */
export function percentValue(value: number | null): string | null {
  if (value === null) return null
  return value < 10 ? value.toFixed(1) : String(Math.round(value))
}

/** "23%", "4.3%" below 10, and a dash for no value. */
export function formatPercent(value: number | null): string {
  if (value === null) return '—'
  return value < 10 ? `${value.toFixed(1)}%` : `${Math.round(value)}%`
}

function plural(count: number, noun: string): string {
  return `${count} ${noun}${count === 1 ? '' : 's'}`
}

export function formatUptime(bootIso: string, now: Date): string {
  const seconds = Math.max(0, Math.floor((now.getTime() - new Date(bootIso).getTime()) / 1000))
  if (seconds >= 86400) return plural(Math.floor(seconds / 86400), 'day')
  if (seconds >= 3600) return plural(Math.floor(seconds / 3600), 'hour')
  if (seconds >= 60) return plural(Math.floor(seconds / 60), 'minute')
  return 'less than a minute'
}

export function formatAgo(iso: string, now: Date): string {
  const seconds = Math.floor((now.getTime() - new Date(iso).getTime()) / 1000)
  if (seconds <= 0) return 'just now'
  if (seconds < 60) return `${seconds}s ago`
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`
  return `${plural(Math.floor(seconds / 86400), 'day')} ago`
}

function todayAtUtc(hour: number, minute: number): Date {
  const today = new Date()
  today.setUTCHours(hour, minute, 0, 0)
  return today
}

/** "2:00 AM UTC": a time of day kept in UTC, the clock only, never a date. */
export function formatHour(hour: number, minute = 0): string {
  return plain(formatter('clock').format(todayAtUtc(hour, minute)))
}

/** The half hours of the day in UTC, to pick a daily time from: `hour`, `minute` and a label
 * ("7:00 AM"). */
export function halfHours(): { hour: number; minute: number; label: string }[] {
  return Array.from({ length: 48 }, (_, i) => {
    const hour = Math.floor(i / 2)
    const minute = (i % 2) * 30
    return { hour, minute, label: formatTime(todayAtUtc(hour, minute).toISOString()) }
  })
}

/** Like formatClock, but an unparsable string is shown as it came instead of throwing. */
export function formatClockSafe(iso: string): string {
  return Number.isNaN(new Date(iso).getTime()) ? iso : formatClock(iso)
}

/** An error's detail, then a sentence saying what is not affected: no leading space, one full stop between. */
export function errorText(detail: string | undefined, rest: string): string {
  const d = detail?.trim()
  return d ? `${/[.!?…]$/.test(d) ? d : `${d}.`} ${rest}` : rest
}

// Decimal units: the defaults are round numbers of them (2,000,000 bytes is 2 MB).
const SIZE_UNITS: [number, string][] = [
  [1_000_000_000, 'GB'],
  [1_000_000, 'MB'],
  [1_000, 'KB'],
]
const SIZE_FACTORS: Record<string, number> = {
  b: 1,
  byte: 1,
  bytes: 1,
  kb: 1_000,
  mb: 1_000_000,
  gb: 1_000_000_000,
  kib: 1_024,
  mib: 1_048_576,
  gib: 1_073_741_824,
}

/** "2 MB", "512 KB", "2.5 MB": the largest unit the size reaches, with at most three decimals
 * when that is exact; otherwise its bytes. */
export function formatSize(bytes: number): string {
  for (const [size, word] of SIZE_UNITS) {
    const n = bytes / size
    if (n >= 1 && Math.abs(n * 1000 - Math.round(n * 1000)) < 1e-6) return `${Number(n.toFixed(3))} ${word}`
  }
  return `${bytes.toLocaleString('en-US')} bytes`
}

/** Bytes from "2 MB", "512kb", "1.5 MiB" or a plain number of bytes; null if it isn't one. */
export function parseSize(text: string): number | null {
  const m = /^([0-9][0-9,_]*(?:\.[0-9]+)?)\s*([a-z]+)?$/i.exec(text.trim())
  if (!m) return null
  const factor = SIZE_FACTORS[(m[2] ?? 'b').toLowerCase()]
  if (factor === undefined) return null
  const bytes = Number(m[1].replace(/[,_]/g, '')) * factor
  const whole = Math.round(bytes)
  return Number.isFinite(bytes) && Math.abs(bytes - whole) < 1e-6 ? whole : null
}

/** The currencies a price can be typed in (ISO 4217), as the server lists them. */
export const CURRENCIES = ['USD', 'INR', 'EUR', 'GBP', 'JPY', 'CNY', 'CAD', 'AUD', 'CHF', 'SGD'] as const

const money = new Map<string, Intl.NumberFormat>()

/** "$0.0123", "₹12.50", "¥1,234": a cost in its currency, nothing converted, with 2 to 4
 * decimals as the server rounds it (yen 0 to 2). An unknown code reads as dollars. */
export function formatCost(cost: number, currency: string): string {
  const code = (CURRENCIES as readonly string[]).includes(currency) ? currency : 'USD'
  let found = money.get(code)
  if (!found) {
    const yen = code === 'JPY'
    found = new Intl.NumberFormat('en-US', {
      style: 'currency',
      currency: code,
      currencyDisplay: 'narrowSymbol',
      minimumFractionDigits: yen ? 0 : 2,
      maximumFractionDigits: yen ? 2 : 4,
    })
    money.set(code, found)
  }
  return plain(found.format(cost))
}
