import type { ContainerItem } from './types'

const WORDS: Record<string, string> = {
  running: 'Running',
  restarting: 'Restarting',
  paused: 'Paused',
  exited: 'Exited',
  dead: 'Dead',
  created: 'Created',
  removing: 'Removing',
}

/** The word on a container's StatusBadge: Docker's own state, so it matches the Status filter
 * ("Running", "Exited"), with "Unhealthy" for a running container whose health check fails.
 * The badge's colour still comes from `status` (online, degraded, offline, unknown). */
export function containerLabel(c: Pick<ContainerItem, 'state' | 'health'>): string {
  if (c.state === 'running' && c.health === 'unhealthy') return 'Unhealthy'
  return WORDS[c.state] ?? 'No status'
}
