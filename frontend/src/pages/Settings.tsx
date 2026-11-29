import { CircleAlert } from 'lucide-react'
import { useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Ref } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { AiProviderForm } from '../components/AiProviderForm'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { PageHeader } from '../components/PageHeader'
import type { SectionHandle } from '../components/section'
import { Select } from '../components/Select'
import { Spinner } from '../components/Spinner'
import { Switch } from '../components/Switch'
import { Tabs } from '../components/Tabs'
import { useDisplay } from '../display-context'
import { formatClock, halfHours, zoneLabel } from '../format'
import type { AiSettings, CheckSettings } from '../types'
import { usePolling } from '../usePolling'
import './overview.css'
import './profile.css'

const CONFIRM_FOR_MS = 5_000

function TurnOff({ onDone }: { onDone: () => void }) {
  const { request } = useAuth()
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  // The confirmation lapses on its own, so a stray click later does not turn AI off.
  useEffect(() => {
    if (!confirming) return
    const timer = setTimeout(() => setConfirming(false), CONFIRM_FOR_MS)
    return () => clearTimeout(timer)
  }, [confirming])

  async function turnOff() {
    if (!confirming) return setConfirming(true)
    setBusy(true)
    try {
      await request('/settings/ai', { method: 'DELETE' })
      onDone()
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
      setConfirming(false)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="profile-form">
      {failure && <Alert tone="danger" title={failure} />}
      <Button variant={confirming ? 'danger' : 'secondary'} loading={busy} onClick={() => void turnOff()}>
        {confirming ? 'Confirm: turn off AI' : 'Turn off AI'}
      </Button>
    </div>
  )
}

type SectionProps = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

function ChecksSection({ ref, onDirty }: SectionProps) {
  const { request } = useAuth()
  const [saved, setSaved] = useState<CheckSettings | null>(null)
  const [enabled, setEnabled] = useState(true)
  const [time, setTime] = useState('0:0') // "hour:minute" in UTC
  const [watch, setWatch] = useState(true)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    request<CheckSettings>('/settings/checks').then(
      (loaded) => {
        if (!current) return
        setSaved(loaded)
        setEnabled(loaded.enabled)
        setTime(`${loaded.hour}:${loaded.minute ?? 0}`)
        setWatch(loaded.watch_enabled)
        setLoadFailed(false)
      },
      () => current && setLoadFailed(true),
    )
    return () => {
      current = false
    }
  }, [request, attempt])

  const dirty =
    saved !== null &&
    (enabled !== saved.enabled || watch !== saved.watch_enabled || time !== `${saved.hour}:${saved.minute ?? 0}`)
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    setFailure(null)
    const [hour, minute] = time.split(':').map(Number)
    try {
      setSaved(
        await request<CheckSettings>('/settings/checks', {
          method: 'PUT',
          body: { enabled, hour, minute, watch_enabled: watch },
        }),
      )
      return true
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't save the check settings.")
      return false
    }
  }
  function reset() {
    if (!saved) return
    setEnabled(saved.enabled)
    setTime(`${saved.hour}:${saved.minute ?? 0}`)
    setWatch(saved.watch_enabled)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  if (!saved) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert tone="warning" title="Couldn't load the check settings." />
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
      <p className="page-note">
        A daily check asks your AI provider to review every container and the host. The background watch uses simple
        rules to notice a restart loop, a memory kill, sustained high use or filling storage, and only then asks your AI
        provider, at most 20 times a day.
      </p>
      <Switch label="Run a check every day" checked={enabled} onChange={setEnabled} />
      <Select
        label="Time of day"
        options={halfHours().map((slot) => ({ value: `${slot.hour}:${slot.minute}`, label: slot.label }))}
        value={time}
        disabled={!enabled}
        onChange={(e) => setTime(e.target.value)}
        hint={`In ${zoneLabel()}, the time zone chosen under General.`}
      />
      <Switch label="Watch for problems in the background" checked={watch} onChange={setWatch} />
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}

/** Every IANA zone the browser knows, with UTC first. */
function knownZones(): string[] {
  const listed = typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : []
  return ['UTC', ...listed.filter((z) => z !== 'UTC')]
}

