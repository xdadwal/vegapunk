import { useState } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatDay } from '../format'
import type { GitHubState, RepoLink } from '../types'
import { usePolling } from '../usePolling'
import { Alert } from './Alert'
import { Select } from './Select'

type Props = { container: string; link: RepoLink; onChanged: () => void }

const AUTO = 'auto'
const NONE = 'none'

/** The GitHub repository a container goes with: what it is, its latest release beside the
 * running tag, and a way to choose another repository or none. */
export function ContainerRepo({ container, link, onChanged }: Props) {
  const { request } = useAuth()
  const github = usePolling<GitHubState>('/github', { intervalMs: 60_000 })
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const repos = github.data?.repos ?? []
  const repo = link.repo

  async function choose(value: string) {
    setBusy(true)
    setFailure(null)
    const body = value === AUTO || value === NONE ? { mode: value } : { mode: 'manual', repo_id: Number(value) }
    try {
      await request(`/containers/${encodeURIComponent(container)}/repo`, { method: 'PUT', body })
      onChanged()
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
    } finally {
      setBusy(false)
    }
  }

  if (github.data && repos.length === 0) {
    return (
      <p className="page-note">
        No GitHub repositories are linked. <Link to="/settings?tab=github">Link one in Settings</Link> to see its
        releases here and let the agent read it.
      </p>
    )
  }

  const value = link.mode === 'manual' && repo ? String(repo.id) : link.mode === 'none' ? NONE : AUTO
  return (
    <div className="repo-block">
      {repo ? (
        <>
          <p className="repo-line">
            <a className="vp-mono" href={repo.url} target="_blank" rel="noreferrer">
              {repo.owner}/{repo.name}
            </a>{' '}
            <span className="page-note">{link.mode === 'auto' ? 'matched automatically' : 'chosen by you'}</span>
          </p>
          {repo.description && <p className="page-note">{repo.description}</p>}
          <p className="repo-line">
            {repo.latest ? (
              <>
                Latest release{' '}
                {repo.latest.url ? (
                  <a className="vp-mono" href={repo.latest.url} target="_blank" rel="noreferrer">
                    {repo.latest.tag}
                  </a>
                ) : (
                  <span className="vp-mono">{repo.latest.tag}</span>
                )}
                {repo.latest.published_at && `, ${formatDay(repo.latest.published_at)}`}
              </>
            ) : (
              'No release published.'
            )}
            {repo.running && (
              <>
                {' · running '}
                <span className="vp-mono">{repo.running}</span>
              </>
            )}
          </p>
          {repo.update === 'available' && (
            <Alert tone="info" title="A newer release is available">
              This container runs <code>{repo.running}</code>; the repository&apos;s latest release is{' '}
              <code>{repo.latest?.tag}</code>. A newer release never updates a container by itself; only a fix you
              approve can.
            </Alert>
          )}
          {repo.error && (
            <Alert tone="warning" title="Couldn't read GitHub">
              {repo.error}
            </Alert>
          )}
        </>
      ) : (
        <p className="page-note">
          {link.mode === 'none' ? 'No repository, by your choice.' : 'No linked repository matches this container.'}
        </p>
      )}
      <Select
        label="Repository"
        value={value}
        disabled={busy || !github.data}
        onChange={(e) => void choose(e.target.value)}
        options={[
          { value: AUTO, label: 'Automatic' },
          { value: NONE, label: 'None' },
          ...repos.map((r) => ({ value: String(r.id), label: `${r.owner}/${r.name}` })),
        ]}
        hint="Automatic matches this container's image or name to a repository linked in Settings. Changes apply at once."
      />
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}
