import type { PermissionLevel } from './types'

/** The agent permission levels, in order, with what each allows: Settings > Checks offers them and
 * the Agent page names the one in force. */
export const LEVELS: { value: PermissionLevel; label: string; hint: string }[] = [
  {
    value: 'observe_only',
    label: 'Observe only',
    hint: 'the agent reads and reports. It can propose fixes, but none can be approved.',
  },
  {
    value: 'ask_first',
    label: 'Ask first',
    hint: 'the agent proposes fixes and nothing changes until you approve each one.',
  },
  {
    value: 'auto_fix',
    label: 'Auto-fix',
    hint: 'a fix that only starts or restarts a container runs on its own, and its tool refuses anything else. Stopping, updating and cleaning up always ask.',
  },
]

export function levelLabel(level: PermissionLevel): string {
  return LEVELS.find((l) => l.value === level)?.label ?? level
}
