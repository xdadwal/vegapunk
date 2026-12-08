import { Link } from 'react-router'

import { formatClockSafe } from '../format'
import type { FindingList } from '../types'
import { usePolling } from '../usePolling'
import { Alert } from './Alert'
import { AgentInline } from './AgentText'

const SHOWN = 3

type Props = {
  /** The findings' subject: a container's name, or `host` for the host itself. */
  subject: string
}

/** The open findings about one container or the host, each as a warning Alert with a link to
 * review it, as the prototype's Container and Host pages show them. Nothing when there are none,
 * or while the list can't be read (the Findings page says why). */
export function OpenFindings({ subject }: Props) {
  const list = usePolling<FindingList>('/findings?status=open', { intervalMs: 15_000 })
  const open = (list.data?.items ?? []).filter((f) => f.status === 'open' && f.subject === subject)
  if (open.length === 0) return null
  return (
    <div className="page-stack" aria-label="Open findings" role="group">
      {open.slice(0, SHOWN).map((f) => (
        <Alert
          key={f.id}
          tone="warning"
          title={<AgentInline text={f.title} />}
          action={
            <Link className="vp-btn vp-btn-secondary vp-btn-sm" to={`/findings/${encodeURIComponent(f.id)}`}>
              Review
            </Link>
          }
        >
          Open since {formatClockSafe(f.first_seen_at)}.
        </Alert>
      ))}
      {open.length > SHOWN && (
        <Link to={`/findings?subject=${encodeURIComponent(subject)}`}>See all {open.length} open findings</Link>
      )}
    </div>
  )
}
