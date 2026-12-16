import { RefreshCw } from 'lucide-react'
import { useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Ref } from 'react'
import { useLocation, useSearchParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Icon } from '../components/Icon'
import { AiProviderForm } from '../components/AiProviderForm'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { PageHeader } from '../components/PageHeader'
import type { SectionHandle } from '../components/section'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import { Tabs } from '../components/Tabs'
import { TabsSkeleton } from '../components/PageSkeleton'
import { useToast } from '../components/toast-context'
import { UsageSummary } from '../components/UsageSummary'
import { formatClock, halfHours, errorText } from '../format'
import { LEVELS, levelLabel } from '../permissions'
import type { AgentSettings, AiSettings, CheckSettings, PermissionLevel } from '../types'
import { usePolling } from '../usePolling'
import './overview.css'
import './profile.css'
import { AccessSection } from './SettingsAccess'
import { GitHubSection } from './SettingsGitHub'
import { TracingSection } from './SettingsTracing'
import { WebSection } from './SettingsWeb'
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
        hint="Once a day the agent reviews every container and the host, and reports what it finds. One agent run a day, which can make up to 60 requests to your AI provider (see the Limits tab)."
      />
      <Select
        label="Time of day"
        options={halfHours().map((slot) => ({ value: `${slot.hour}:${slot.minute}`, label: slot.label }))}
        value={time}
        disabled={!enabled}
        onChange={(e) => setTime(e.target.value)}
        hint="In UTC, like every time in Vegapunk."
      />
      <Switch
        label="Investigation"
        checked={watch}
        onChange={setWatch}
        hint="When a container crashes, stops being healthy, keeps restarting or is killed for memory, CPU, memory or storage stays high, or a host sensor runs hot, the agent investigates and fills in the finding. By default at most 100 investigations a day, and one every 6 hours for the same container or the host (Limits tab). Off, findings are still raised, without a diagnosis."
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

const TABS = [
  { id: 'ai', label: 'AI provider' },
  { id: 'checks', label: 'Checks' },
  { id: 'github', label: 'GitHub' },
  { id: 'web', label: 'Web search' },
  { id: 'tracing', label: 'Tracing' },
  { id: 'limits', label: 'Limits' },
  { id: 'prompts', label: 'Prompts' },
  { id: 'access', label: 'Access' },
] as const
type TabId = (typeof TABS)[number]['id']
type Outcome = { tone: 'danger'; text: string }

function list(names: string[]): string {
  return names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`
}

export default function Settings() {
  const { data, error, loading, reload } = usePolling<AiSettings>('/settings/ai', { intervalMs: 30_000 })
  // One frame and one heading whatever is inside, so the page does not jump as it loads.
  return (
    <div className="page-stack">
      <PageHeader
        title="Settings"
        description="The agent's AI provider, checks, GitHub, web search, tracing, limits and prompts, and access for other agents."
      />
      {loading ? (
        // Shaped like the page: the tab bar over a card of fields.
        <div className="settings-body" aria-busy="true">
          <div aria-hidden="true">
            <TabsSkeleton count={TABS.length} width={64} />
          </div>
          <div className="vp-card profile-section">
            <Skeleton variant="text" lines={6} label="Loading settings" />
          </div>
        </div>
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
  const asked = params.get('tab')
  const tab: TabId = TABS.some((t) => t.id === asked) ? (asked as TabId) : 'ai'
  const [dirty, setDirty] = useState<Record<TabId, boolean>>({
    ai: false,
    checks: false,
    github: false,
    web: false,
    tracing: false,
    limits: false,
    prompts: false,
    access: false,
  })
  const toast = useToast()
  const [saving, setSaving] = useState(false)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const ai = useRef<SectionHandle>(null)
  const checks = useRef<SectionHandle>(null)
  const github = useRef<SectionHandle>(null)
  const web = useRef<SectionHandle>(null)
  const tracing = useRef<SectionHandle>(null)
  const limits = useRef<SectionHandle>(null)
  const prompts = useRef<SectionHandle>(null)
  const access = useRef<SectionHandle>(null)
  const sections = { ai, checks, github, web, tracing, limits, prompts, access }

  const mark = useCallback((id: TabId, value: boolean) => {
    setDirty((current) => (current[id] === value ? current : { ...current, [id]: value }))
    if (value) setOutcome(null)
  }, [])
  const markAi = useCallback((value: boolean) => mark('ai', value), [mark])
  const markChecks = useCallback((value: boolean) => mark('checks', value), [mark])
  const markGitHub = useCallback((value: boolean) => mark('github', value), [mark])
  const markWeb = useCallback((value: boolean) => mark('web', value), [mark])
  const markTracing = useCallback((value: boolean) => mark('tracing', value), [mark])
  const markLimits = useCallback((value: boolean) => mark('limits', value), [mark])
  const markPrompts = useCallback((value: boolean) => mark('prompts', value), [mark])
  const markAccess = useCallback((value: boolean) => mark('access', value), [mark])

  const changed = TABS.filter((t) => dirty[t.id])

  // Closing or reloading the browser tab with unsaved changes asks first.
  const unsaved = changed.length > 0
  useEffect(() => {
    if (!unsaved) return
    const ask = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', ask)
    return () => window.removeEventListener('beforeunload', ask)
  }, [unsaved])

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
    toast.show({ tone: 'success', title: 'Settings saved' })
  }

  function resetAll() {
    for (const t of changed) sections[t.id].current?.reset()
    setOutcome(null)
  }

  return (
    <div className="settings-body">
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
        {data.configured && (
          <UsageSummary
            refreshKey={[data.price_in, data.price_cached, data.price_out, data.currency].map((v) => v ?? '').join(':')}
          />
        )}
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
        id="settings-panel-web"
        aria-labelledby="settings-tab-web"
        hidden={tab !== 'web'}
        className="vp-card profile-section"
      >
        <WebSection ref={web} onDirty={markWeb} />
      </section>
      <section
        role="tabpanel"
        id="settings-panel-tracing"
        aria-labelledby="settings-tab-tracing"
        hidden={tab !== 'tracing'}
        className="vp-card profile-section"
      >
        <TracingSection ref={tracing} onDirty={markTracing} />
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
      <section
        role="tabpanel"
        id="settings-panel-access"
        aria-labelledby="settings-tab-access"
        hidden={tab !== 'access'}
        className="vp-card profile-section"
      >
        {/* Tokens are made and revoked by their own buttons: nothing here waits for Save. */}
        <AccessSection ref={access} onDirty={markAccess} active={tab === 'access'} />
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
    </div>
  )
}
