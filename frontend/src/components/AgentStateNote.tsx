import type { AgentState } from '../types'
import { StatusBadge } from './StatusBadge'

const LABEL: Record<Exclude<AgentState, 'done'>, string> = {
  waiting: 'Agent: looking into it',
  off: 'Agent: not run',
  failed: "Agent: couldn't look",
  none: 'Agent: found no cause',
}

/** A muted badge saying where the agent is on a finding. Nothing once it has written a diagnosis. */
export function AgentStateNote({ state }: { state: AgentState }) {
  if (state === 'done') return null
  return <StatusBadge status="unknown" label={LABEL[state]} />
}