function GeneralSection({ ref, onDirty }: SectionProps) {
  const { request } = useAuth()
  const { settings, reload } = useDisplay()
  const saved = settings?.timezone ?? ''
  const [choice, setChoice] = useState<string | null>(null) // null until something is picked
  const [failure, setFailure] = useState<string | null>(null)
  const chosen = choice ?? saved
  const host = settings?.host_timezone ?? null

  const dirty = chosen !== saved
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    setFailure(null)
    try {
      await request('/settings/display', { method: 'PUT', body: { timezone: chosen || null } })
      reload()
      return true
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't save the time zone.")
      return false
    }
  }
  function reset() {
    setChoice(null)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  const zones = knownZones()
  const options = [
    { value: '', label: host ? `The host's time zone (${host})` : "The host's time zone (not known, so UTC)" },
    ...[...new Set(chosen ? [chosen, ...zones] : zones)].map((z) => ({ value: z, label: z })),
  ]
  return (
    <div className="profile-form">
      <Select
        label="Time zone"
        options={options}
        value={chosen}
        disabled={!settings}
        onChange={(e) => setChoice(e.target.value)}
        hint={`Times on every screen are shown in this time zone, now ${zoneLabel()}. The agent's own answers still give times in UTC.`}
      />
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}

const TABS = [
  { id: 'ai', label: 'AI provider' },
  { id: 'checks', label: 'Checks' },
  { id: 'general', label: 'General' },
] as const
type TabId = (typeof TABS)[number]['id']
type Outcome = { tone: 'success' | 'danger'; text: string }

function list(names: string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}

export default function Settings() {
  const { data, error, loading, reload } = usePolling<AiSettings>('/settings/ai', { intervalMs: 30_000 })
  // One frame and one heading whatever is inside, so the page does not jump as it loads.
  return (
    <div className="page-stack">
      <PageHeader title="Settings" description="Server settings for this Vegapunk install" />
      {loading ? (
        <div role="status" className="page-note">
          <Spinner /> Loading…
        </div>
      ) : data ? (
        <SettingsBody data={data} reload={() => void reload()} />
      ) : (
        <EmptyState
          error
          icon={CircleAlert}
          title="Couldn't load settings"
          action={<Button onClick={() => void reload()}>Retry</Button>}
        >
          {error?.detail}
        </EmptyState>
      )}
    </div>
  )
}

/** The settings in tabs, with one Save for all of them. Every tab stays mounted, so a change made
 * in one is kept while another is looked at, and Save saves whatever was changed anywhere. */
function SettingsBody({ data, reload }: { data: AiSettings; reload: () => void }) {
  const [params, setParams] = useSearchParams()
  const location = useLocation()
  const navigate = useNavigate()
  const asked = params.get('tab')
  const tab: TabId = TABS.some((t) => t.id === asked) ? (asked as TabId) : 'ai'
  const [dirty, setDirty] = useState<Record<TabId, boolean>>({ ai: false, checks: false, general: false })
  const [saving, setSaving] = useState(false)
  // Saving a new time zone redraws the page in it; "Saved." comes back through the address's state.
  const [outcome, setOutcome] = useState<Outcome | null>(
    (location.state as { saved?: boolean } | null)?.saved ? { tone: 'success', text: 'Saved.' } : null,
  )
  const ai = useRef<SectionHandle>(null)
  const checks = useRef<SectionHandle>(null)
  const general = useRef<SectionHandle>(null)
  const sections = { ai, checks, general }

  const mark = useCallback((id: TabId, value: boolean) => {
    setDirty((current) => (current[id] === value ? current : { ...current, [id]: value }))
    if (value) setOutcome(null)
  }, [])
  const markAi = useCallback((value: boolean) => mark('ai', value), [mark])
  const markChecks = useCallback((value: boolean) => mark('checks', value), [mark])
  const markGeneral = useCallback((value: boolean) => mark('general', value), [mark])

  const changed = TABS.filter((t) => dirty[t.id])

  function show(id: TabId) {
    setParams(id === 'ai' ? {} : { tab: id }, { replace: true, state: location.state })
  }

  async function saveAll() {
    setSaving(true)
    setOutcome(null)
    const failed: TabId[] = []
    for (const t of changed) {
      const ok = await sections[t.id].current?.save()
      if (!ok) failed.push(t.id)
    }
    setSaving(false)
    if (failed.length > 0) {
      const names = TABS.filter((t) => failed.includes(t.id)).map((t) => t.label)
      setOutcome({ tone: 'danger', text: `Couldn't save ${list(names)}.` })
      show(failed[0])
      return
    }
    setOutcome({ tone: 'success', text: 'Saved.' })
    void navigate(`${location.pathname}${location.search}`, { replace: true, state: { saved: true } })
  }

  function resetAll() {
    for (const t of changed) sections[t.id].current?.reset()
    setOutcome(null)
  }

  return (
    <>
      {!data.configured && (
        <Alert tone="info" title="AI is off">
          The agent chat is paused until you connect a provider.
        </Alert>
      )}
      {data.key_rejected_at && (
        <Alert tone="danger" title="Your AI provider rejected the API key">
          The agent chat has been paused since {formatClock(data.key_rejected_at)}. Monitoring keeps working. Save a
          working key to resume.
        </Alert>
      )}
      {data.key_unreadable && <Alert tone="warning" title="The saved API key can't be read. Enter it again." />}

      <Tabs
        label="Settings"
        idBase="settings"
        tabs={TABS.map((t) => ({ ...t, note: dirty[t.id] ? 'edited' : undefined }))}
        value={tab}
        onChange={show}
      />

      <section
        role="tabpanel"
        id="settings-panel-ai"
        aria-labelledby="settings-tab-ai"
        hidden={tab !== 'ai'}
        className="vp-card profile-section"
      >
        {/* Remount when AI is turned on or off, so the fields start from what is now saved. */}
        <AiProviderForm
          key={String(data.configured)}
          embedded
          ref={ai}
          onDirty={markAi}
          initial={data}
          onSaved={reload}
        />
        {data.configured && <TurnOff onDone={reload} />}
      </section>
      <section
        role="tabpanel"
        id="settings-panel-checks"
        aria-labelledby="settings-tab-checks"
        hidden={tab !== 'checks'}
        className="vp-card profile-section"
      >
        <ChecksSection ref={checks} onDirty={markChecks} />
      </section>
      <section
        role="tabpanel"
        id="settings-panel-general"
        aria-labelledby="settings-tab-general"
        hidden={tab !== 'general'}
        className="vp-card profile-section"
      >
        <GeneralSection ref={general} onDirty={markGeneral} />
      </section>

      <div className="settings-save">
        {outcome && <Alert tone={outcome.tone} title={outcome.text} />}
        <div className="settings-save-row">
          <span className="page-note" role="status">
            {changed.length > 0 ? `Unsaved changes in ${list(changed.map((t) => t.label))}.` : 'Nothing to save.'}
          </span>
          <div className="settings-save-actions">
            <Button disabled={changed.length === 0 || saving} onClick={resetAll}>
              Reset
            </Button>
            <Button variant="primary" loading={saving} disabled={changed.length === 0} onClick={() => void saveAll()}>
              Save
            </Button>
          </div>
        </div>
      </div>
    </>
  )
}
