import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import type { Admin } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { Input } from '../components/Input'
import { passwordRules } from '../components/passwordRules'
import { PageHeader } from '../components/PageHeader'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import { useToast } from '../components/toast-context'
import { formatDayTime, zoneLabel } from '../format'
import { usePolling } from '../usePolling'
import './profile.css'

const USERNAME = /^[a-z0-9_-]{1,32}$/
const MIN_PASSWORD = 10

/** This sign-in's end, the other sign-ins still open, and the sign-in limits (seconds). */
type Sessions = {
  expires_at: string | null
  others: number
  session_lifetime: number
  max_failures: number
  lockout: number
}

function asApiError(error: unknown): ApiError {
  return error instanceof ApiError ? error : new ApiError(0, "Couldn't reach the server.")
}

/** "30 days", "12 hours", "15 minutes": a whole number of the largest unit that fits. */
function durationWords(seconds: number): string {
  const units: [number, string][] = [
    [86_400, 'day'],
    [3_600, 'hour'],
    [60, 'minute'],
  ]
  for (const [size, word] of units) {
    if (seconds >= size && seconds % size === 0) {
      const n = seconds / size
      return `${n} ${word}${n === 1 ? '' : 's'}`
    }
  }
  return `${seconds} seconds`
}

function when(iso: string): string {
  return `${formatDayTime(iso)} ${zoneLabel()}`
}

function nameError(value: string): string | undefined {
  const length = [...value.trim()].length
  return length >= 1 && length <= 64 ? undefined : 'Enter a name of 1 to 64 characters.'
}

function usernameError(value: string): string | undefined {
  return USERNAME.test(value) ? undefined : 'Use 1 to 32 lowercase letters, numbers, dashes or underscores.'
}

