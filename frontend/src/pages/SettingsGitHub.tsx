import { RefreshCw } from 'lucide-react'
import { useEffect, useImperativeHandle, useState } from 'react'
import type { FormEvent, Ref } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { Input } from '../components/Input'
import { Select } from '../components/Select'
import type { SectionHandle } from '../components/section'
import { Skeleton } from '../components/Skeleton'
import { formatDay, formatDayTime, zoneLabel } from '../format'
import type { GitHubState } from '../types'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

const MASK = '•'.repeat(12)
const OTHER = ' other' // not a repository: their names have no spaces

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
  const [pick, setPick] = useState('') // a listed repository, OTHER to type one, or nothing yet
  const [busy, setBusy] = useState<string | null>(null) // 'add', 'token', or a repository's id
  // What a confirmation is asking to remove: the token, or one linked repository.
  const [removing, setRemoving] = useState<{ kind: 'token' } | { kind: 'repo'; id: number; name: string } | null>(null)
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

  // What the token can read and is not linked yet, to pick from. Without a list (no token,
  // or GitHub was never asked) a repository is typed.
  const linked = new Set((state?.repos ?? []).map((r) => `${r.owner}/${r.name}`.toLowerCase()))
  const listed = state?.available ?? null
  const choices = (listed ?? []).filter((r) => !linked.has(`${r.owner}/${r.name}`.toLowerCase()))
  const typing = listed === null || pick === OTHER
  const chosen = typing ? adding.trim() : pick

  async function add(event: FormEvent) {
    event.preventDefault()
    const ok = await act('add', () => request<GitHubState>('/github/repos', { method: 'POST', body: { repo: chosen } }))
    if (ok) {
      setAdding('')
      setPick('')
    }
  }

  if (!state) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the GitHub settings"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={4} label="Loading the GitHub settings" />
    )
  }

  // The repositories GitHub listed, to pick from; Add sits beside whichever field it adds from.
  const picker = listed !== null && (
    <Select
      label="Add a repository"
      value={pick}
      onChange={(e) => setPick(e.target.value)}
      options={[
        {
          value: '',
          label: choices.length > 0 ? 'Choose a repository' : 'Every listed repository is linked',
        },
        ...choices.map((r) => ({
          value: `${r.owner}/${r.name}`,
          label: `${r.owner}/${r.name}${r.private ? ' (private)' : ''}`,
        })),
        { value: OTHER, label: 'Other…' },
      ]}
      hint={
        state.available_fetched_at
          ? `The repositories your token can read, listed by GitHub on ${formatDayTime(state.available_fetched_at)} ${zoneLabel()}. Other… takes any public repository by name.`
          : undefined
      }
    />
  )
  const addButton = (
    <Button type="submit" disabled={busy !== null || chosen === ''} loading={busy === 'add'}>
      Add
    </Button>
  )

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
            : 'Optional. Without one, only public repositories can be read, at 60 requests an hour. A fine-grained token with read-only access to Contents, Issues, Pull requests and Metadata reads private ones too, at 5,000 an hour.'
        }
      />
      {state.token_saved && (
        <Button disabled={busy !== null} loading={busy === 'token'} onClick={() => setRemoving({ kind: 'token' })}>
          Remove GitHub token
        </Button>
      )}

      <div className="settings-subhead-row">
        <h3 className="settings-subhead">Repositories</h3>
        {state.token_saved && (
          <Button
            size="sm"
            variant="quiet"
            disabled={busy !== null}
            loading={busy === 'list'}
            onClick={() => void act('list', () => request<GitHubState>('/github/available', { method: 'POST' }))}
          >
            <Icon icon={RefreshCw} />
            {listed === null ? 'List my repositories' : 'Refresh list'}
          </Button>
        )}
      </div>
      <p className="page-note">
        Each container is matched to a repository here by its image or its name, and shows that repository&apos;s latest
        release. Change a match on the container&apos;s own page.
      </p>
      {state.repos.length === 0 ? (
        <EmptyState compact headingLevel={4} title="No repositories linked">
          No repositories are linked yet.
        </EmptyState>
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
                  {repo.latest ? (
                    <>
                      Latest release <span className="vp-mono">{repo.latest.tag}</span>
                      {repo.latest.published_at && `, ${formatDay(repo.latest.published_at)}`}
                    </>
                  ) : (
                    'No release published'
                  )}
                  {' · '}
                  {repo.containers.length > 0 ? (
                    <>
                      Linked to{' '}
                      {repo.containers.map((name, i) => (
                        <span key={name}>
                          {i > 0 && ', '}
                          <Link className="vp-mono" to={`/containers/${encodeURIComponent(name)}`}>
                            {name}
                          </Link>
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
                variant="ghost"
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
                variant="ghost"
                disabled={busy !== null}
                loading={busy === `remove-${repo.id}`}
                aria-label={`Remove ${repo.owner}/${repo.name}`}
                onClick={() => setRemoving({ kind: 'repo', id: repo.id, name: `${repo.owner}/${repo.name}` })}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form className="settings-repo-add" onSubmit={(e) => void add(e)} noValidate>
        {listed !== null &&
          (typing ? (
            picker
          ) : (
            <div className="settings-repo-row">
              {picker}
              {addButton}
            </div>
          ))}
        {typing && (
          <div className="settings-repo-row">
            <Input
              label={listed === null ? 'Add a repository' : 'Repository name'}
              mono
              autoComplete="off"
              autoCapitalize="none"
              spellCheck={false}
              placeholder="owner/name"
              value={adding}
              onChange={(e) => setAdding(e.target.value)}
              hint="owner/name, or its github.com address. It is added at once, after GitHub confirms it can be read."
            />
            {addButton}
          </div>
        )}
      </form>
      {failure && <Alert tone="danger" title={failure} />}
      <ConfirmDialog
        open={removing !== null}
        title={removing?.kind === 'repo' ? `Remove ${removing.name}?` : 'Remove the GitHub token?'}
        confirmLabel={removing?.kind === 'repo' ? `Remove ${removing.name}` : 'Remove GitHub token'}
        tone="danger"
        busy={busy !== null}
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          const what = removing
          setRemoving(null)
          if (what?.kind === 'token')
            void act('token', () => request<GitHubState>('/github/token', { method: 'PUT', body: { token: null } }))
          else if (what?.kind === 'repo')
            void act(`remove-${what.id}`, () => request<void>(`/github/repos/${what.id}`, { method: 'DELETE' }))
        }}
      >
        {removing?.kind === 'repo'
          ? 'The agent can no longer read its releases, issues, pull requests or code, and containers matched to it lose the link. You can add it again.'
          : 'Only public repositories can be read without it, at 60 requests an hour, and the list of your repositories goes. The token can\u2019t be shown again.'}
      </ConfirmDialog>
    </div>
  )
}
