import { useEffect, useImperativeHandle, useState } from 'react'
import type { FormEvent, Ref } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { Input } from '../components/Input'
import type { SectionHandle } from '../components/section'
import { Spinner } from '../components/Spinner'
import { formatDay } from '../format'
import type { GitHubState } from '../types'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

const MASK = '•'.repeat(12)

function detail(error: unknown): string {
  return error instanceof ApiError ? error.detail : "Couldn't reach the server."
}

/** The GitHub tab: an optional token (saved by the page's Save) and the linked repositories
 * (added, checked and removed at once: they are actions, not fields). */
export function GitHubSection({ ref, onDirty }: Props) {
  const { request } = useAuth()
  const [state, setState] = useState<GitHubState | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [token, setToken] = useState('')
  const [tokenFailure, setTokenFailure] = useState<string | null>(null)
  const [adding, setAdding] = useState('')
  const [busy, setBusy] = useState<string | null>(null) // 'add', 'token', or a repository's id
  const [failure, setFailure] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    request<GitHubState>('/github').then(
      (loaded) => {
        if (!current) return
        setState(loaded)
        setLoadFailed(false)
      },
      () => current && setLoadFailed(true),
    )
    return () => {
      current = false
    }
  }, [request, attempt])

  const typed = token.trim()
  const dirty = typed !== ''
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    setTokenFailure(null)
    try {
      setState(await request<GitHubState>('/github/token', { method: 'PUT', body: { token: typed } }))
      setToken('')
      return true
    } catch (error) {
      setTokenFailure(detail(error))
      return false
    }
  }
  function reset() {
    setToken('')
    setTokenFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  /** Run an action that answers with the new state, showing its error if it fails. */
  async function act(key: string, run: () => Promise<GitHubState | void>): Promise<boolean> {
    setBusy(key)
    setFailure(null)
    try {
      const next = await run()
      setState(next ?? (await request<GitHubState>('/github')))
      return true
    } catch (error) {
      setFailure(detail(error))
      return false
    } finally {
      setBusy(null)
    }
  }

  async function add(event: FormEvent) {
    event.preventDefault()
    const ok = await act('add', () =>
      request<GitHubState>('/github/repos', { method: 'POST', body: { repo: adding.trim() } }),
    )
    if (ok) setAdding('')
  }

  if (!state) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert tone="warning" title="Couldn't load the GitHub settings." />
        <Button onClick={() => setAttempt((n) => n + 1)}>Retry</Button>
      </div>
    ) : (
      <div role="status" className="page-note">
        <Spinner /> Loading…
      </div>
    )
  }

  return (
    <div className="profile-form">
      <Input
        label="GitHub token"
        type="password"
        mono
        autoComplete="off"
        spellCheck={false}
        value={token}
        onChange={(e) => setToken(e.target.value)}
        placeholder={state.token_saved ? (state.token_hint ?? '…').replace('…', MASK) : undefined}
        error={tokenFailure ?? undefined}
        hint={
          state.token_saved
            ? 'Saved token. Type a new one to replace it.'
            : 'Optional. Without one, only public repositories can be read, at 60 requests an hour. A fine-grained token with read-only access to Contents, Issues and Metadata reads private ones too, at 5,000 an hour.'
        }
      />
      {state.token_saved && (
        <Button
          disabled={busy !== null}
          loading={busy === 'token'}
          onClick={() =>
            void act('token', () => request<GitHubState>('/github/token', { method: 'PUT', body: { token: null } }))
          }
        >
          Remove token
        </Button>
      )}

      <h3 className="settings-subhead">Repositories</h3>
      <p className="page-note">
        Each container is matched to a repository here by its image or its name, and shows that repository&apos;s latest
        release. Change a match on the container&apos;s own page.
      </p>
      {state.repos.length === 0 ? (
        <p className="page-note">No repositories are linked yet.</p>
      ) : (
        <ul className="vp-list settings-repos" aria-label="Linked repositories">
          {state.repos.map((repo) => (
            <li key={repo.id} className="vp-service">
              <div className="vp-service-main">
                <div className="vp-service-name vp-mono">
                  <a href={repo.url} target="_blank" rel="noreferrer">
                    {repo.owner}/{repo.name}
                  </a>
                  {repo.private && ' (private)'}
                </div>
                {repo.description && <div className="vp-service-meta">{repo.description}</div>}
                <div className="vp-service-meta">
                  {repo.latest
                    ? `Latest release ${repo.latest.tag}${repo.latest.published_at ? `, ${formatDay(repo.latest.published_at)}` : ''}`
                    : 'No release published'}
                  {' · '}
                  {repo.containers.length > 0 ? (
                    <>
                      Linked to{' '}
                      {repo.containers.map((name, i) => (
                        <span key={name}>
                          {i > 0 && ', '}
                          <Link to={`/containers/${encodeURIComponent(name)}`}>{name}</Link>
                        </span>
                      ))}
                    </>
                  ) : (
                    'Not linked to a container'
                  )}
                </div>
                {repo.error && (
                  <div className="vp-service-meta settings-repo-error">Last check failed: {repo.error}</div>
                )}
              </div>
              <Button
                size="sm"
                disabled={busy !== null}
                loading={busy === `check-${repo.id}`}
                aria-label={`Check ${repo.owner}/${repo.name} now`}
                onClick={() =>
                  void act(`check-${repo.id}`, () =>
                    request<GitHubState>(`/github/repos/${repo.id}/check`, { method: 'POST' }),
                  )
                }
              >
                Check now
              </Button>
              <Button
                size="sm"
                disabled={busy !== null}
                loading={busy === `remove-${repo.id}`}
                aria-label={`Remove ${repo.owner}/${repo.name}`}
                onClick={() =>
                  void act(`remove-${repo.id}`, () => request<void>(`/github/repos/${repo.id}`, { method: 'DELETE' }))
                }
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form className="settings-repo-add" onSubmit={(e) => void add(e)} noValidate>
        <Input
          label="Add a repository"
          mono
          autoComplete="off"
          autoCapitalize="none"
          spellCheck={false}
          placeholder="owner/name"
          value={adding}
          onChange={(e) => setAdding(e.target.value)}
          hint="owner/name, or its github.com address. It is added at once, after GitHub confirms it can be read."
        />
        <Button type="submit" disabled={busy !== null || adding.trim() === ''} loading={busy === 'add'}>
          Add repository
        </Button>
      </form>
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}
