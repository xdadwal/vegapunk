import { RefreshCw } from 'lucide-react'
import { useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Ref } from 'react'
import { useLocation, useNavigate, useSearchParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Icon } from '../components/Icon'
import { AiProviderForm } from '../components/AiProviderForm'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { Input } from '../components/Input'
import { PageHeader } from '../components/PageHeader'
import type { SectionHandle } from '../components/section'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import { Tabs } from '../components/Tabs'
import { UsageSummary } from '../components/UsageSummary'
import { useDisplay } from '../display-context'
import { formatClock, halfHours, zoneLabel, errorText } from '../format'
import { LEVELS, levelLabel } from '../permissions'
import type { AgentSettings, AiSettings, CheckSettings, PermissionLevel } from '../types'
import { usePolling } from '../usePolling'
import './overview.css'
import './profile.css'
import { GitHubSection } from './SettingsGitHub'
import { LimitsSection } from './SettingsLimits'
import { PromptsSection } from './SettingsPrompts'

type SectionProps = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

function ChecksSection({ ref, onDirty }: SectionProps) {
  const { request } = useAuth()
  const [saved, setSaved] = useState<CheckSettings | null>(null)
  const [enabled, setEnabled] = useState(true)
  const [time, setTime] = useState('0:0') // "hour:minute" in UTC
  const [watch, setWatch] = useState(true)
  const [savedLevel, setSavedLevel] = useState<PermissionLevel | null>(null)
  const [identity, setIdentity] = useState<Pick<AgentSettings, 'host_identity' | 'host_reason' | 'host_root_only'>>({})
  const [level, setLevel] = useState<PermissionLevel>('ask_first')
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    Promise.all([request<CheckSettings>('/settings/checks'), request<AgentSettings>('/settings/agent')]).then(
      ([loaded, agent]) => {
        if (!current) return
        setSaved(loaded)
        setEnabled(loaded.enabled)
        setTime(`${loaded.hour}:${loaded.minute ?? 0}`)
        setWatch(loaded.watch_enabled)
        setSavedLevel(agent.permission_level)
        setLevel(agent.permission_level)
        setIdentity({
          host_identity: agent.host_identity,
          host_reason: agent.host_reason,
          host_root_only: agent.host_root_only,
        })
        setLoadFailed(false)
      },
      () => current && setLoadFailed(true),
    )
    return () => {
      current = false
    }
  }, [request, attempt])

  const checksDirty =
    saved !== null &&
    (enabled !== saved.enabled || watch !== saved.watch_enabled || time !== `${saved.hour}:${saved.minute ?? 0}`)
  const levelDirty = savedLevel !== null && level !== savedLevel
  const dirty = checksDirty || levelDirty
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    setFailure(null)
    const [hour, minute] = time.split(':').map(Number)
    try {
      if (checksDirty) {
        setSaved(
          await request<CheckSettings>('/settings/checks', {
            method: 'PUT',
            body: { enabled, hour, minute, watch_enabled: watch },
          }),
        )
      }
      if (levelDirty) {
        const agent = await request<AgentSettings>('/settings/agent', {
          method: 'PUT',
          body: { permission_level: level },
        })
        setSavedLevel(agent.permission_level)
      }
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
    if (savedLevel) setLevel(savedLevel)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  if (!saved) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the check settings"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={3} label="Loading the check settings" />
    )
  }

  return (
    <div className="profile-form">
      <Switch
        label="Run a check every day"
        checked={enabled}
        onChange={setEnabled}
        hint="Once a day the agent reviews every container and the host, and reports what it finds. One request to your AI provider a day."
      />
      <Select
        label="Time of day"
        options={halfHours().map((slot) => ({ value: `${slot.hour}:${slot.minute}`, label: slot.label }))}
        value={time}
        disabled={!enabled}
        onChange={(e) => setTime(e.target.value)}
        hint={`In ${zoneLabel()}, the time zone chosen under General.`}
      />
      <Switch
        label="Investigation"
        checked={watch}
        onChange={setWatch}
        hint="When a container crashes, stops being healthy, keeps restarting or is killed for memory, or CPU, memory or storage stays high, the agent investigates and fills in the finding. By default at most 100 investigations a day, and one every 6 hours for the same container or the host (Limits tab). Off, findings are still raised, without a diagnosis."
      />
      <Select
        label="Agent permission level"
        options={LEVELS.map((l) => ({ value: l.value, label: l.label }))}
        value={level}
        onChange={(e) => setLevel(e.target.value as PermissionLevel)}
        hint={`${levelLabel(level)}: ${LEVELS.find((l) => l.value === level)?.hint ?? ''}`}
      />
      <HostIdentityLine {...identity} />
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}