function DetailsForm({ admin }: { admin: Admin }) {
  const { request, setAdmin } = useAuth()
  const toast = useToast()
  const [displayName, setDisplayName] = useState(admin.display_name)
  const [username, setUsername] = useState(admin.username)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<ApiError | null>(null)
  const [errors, setErrors] = useState<{ displayName?: string; username?: string }>({})
  const edited = displayName !== admin.display_name || username !== admin.username

  function reset() {
    setDisplayName(admin.display_name)
    setUsername(admin.username)
    setErrors({})
    setFailure(null)
  }

  async function submit(event: FormEvent) {
    event.preventDefault()
    const found = { displayName: nameError(displayName), username: usernameError(username) }
    setErrors(found)
    setFailure(null)
    if (found.displayName || found.username) return

    setBusy(true)
    try {
      const saved = await request<Admin>('/me', {
        method: 'PATCH',
        body: { display_name: displayName.trim(), username },
      })
      setAdmin(saved)
      setDisplayName(saved.display_name)
      setUsername(saved.username)
      toast.show({
        tone: 'success',
        title: 'Details saved',
        description: saved.username !== admin.username ? `Sign in as ${saved.username} from now on.` : undefined,
      })
    } catch (error) {
      setFailure(asApiError(error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="vp-card profile-section" aria-labelledby="details-h">
      <h2 id="details-h">Details{edited && <span className="profile-edited"> · edited</span>}</h2>
      <form className="profile-form" onSubmit={submit} noValidate>
        {failure && <Alert tone="danger" title={failure.detail} />}
        <Input
          label="Display name"
          name="display-name"
          autoComplete="nickname"
          value={displayName}
          onChange={(e) => setDisplayName(e.target.value)}
          onBlur={() => setErrors((e) => ({ ...e, displayName: nameError(displayName) }))}
          hint="Shown in the sidebar and the account menu."
          error={errors.displayName}
        />
        <Input
          label="Username"
          name="username"
          mono
          autoComplete="username"
          autoCapitalize="none"
          spellCheck={false}
          value={username}
          onChange={(e) => setUsername(e.target.value)}
          onBlur={() => setErrors((e) => ({ ...e, username: usernameError(username) }))}
          hint="You sign in with this. A new one applies from your next sign-in; you stay signed in."
          error={errors.username}
        />
        <div className="profile-actions">
          <Button type="button" variant="ghost" disabled={!edited || busy} onClick={reset}>
            Reset
          </Button>
          <Button type="submit" variant="primary" loading={busy} disabled={!edited}>
            Save details
          </Button>
        </div>
      </form>
    </section>
  )
}

function PasswordForm({ username }: { username: string }) {
  const { request, setAdmin } = useAuth()
  const toast = useToast()
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [shown, setShown] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<ApiError | null>(null)
  const [errors, setErrors] = useState<{ current?: string; next?: string; confirm?: string }>({})

  const nextError = (value: string) =>
    [...value].length >= MIN_PASSWORD ? undefined : `Use at least ${MIN_PASSWORD} characters.`
  const confirmError = (value: string) => (value === next ? undefined : "The two passwords don't match.")

  async function submit(event: FormEvent) {
    event.preventDefault()
    const found = {
      current: current ? undefined : 'Enter your current password.',
      next: nextError(next),
      confirm: confirmError(confirm),
    }
    setFailure(null)
    setErrors(found)
    if (found.current || found.next || found.confirm) return
    // Password fields again before sending, so a password manager sees what to save.
    setShown(false)

    setBusy(true)
    try {
      await request('/me/password', { method: 'POST', body: { current_password: current, new_password: next } })
      setCurrent('')
      setNext('')
      setConfirm('')
      setShown(false)
      toast.show({
        tone: 'success',
        title: 'Password changed',
        description: 'You stay signed in here; every other sign-in was signed out.',
      })
      // For "Last changed".
      request<Admin>('/me').then(setAdmin, () => {})
    } catch (error) {
      const failed = asApiError(error)
      if (failed.status === 400) setErrors({ current: failed.detail })
      else setFailure(failed)
    } finally {
      setBusy(false)
    }
  }

  const type = shown ? 'text' : 'password'
  return (
    <section className="vp-card profile-section" aria-labelledby="password-h">
      <h2 id="password-h">Password</h2>
      <form className="profile-form" onSubmit={submit} noValidate>
        {/* The account this password belongs to, for password managers (not shown). */}
        <input hidden type="text" name="username" autoComplete="username" value={username} readOnly />
        {failure && <Alert tone="danger" title={failure.detail} />}
        <Input
          label="Current password"
          name="current-password"
          type={type}
          autoComplete="current-password"
          value={current}
          onChange={(e) => setCurrent(e.target.value)}
          hint="To confirm it's you."
          error={errors.current}
        />
        <Input
          label="New password"
          name="new-password"
          type={type}
          autoComplete="new-password"
          minLength={MIN_PASSWORD}
          {...passwordRules(MIN_PASSWORD)}
          value={next}
          onChange={(e) => setNext(e.target.value)}
          onBlur={() => next && setErrors((e) => ({ ...e, next: nextError(next) }))}
          hint={`At least ${MIN_PASSWORD} characters. Every other sign-in is signed out; you stay signed in here.`}
          error={errors.next}
        />
        <Input
          label="Confirm new password"
          name="confirm-password"
          type={type}
          autoComplete="new-password"
          minLength={MIN_PASSWORD}
          {...passwordRules(MIN_PASSWORD)}
          value={confirm}
          onChange={(e) => setConfirm(e.target.value)}
          onBlur={() => confirm && setErrors((e) => ({ ...e, confirm: confirmError(confirm) }))}
          error={errors.confirm}
        />
        <Switch label="Show passwords" checked={shown} onChange={setShown} />
        <Button type="submit" variant="primary" loading={busy}>
          Change password
        </Button>
        <p className="profile-note">
          Forgot it? On the host, run{' '}
          <code className="vp-mono">docker exec -it vegapunk python -m vegapunk reset-password</code>. It signs everyone
          out.
        </p>
      </form>
    </section>
  )
}

function SessionsCard({ admin }: { admin: Admin }) {
  const { request } = useAuth()
  const toast = useToast()
  const sessions = usePolling<Sessions>('/me/sessions', { intervalMs: 60_000 })
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  // A password change signs every other browser out: read the count again once it has.
  const changed = admin.password_changed_at
  const { reload } = sessions
  useEffect(() => {
    if (changed) void reload()
  }, [changed, reload])

  async function signOutOthers() {
    setBusy(true)
    setFailure(null)
    try {
      await request('/me/sessions/sign-out-others', { method: 'POST' })
      toast.show({ tone: 'success', title: 'Other sign-ins signed out', description: 'You stay signed in here.' })
      void sessions.reload()
    } catch (error) {
      setFailure(asApiError(error).detail)
    } finally {
      setBusy(false)
      setAsking(false)
    }
  }

  const data = sessions.data
  const others = data?.others ?? 0
  return (
    <section className="vp-card profile-section" aria-labelledby="sessions-h">
      <h2 id="sessions-h">Sign-in and sessions</h2>
      {failure && <Alert tone="danger" title={failure} />}
      {!data && sessions.loading ? (
        <Skeleton variant="text" lines={4} label="Loading sign-in details" />
      ) : !data ? (
        <Alert tone="warning" title="Couldn't load sign-in details">
          {sessions.error?.detail ?? "Couldn't reach the server."}
        </Alert>
      ) : (
        <>
          <dl className="profile-facts">
            <dt>Account created</dt>
            <dd>{when(admin.created_at)}</dd>
            <dt>Password last changed</dt>
            <dd>{admin.password_changed_at ? when(admin.password_changed_at) : 'Not since the account was created'}</dd>
            <dt>This sign-in ends</dt>
            <dd>{data.expires_at ? when(data.expires_at) : '—'}</dd>
            <dt>Other sign-ins</dt>
            <dd>{others === 0 ? 'None' : others === 1 ? '1 other browser' : `${others} other browsers`}</dd>
          </dl>
          <p className="profile-note">
            A sign-in lasts {durationWords(data.session_lifetime)} (
            <Link to="/settings?tab=limits&open=sign_in">change it in Settings, Limits</Link>). After{' '}
            {data.max_failures} wrong passwords in a row, sign-in pauses for {durationWords(data.lockout)}.
          </p>
          <Button className="profile-start" disabled={others === 0} onClick={() => setAsking(true)}>
            Sign out other sign-ins
          </Button>
        </>
      )}
      <ConfirmDialog
        open={asking}
        title="Sign out other sign-ins?"
        confirmLabel="Sign out other sign-ins"
        tone="danger"
        busy={busy}
        onCancel={() => setAsking(false)}
        onConfirm={() => void signOutOthers()}
      >
        Every browser signed in to this account, except this one, is signed out and must sign in again.
      </ConfirmDialog>
    </section>
  )
}

export default function Profile() {
  const { state } = useAuth()
  if (state.status !== 'signed-in') return null
  return (
    <>
      <PageHeader title="Profile" description="Your account: your name, how you sign in, and your password." />
      <div className="profile profile-columns">
        <div className="profile-column">
          <DetailsForm admin={state.admin} />
          <PasswordForm username={state.admin.username} />
        </div>
        <div className="profile-column">
          <SessionsCard admin={state.admin} />
        </div>
      </div>
    </>
  )
}
