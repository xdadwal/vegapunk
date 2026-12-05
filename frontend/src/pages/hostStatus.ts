import type { Source, Status } from '../types'

/** Whether a host is being read: online while capture succeeds, degraded once it has gone quiet,
 * offline when the last read failed, unknown while Vegapunk is starting. */
export function hostStatus(source: Source): Status {
  if (!source.ok && source.error === null && source.last_success_at === null && !source.stale) return 'unknown'
  if (!source.ok) return 'offline'
  if (source.stale) return 'degraded'
  return 'online'
}
