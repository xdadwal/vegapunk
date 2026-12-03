import { RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Icon } from '../components/Icon'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { EmptyState } from '../components/EmptyState'
import { PageHeader } from '../components/PageHeader'
import { Skeleton } from '../components/Skeleton'
import { Tabs } from '../components/Tabs'
import { Textarea } from '../components/Textarea'
import type { PromptItem, PromptPreview } from '../types'
import './profile.css'
import './prompts.css'

type Task = 'chat' | 'check' | 'propose' | 'fix' | 'title'

const TABS: { id: string; label: string; keys: string[]; task: Task | null }[] = [
  { id: 'about_host', label: 'This host', keys: ['about_host'], task: null },
  { id: 'chat', label: 'Chat', keys: ['chat'], task: 'chat' },
  {
    id: 'check',
    label: 'Checks',
    keys: ['check', 'check_request_daily', 'check_request_focus', 'check_answer'],
    task: 'check',
  },
  { id: 'propose', label: 'Fix proposals', keys: ['propose', 'propose_request', 'propose_answer'], task: 'propose' },
  { id: 'fix', label: 'Fix executor', keys: ['fix', 'fix_request'], task: 'fix' },
  { id: 'title', label: 'Titles', keys: ['title'], task: 'title' },
]

const LABELS: Record<string, string> = {
  about_host: 'About this host',
  chat: 'System prompt',
  check: 'System prompt',
  check_request_daily: 'Daily check request',
  check_request_focus: 'Request about one finding (`{subject}` is replaced by its name)',
  check_answer: 'Answer request',
  propose: 'System prompt',
  propose_request: 'Request',
  propose_answer: 'Answer request',
  fix: 'System prompt',
  fix_request: 'Fix request',
  title: 'Title prompt',
}

