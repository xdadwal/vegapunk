import { formatSeconds } from '../format'
import type { EvidenceLine } from '../types'
import './evidence.css'

type Props = { lines: EvidenceLine[]; title?: string }

/** Lines the agent kept as evidence: monospace, one per row, shown as text and never as HTML. */
export function EvidenceLog({ lines, title }: Props) {
  if (lines.length === 0) return <p className="page-note">No evidence lines were kept.</p>
  const timed = lines.some((line) => line.at)
  return (
    <div className="evidence">
      {title && <div className="evidence-title">{title}</div>}
      <div className="evidence-scroll" tabIndex={0} role="region" aria-label={`${title ?? 'Evidence'} (scrollable)`}>
        <div className="evidence-list" role="list" aria-label={title ?? 'Evidence'}>
          {lines.map((line, i) => (
            <div
              key={i}
              role="listitem"
              className={line.source === 'metric' ? 'evidence-row evidence-note' : 'evidence-row'}
            >
              {timed && <span className="evidence-time">{line.at ? formatSeconds(line.at) : null}</span>}
              {line.source === 'metric' && <span className="evidence-label">Measured</span>}
              <span className="evidence-text">{line.text}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  )
}
