/** Intl can put a narrow no-break space before AM/PM depending on the ICU version. */
function plain(text: string): string {
  return text.replace(/[  ]/g, ' ')
}

/** The time zone every time is shown in: the one chosen in Settings, by default the host's.
 * Module state, set once by the app's frame before any page renders (`AppLayout`). */
let zone = 'UTC'

const FORMATS = {
  clock: { hour: 'numeric', minute: '2-digit', hour12: true, timeZoneName: 'short' },
  clockOnly: { hour: 'numeric', minute: '2-digit', hour12: true },
  seconds: { hour: 'numeric', minute: '2-digit', second: '2-digit', hour12: true },
  dayOnly: { month: 'short', day: 'numeric' },
  zoneName: { hour: 'numeric', timeZoneName: 'short' },
  local24: { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' },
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

/** Use this IANA time zone from now on. A name the browser does not know falls back to UTC.
 * Returns the zone in use. */
export function setTimeZone(next: string): string {
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: next })
    zone = next
  } catch {
    zone = 'UTC'
  }
  return zone
}

/** The zone's short name at a moment (it changes with daylight saving): "UTC", "GMT+5:30", "PST". */
export function zoneLabel(at: Date = new Date()): string {
  const part = formatter('zoneName')
    .formatToParts(at)
    .find((p) => p.type === 'timeZoneName')
  return part ? plain(part.value) : zone
}

/** "3:12 PM UTC": 12-hour clock with the zone named; "Nov 26, 3:12 PM UTC" for a time that
 * is not today in the zone in use, so an old time never reads as today's. */
export function formatClock(iso: string, now: Date = new Date()): string {
  const at = new Date(iso)
  const clock = plain(formatter('clock').format(at))
  const day = formatter('dayOnly')
  return day.format(at) === day.format(now) ? clock : `${plain(day.format(at))}, ${clock}`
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

/** "2:00 AM UTC": a time of day kept in UTC, as it falls today in the zone in use. */
export function formatHour(hour: number, minute = 0): string {
  // A time that recurs every day: the clock only, never a date, whichever day it falls on in
  // the zone in use.
  return plain(formatter('clock').format(todayAtUtc(hour, minute)))
}

/** The half hours of the day, to pick a daily time from. Each is kept in UTC (`hour`, `minute`)
 * and labelled as it falls today in the zone in use ("7:00 AM"), in that zone's order. */
export function halfHours(): { hour: number; minute: number; label: string }[] {
  const slots = Array.from({ length: 48 }, (_, i) => {
    const hour = Math.floor(i / 2)
    const minute = (i % 2) * 30
    const at = todayAtUtc(hour, minute)
    const parts = formatter('local24').formatToParts(at)
    const part = (type: string) => Number(parts.find((p) => p.type === type)?.value ?? 0)
    return { hour, minute, label: formatTime(at.toISOString()), order: (part('hour') % 24) * 60 + part('minute') }
  })
  return slots.sort((a, b) => a.order - b.order).map(({ hour, minute, label }) => ({ hour, minute, label }))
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