export default function Prompts() {
  const { request } = useAuth()
  const [data, setData] = useState<{ items: PromptItem[] } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const loading = data === null && error === null
  useEffect(() => {
    let current = true
    request<{ items: PromptItem[] }>('/prompts').then(
      (loaded) => current && setData(loaded),
      (e) => current && setError(e instanceof ApiError ? e.detail : "Couldn't reach the server."),
    )
    return () => {
      current = false
    }
  }, [request, attempt])
  return (
    <div className="page-stack">
      <PageHeader
        title="Prompts"
        description="What the agent is told for each job. Every field starts with Vegapunk's default; your changes are kept in the database."
      />
      <p className="vp-hint">
        To measure a prompt change, run the evals: see <span className="vp-mono">docs/evals.md</span>.
      </p>
      {loading ? (
        <Skeleton variant="block" height={240} label="Loading the prompts" />
      ) : data ? (
        <PromptsBody initial={data.items} />
      ) : (
        <EmptyState
          kind="error"
          title="Couldn't load the prompts"
          action={
            <Button
              onClick={() => {
                setError(null)
                setAttempt((n) => n + 1)
              }}
            >
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {error} The agent keeps using the saved prompts.
        </EmptyState>
      )}
    </div>
  )
}

function PromptsBody({ initial }: { initial: PromptItem[] }) {
  const { request } = useAuth()
  const [params, setParams] = useSearchParams()
  const asked = params.get('tab')
  const tab = TABS.find((t) => t.id === asked) ?? TABS[0]
  const [items, setItems] = useState(initial)
  const [drafts, setDrafts] = useState<Record<string, string>>(() =>
    Object.fromEntries(initial.map((i) => [i.key, i.text])),
  )
  const [saving, setSaving] = useState(false)
  const [outcome, setOutcome] = useState<{ tone: 'success' | 'danger'; text: string } | null>(null)
  const [preview, setPreview] = useState<{ task: string; result: PromptPreview } | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [previewFailure, setPreviewFailure] = useState<string | null>(null)

  const byKey = Object.fromEntries(items.map((i) => [i.key, i]))
  const changedKeys = items.filter((i) => drafts[i.key] !== i.text).map((i) => i.key)
  const tabChanged = (keys: string[]) => keys.some((k) => changedKeys.includes(k))

  function edit(key: string, text: string) {
    setDrafts((d) => ({ ...d, [key]: text }))
    setOutcome(null)
  }

  async function save() {
    setSaving(true)
    setOutcome(null)
    const changes: Record<string, string | null> = {}
    for (const key of changedKeys) changes[key] = drafts[key] === byKey[key].default ? null : drafts[key]
    try {
      const result = await request<{ items: PromptItem[] }>('/prompts', { method: 'PUT', body: { changes } })
      setItems(result.items)
      setDrafts(Object.fromEntries(result.items.map((i) => [i.key, i.text])))
      setPreview(null)
      setOutcome({ tone: 'success', text: 'Saved.' })
    } catch (e) {
      setOutcome({ tone: 'danger', text: e instanceof ApiError ? e.detail : "Couldn't save the prompts." })
    } finally {
      setSaving(false)
    }
  }

  function reset() {
    setDrafts(Object.fromEntries(items.map((i) => [i.key, i.text])))
    setOutcome(null)
  }

  async function showPreview(task: Task, keys: string[]) {
    setPreviewing(true)
    setPreviewFailure(null)
    const texts: Record<string, string> = {}
    for (const key of ['about_host', ...keys]) texts[key] = drafts[key]
    try {
      setPreview({
        task,
        result: await request<PromptPreview>('/prompts/preview', { method: 'POST', body: { task, texts } }),
      })
    } catch (e) {
      setPreviewFailure(e instanceof ApiError ? e.detail : "Couldn't build the preview.")
    } finally {
      setPreviewing(false)
    }
  }

  const open = preview && preview.task === tab.task ? preview.result : null

  return (
    <>
      <Tabs
        label="Prompts"
        idBase="prompts"
        tabs={TABS.map((t) => ({ id: t.id, label: t.label, note: tabChanged(t.keys) ? 'edited' : undefined }))}
        value={tab.id}
        onChange={(id) => setParams(id === TABS[0].id ? {} : { tab: id }, { replace: true })}
      />

      <section
        role="tabpanel"
        id={`prompts-panel-${tab.id}`}
        aria-labelledby={`prompts-tab-${tab.id}`}
        className="vp-card profile-section"
      >
        {tab.keys.map((key) => {
          const item = byKey[key]
          if (!item) return null
          const text = drafts[key] ?? ''
          const hint = [
            item.hint,
            `${text.length} of ${item.max_length} characters.`,
            text === '' ? 'Empty: the agent gets only the data Vegapunk adds.' : '',
          ]
            .filter(Boolean)
            .join(' ')
          return (
            <div key={key} className="prompt-field">
              <Textarea
                label={LABELS[key] ?? key}
                mono
                rows={8}
                maxHeight={360}
                spellCheck={false}
                maxLength={item.max_length}
                value={text}
                hint={hint}
                onChange={(e) => edit(key, e.target.value)}
              />
              <div className="prompt-field-row">
                {text !== item.default && <span className="page-note">Changed from default</span>}
                <Button disabled={text === item.default} onClick={() => edit(key, item.default)}>
                  Reset to default
                </Button>
              </div>
            </div>
          )
        })}
        {tab.task && (
          <div className="prompt-preview">
            <div className="prompt-field-row">
              <Button loading={previewing} onClick={() => void showPreview(tab.task as Task, tab.keys)}>
                Preview
              </Button>
              {open && <Button onClick={() => setPreview(null)}>Close preview</Button>}
            </div>
            {previewFailure && <Alert tone="danger" title={previewFailure} />}
            {open && (
              <>
                <h2 className="settings-subhead">System prompt</h2>
                <pre className="prompt-preview-text" tabIndex={0}>
                  {open.system}
                </pre>
                {open.request !== null && (
                  <>
                    <h2 className="settings-subhead">Messages sent</h2>
                    <pre className="prompt-preview-text" tabIndex={0}>
                      {open.request}
                    </pre>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </section>

      <div className="settings-save">
        {outcome && <Alert tone={outcome.tone} title={outcome.text} />}
        <div className="settings-save-row">
          <span className="page-note" role="status">
            {changedKeys.length > 0 ? 'Unsaved changes.' : 'Nothing to save.'}
          </span>
          <div className="settings-save-actions">
            <Button disabled={changedKeys.length === 0 || saving} onClick={reset}>
              Reset
            </Button>
            <Button variant="primary" loading={saving} disabled={changedKeys.length === 0} onClick={() => void save()}>
              Save
            </Button>
          </div>
        </div>
      </div>
    </>
  )
}