/** Who host commands run as, or why they can't run; nothing while that isn't known yet. */
function HostIdentityLine({
  host_identity: who,
  host_reason: reason,
  host_root_only: rootOnly,
}: Pick<AgentSettings, 'host_identity' | 'host_reason' | 'host_root_only'>) {
  if (rootOnly) {
    return (
      <p className="vp-hint">
        Host commands can&apos;t run as the user: {rootOnly}. Root commands still run after you approve them.
      </p>
    )
  }
  if (who) {
    return (
      <p className="vp-hint">
        Host commands run as <span className="vp-mono">{who.user}</span> (uid {who.uid}, gid {who.gid})
        {who.home && (
          <>
            , home <span className="vp-mono">{who.home}</span>
          </>
        )}
        .
      </p>
    )
  }
  return reason ? <p className="vp-hint">Host commands can&apos;t run: {reason}</p> : null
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
  const [search, setSearch] = useState('')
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
    setSearch('')
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  // About 400 zones: the search narrows the list, which always keeps the host's and the chosen one.
  const needle = search.trim().toLowerCase().replace(/\s+/g, '_')
  const all = knownZones()
  const zones = all.filter((z) => !needle || z.toLowerCase().includes(needle))
  const options = [
    { value: '', label: host ? `The host's time zone (${host})` : "The host's time zone (not known, so UTC)" },
    ...[...new Set(chosen ? [chosen, ...zones] : zones)].map((z) => ({ value: z, label: z })),
  ]
  return (
    <div className="profile-form">
      <Input
        label="Find a time zone"
        type="search"
        autoComplete="off"
        spellCheck={false}
        value={search}
        disabled={!settings}
        onChange={(e) => setSearch(e.target.value)}
        hint={`Type part of a city or region, such as Kolkata or New York, to shorten the list below: ${zones.length} of ${all.length} shown.`}
      />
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
  { id: 'github', label: 'GitHub' },
  { id: 'general', label: 'General' },
  { id: 'limits', label: 'Limits' },
  { id: 'prompts', label: 'Prompts' },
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
        <Skeleton variant="text" lines={6} label="Loading settings" />
      ) : data ? (
        <SettingsBody data={data} reload={() => void reload()} />
      ) : (
        <EmptyState
          kind="error"
          title="Couldn't load settings"
          action={
            <Button onClick={() => void reload()}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {errorText(error?.detail, 'Your saved settings are not affected.')}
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
  const [dirty, setDirty] = useState<Record<TabId, boolean>>({
    ai: false,
    checks: false,
    github: false,
    general: false,
    limits: false,
    prompts: false,
  })
  const [saving, setSaving] = useState(false)
  // Saving a new time zone redraws the page in it; "Saved." comes back through the address's state.
  const [outcome, setOutcome] = useState<Outcome | null>(
    (location.state as { saved?: boolean } | null)?.saved ? { tone: 'success', text: 'Saved.' } : null,
  )
  const ai = useRef<SectionHandle>(null)
  const checks = useRef<SectionHandle>(null)
  const github = useRef<SectionHandle>(null)
  const general = useRef<SectionHandle>(null)
  const limits = useRef<SectionHandle>(null)
  const prompts = useRef<SectionHandle>(null)
  const sections = { ai, checks, github, general, limits, prompts }

  const mark = useCallback((id: TabId, value: boolean) => {
    setDirty((current) => (current[id] === value ? current : { ...current, [id]: value }))
    if (value) setOutcome(null)
  }, [])
  const markAi = useCallback((value: boolean) => mark('ai', value), [mark])
  const markChecks = useCallback((value: boolean) => mark('checks', value), [mark])
  const markGitHub = useCallback((value: boolean) => mark('github', value), [mark])
  const markGeneral = useCallback((value: boolean) => mark('general', value), [mark])
  const markLimits = useCallback((value: boolean) => mark('limits', value), [mark])
  const markPrompts = useCallback((value: boolean) => mark('prompts', value), [mark])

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
        <Alert tone="info" title="No AI provider connected">
          The agent chat is paused until you connect a provider.
        </Alert>
      )}
      {data.configured && data.active === false && (
        <Alert tone="info" title="The agent is switched off">
          Chat, the daily check and investigations are paused, and nothing is sent to your AI provider. Its settings are
          kept. Turn on “Enabled” and save to resume.
        </Alert>
      )}
      {data.key_rejected_at && (
        <Alert tone="danger" title="Your AI provider rejected the API key">
          The agent chat has been paused since {formatClock(data.key_rejected_at)}. Monitoring keeps working. Save a
          working key to resume.
        </Alert>
      )}
      {data.key_unreadable && (
        <Alert tone="warning" title="The saved API key can't be read">
          Enter it again.
        </Alert>
      )}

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
        {data.configured && <UsageSummary refreshKey={`${data.price_in ?? ''}:${data.price_out ?? ''}`} />}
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
        id="settings-panel-github"
        aria-labelledby="settings-tab-github"
        hidden={tab !== 'github'}
        className="vp-card profile-section"
      >
        <GitHubSection ref={github} onDirty={markGitHub} />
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
      <section
        role="tabpanel"
        id="settings-panel-limits"
        aria-labelledby="settings-tab-limits"
        hidden={tab !== 'limits'}
        className="vp-card profile-section"
      >
        <LimitsSection ref={limits} onDirty={markLimits} />
      </section>
      <section
        role="tabpanel"
        id="settings-panel-prompts"
        aria-labelledby="settings-tab-prompts"
        hidden={tab !== 'prompts'}
        className="vp-card profile-section"
      >
        <PromptsSection ref={prompts} onDirty={markPrompts} />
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
