import { Copy, RefreshCw } from 'lucide-react'
import { useEffect, useId, useImperativeHandle, useRef, useState } from 'react'
import type { FormEvent, Ref } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { Dialog } from '../components/Dialog'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { Input } from '../components/Input'
import type { SectionHandle } from '../components/section'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { useToast } from '../components/toast-context'
import { formatClock } from '../format'
import type { AccessCreated, AccessState, AccessToken } from '../types'
import './access.css'

type Props = {
  ref: Ref<SectionHandle>
  onDirty: (dirty: boolean) => void
  /** Whether the tab is showing: the tokens and recent use are read again each time it is shown. */
  active: boolean
}

const EXPIRIES = [
  { value: '30d', label: '30 days' },
  { value: '90d', label: '90 days' },
  { value: 'none', label: 'No expiry' },
]
const MAX_NAME = 60
const PLACEHOLDER = 'vp_…'
const GUIDE = 'https://github.com/xdadwal/vegapunk/blob/main/docs/mcp.md'

function detail(error: unknown): string {
  return error instanceof ApiError ? error.detail : "Couldn't reach the server."
}

/** The command that adds Vegapunk to Claude Code, for this address and `token`. */
function claudeCommand(origin: string, token: string): string {
  return `claude mcp add --transport http vegapunk ${origin}/mcp --header "Authorization: Bearer ${token}"`
}

/** Copy `text`, from the clipboard API where the page may use it (HTTPS or localhost), else by
 * selecting `field` and asking the browser to copy. False when neither worked: the text is then
 * left selected for the person to copy. */
async function copyText(text: string, field: HTMLInputElement | null): Promise<boolean> {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text)
      return true
    }
  } catch {
    // fall through to selecting the text
  }
  if (!field) return false
  field.focus()
  field.select()
  try {
    return document.execCommand('copy')
  } catch {
    return false
  }
}

/** The Access tab: the tokens coding agents use to read Vegapunk over MCP. Making and revoking a
 * token are actions, each its own request, so this tab never has anything for the page's Save. */
export function AccessSection({ ref, onDirty, active }: Props) {
  const { request } = useAuth()
  const [state, setState] = useState<AccessState | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [creating, setCreating] = useState(false)
  const [revoking, setRevoking] = useState<AccessToken | null>(null)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)
  const [refreshing, setRefreshing] = useState(false)
  const commandField = useRef<HTMLInputElement>(null)
  const toast = useToast()
  const origin = window.location.origin

  // Read again each time the tab is shown (it stays mounted while hidden); the first read is below.
  const shownBefore = useRef(active)
  useEffect(() => {
    if (active && !shownBefore.current) setAttempt((n) => n + 1)
    shownBefore.current = active
  }, [active])

  useEffect(() => {
    let current = true
    request<AccessState>('/access').then(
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

  async function refresh() {
    setRefreshing(true)
    try {
      setState(await request<AccessState>('/access'))
    } catch (error) {
      toast.show({ tone: 'danger', title: "Couldn't refresh the access tokens", description: detail(error) })
    } finally {
      setRefreshing(false)
    }
  }

  useEffect(() => onDirty(false), [onDirty])
  useImperativeHandle(ref, () => ({ save: async () => true, reset: () => {} }))

  async function revoke(token: AccessToken) {
    setRevoking(null)
    setBusy(true)
    setFailure(null)
    try {
      await request<void>(`/access/tokens/${token.id}/revoke`, { method: 'POST' })
      setState(await request<AccessState>('/access'))
      toast.show({ tone: 'success', title: `Revoked ${token.name}` })
    } catch (error) {
      setFailure(detail(error))
    } finally {
      setBusy(false)
    }
  }

  if (!state) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the access tokens"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={4} label="Loading the access tokens" />
    )
  }

  const working = state.tokens.filter((t) => !t.expired).length
  const full = working >= state.max_tokens
  const command = claudeCommand(origin, PLACEHOLDER)

  return (
    <div className="profile-form">
      <p className="page-note">
        Coding agents such as Claude Code or Codex can read what Vegapunk knows over MCP at{' '}
        <span className="vp-mono">{origin}/mcp</span>: findings, agent runs, fixes, chats, the host and containers,
        settings and prompts. They can&apos;t change anything. Each agent needs a token.
      </p>

      {state.tokens.length === 0 ? (
        <EmptyState compact headingLevel={4} title="No access tokens">
          No agent can read Vegapunk yet.
        </EmptyState>
      ) : (
        <ul className="vp-list settings-repos" aria-label="Access tokens">
          {state.tokens.map((token) => (
            <li key={token.id} className="vp-service">
              <div className="vp-service-main">
                <div className="vp-service-name">{token.name}</div>
                <div className="vp-service-meta">
                  Read only · Created {formatClock(token.created_at)} ·{' '}
                  {token.expires_at === null
                    ? 'Never expires'
                    : `${token.expired ? 'Expired' : 'Expires'} ${formatClock(token.expires_at)}`}{' '}
                  · {token.last_used_at ? `Last used ${formatClock(token.last_used_at)}` : 'Never used'}
                </div>
              </div>
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                aria-label={`Revoke ${token.name}`}
                onClick={() => setRevoking(token)}
              >
                Revoke
              </Button>
            </li>
          ))}
        </ul>
      )}
      <div>
        <Button disabled={full || busy} onClick={() => setCreating(true)}>
          Create token
        </Button>
        {full && (
          <p className="vp-hint">{state.max_tokens} tokens work at once at most. Revoke one to create another.</p>
        )}
      </div>
      {failure && <Alert tone="danger" title={failure} />}

      <h3 className="settings-subhead">Connect Claude Code</h3>
      <div className="access-copy">
        <Input
          ref={commandField}
          label="Command"
          mono
          readOnly
          value={command}
          onFocus={(e) => e.target.select()}
          hint="Run it on the machine where Claude Code runs, with your token in place of vp_…. Use the address agents reach Vegapunk at, with HTTPS when it is reached from outside your home network."
        />
        <Button
          aria-label="Copy the command"
          onClick={() =>
            void copyText(command, commandField.current).then((ok) =>
              toast.show(
                ok ? { tone: 'success', title: 'Copied the command' } : { tone: 'info', title: 'Press ⌘C or Ctrl+C' },
              ),
            )
          }
        >
          <Icon icon={Copy} />
          Copy
        </Button>
      </div>
      <GuideLink />

      <div className="access-subhead">
        <h3 className="settings-subhead">Recent use</h3>
        <Button size="sm" variant="quiet" loading={refreshing} onClick={() => void refresh()}>
          <Icon icon={RefreshCw} />
          Refresh
        </Button>
      </div>
      {state.uses.length === 0 ? (
        <p className="page-note">No agent has read anything yet.</p>
      ) : (
        <ul className="access-uses" aria-label="Recent use">
          {state.uses.map((use, i) => (
            <li key={`${use.at}-${i}`}>
              <span className="vp-mono">{use.tool}</span> · {use.token_name} · {formatClock(use.at)}
            </li>
          ))}
        </ul>
      )}

      {creating && (
        <CreateTokenDialog origin={origin} onClose={() => setCreating(false)} onCreated={(next) => setState(next)} />
      )}
      <ConfirmDialog
        open={revoking !== null}
        title={`Revoke ${revoking?.name ?? ''}?`}
        confirmLabel={`Revoke ${revoking?.name ?? ''}`}
        tone="danger"
        busy={busy}
        onCancel={() => setRevoking(null)}
        onConfirm={() => revoking && void revoke(revoking)}
      >
        An agent using this token can no longer read Vegapunk. This can&apos;t be undone: make a new token to give it
        access again.
      </ConfirmDialog>
    </div>
  )
}

/** Making a token in a dialog: its name and expiry, then the token, shown this once. */
function CreateTokenDialog({
  origin,
  onClose,
  onCreated,
}: {
  origin: string
  onClose: () => void
  onCreated: (state: AccessState) => void
}) {
  const { request } = useAuth()
  const toast = useToast()
  const titleId = useId()
  const aboutId = useId()
  const nameField = useRef<HTMLInputElement>(null)
  const tokenField = useRef<HTMLInputElement>(null)
  const commandField = useRef<HTMLInputElement>(null)
  const [name, setName] = useState('')
  const [expires, setExpires] = useState('90d')
  const [nameError, setNameError] = useState<string | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [made, setMade] = useState<string | null>(null)

  useEffect(() => {
    if (made !== null) tokenField.current?.select()
  }, [made])

  function checkName(): boolean {
    const error = name.trim() === '' ? 'Give the token a name.' : null
    setNameError(error)
    return error === null
  }

  async function create(event: FormEvent) {
    event.preventDefault()
    if (!checkName()) {
      nameField.current?.focus()
      return
    }
    setSaving(true)
    setFailure(null)
    try {
      const reply = await request<AccessCreated>('/access/tokens', {
        method: 'POST',
        body: { name: name.trim(), expires },
      })
      setMade(reply.token)
      onCreated({ tokens: reply.tokens, uses: reply.uses, max_tokens: reply.max_tokens })
    } catch (error) {
      setFailure(detail(error))
    } finally {
      setSaving(false)
    }
  }

  async function copy(text: string, field: HTMLInputElement | null, what: string) {
    const ok = await copyText(text, field)
    toast.show(ok ? { tone: 'success', title: `Copied the ${what}` } : { tone: 'info', title: 'Press ⌘C or Ctrl+C' })
  }

  const command = made ? claudeCommand(origin, made) : ''

  // While the token shows, only Done closes the dialog: it can't be shown again.
  return (
    <Dialog
      className="access-dialog"
      labelledBy={titleId}
      onDismiss={made === null ? onClose : null}
      initialFocus={() => nameField.current}
    >
      {made === null ? (
        <form className="access-dialog-form" onSubmit={(e) => void create(e)} noValidate>
          <h2 id={titleId} className="vp-dialog-title">
            Create an access token
          </h2>
          <Input
            ref={nameField}
            label="Name"
            autoComplete="off"
            maxLength={MAX_NAME}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onBlur={() => name !== '' && checkName()}
            error={nameError ?? undefined}
            hint="To tell your tokens apart: the machine or agent that will use it. Up to 60 characters."
          />
          <Select
            label="Expires after"
            options={EXPIRIES}
            value={expires}
            onChange={(e) => setExpires(e.target.value)}
            hint="After that the token stops working and the agent needs a new one. No expiry: it works until you revoke it."
          />
          <p id={aboutId} className="vp-hint">
            It reads findings, agent runs, fixes, chats, the host, containers, settings and prompts; never the API key,
            the GitHub token or your password. It changes nothing.
          </p>
          {failure && <Alert tone="danger" title={failure} />}
          <div className="vp-dialog-actions">
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" loading={saving} aria-describedby={aboutId}>
              Create token
            </Button>
          </div>
        </form>
      ) : (
        <>
          <h2 id={titleId} className="vp-dialog-title">
            Copy your token
          </h2>
          <Alert tone="warning" title="It won't be shown again">
            Copy it now and keep it where your agent reads it. If it is lost, revoke it and create another.
          </Alert>
          <div className="access-copy">
            <Input ref={tokenField} label="Token" mono readOnly value={made} onFocus={(e) => e.target.select()} />
            <Button aria-label="Copy the token" onClick={() => void copy(made, tokenField.current, 'token')}>
              <Icon icon={Copy} />
              Copy
            </Button>
          </div>
          <div className="access-copy">
            <Input
              ref={commandField}
              label="Claude Code command"
              mono
              readOnly
              value={command}
              onFocus={(e) => e.target.select()}
              hint="Run it where Claude Code runs."
            />
            <Button aria-label="Copy the command" onClick={() => void copy(command, commandField.current, 'command')}>
              <Icon icon={Copy} />
              Copy
            </Button>
          </div>
          <GuideLink />
          <div className="vp-dialog-actions">
            <Button variant="primary" onClick={onClose}>
              Done
            </Button>
          </div>
        </>
      )}
    </Dialog>
  )
}

/** The user guide on GitHub: other agents, and keeping the token out of shell history. */
function GuideLink() {
  return (
    <p className="vp-hint">
      The command puts the token in your shell history.{' '}
      <a href={GUIDE} target="_blank" rel="noreferrer">
        The MCP guide
      </a>{' '}
      shows how to keep it out, and how to connect Codex and other agents.
    </p>
  )
}
