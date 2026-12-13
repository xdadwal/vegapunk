import { RefreshCw } from 'lucide-react'
import { useCallback, useEffect, useImperativeHandle, useState } from 'react'
import type { Ref } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { FoldSection, toggled } from '../components/FoldSection'
import { foldId, useLinkedSection } from './useLinkedSection'
import { Icon } from '../components/Icon'
import type { SectionHandle } from '../components/section'
import { Skeleton } from '../components/Skeleton'
import { Textarea } from '../components/Textarea'
import type { PromptItem, PromptPreview } from '../types'
import './prompts.css'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }
type Task = 'chat' | 'check' | 'propose' | 'fix' | 'title'

/** One folding section per job, in the order a run meets them. */
const JOBS: { id: string; title: string; keys: string[]; task: Task | null }[] = [
  { id: 'about_host', title: 'This host', keys: ['about_host'], task: null },
  { id: 'web', title: 'Web search', keys: ['web'], task: null },
  { id: 'chat', title: 'Chat', keys: ['chat'], task: 'chat' },
  {
    id: 'check',
    title: 'Checks',
    keys: ['check', 'check_request_daily', 'check_request_focus', 'check_answer'],
    task: 'check',
  },
  { id: 'propose', title: 'Fix proposals', keys: ['propose', 'propose_request', 'propose_answer'], task: 'propose' },
  { id: 'fix', title: 'Fix executor', keys: ['fix', 'fix_request'], task: 'fix' },
  { id: 'title', title: 'Titles', keys: ['title'], task: 'title' },
]

const LABELS: Record<string, string> = {
  about_host: 'About this host',
  web: 'Web search',
  chat: 'System prompt',
  check: 'System prompt',
  check_request_daily: 'Daily check request',
  check_request_focus: 'Request about one finding ({subject} is replaced by its name)',
  check_answer: 'Answer request',
  propose: 'System prompt',
  propose_request: 'Request',
  propose_answer: 'Answer request',
  fix: 'System prompt',
  fix_request: 'Fix request',
  title: 'Title prompt',
}

const JOB_IDS = JOBS.map((j) => j.id)

/** The Prompts tab: what the agent is told for each job, saved by the page's Save. */
export function PromptsSection({ ref, onDirty }: Props) {
  const { request } = useAuth()
  const [items, setItems] = useState<PromptItem[] | null>(null)
  const [loadFailure, setLoadFailure] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)
  const [drafts, setDrafts] = useState<Record<string, string>>({})
  const [failure, setFailure] = useState<string | null>(null)
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set())
  useLinkedSection('prompts', JOB_IDS, items !== null, setOpen)
  const [preview, setPreview] = useState<{ task: Task; result: PromptPreview } | null>(null)
  const [previewing, setPreviewing] = useState<Task | null>(null)
  const [previewFailure, setPreviewFailure] = useState<{ task: Task; text: string } | null>(null)

  const apply = useCallback((loaded: PromptItem[]) => {
    setItems(loaded)
    setDrafts(Object.fromEntries(loaded.map((i) => [i.key, i.text])))
    setLoadFailure(null)
  }, [])

  useEffect(() => {
    let current = true
    request<{ items: PromptItem[] }>('/prompts').then(
      (loaded) => current && apply(loaded.items),
      (e) => current && setLoadFailure(e instanceof ApiError ? e.detail : "Couldn't reach the server."),
    )
    return () => {
      current = false
    }
  }, [request, attempt, apply])

  const byKey = Object.fromEntries((items ?? []).map((i) => [i.key, i]))
  const changedKeys = (items ?? []).filter((i) => drafts[i.key] !== i.text).map((i) => i.key)
  const dirty = changedKeys.length > 0
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    if (!items) return true
    setFailure(null)
    const changes: Record<string, string | null> = {}
    for (const key of changedKeys) changes[key] = drafts[key] === byKey[key].default ? null : drafts[key]
    try {
      apply((await request<{ items: PromptItem[] }>('/prompts', { method: 'PUT', body: { changes } })).items)
      setPreview(null)
      return true
    } catch (e) {
      setFailure(e instanceof ApiError ? e.detail : "Couldn't save the prompts.")
      return false
    }
  }
  function reset() {
    if (items) apply(items)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  async function showPreview(task: Task, keys: string[]) {
    setPreviewing(task)
    setPreviewFailure(null)
    const texts: Record<string, string> = {}
    for (const key of ['about_host', ...keys]) texts[key] = drafts[key]
    try {
      setPreview({
        task,
        result: await request<PromptPreview>('/prompts/preview', { method: 'POST', body: { task, texts } }),
      })
    } catch (e) {
      setPreviewFailure({ task, text: e instanceof ApiError ? e.detail : "Couldn't build the preview." })
    } finally {
      setPreviewing(null)
    }
  }

  if (!items) {
    return loadFailure ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the prompts"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        >
          {loadFailure} The agent keeps using the saved prompts.
        </Alert>
      </div>
    ) : (
      <Skeleton variant="text" lines={6} label="Loading the prompts" />
    )
  }

  function field(key: string) {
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
          rows={3}
          maxHeight={640}
          spellCheck={false}
          maxLength={item.max_length}
          value={text}
          hint={hint}
          onChange={(e) => setDrafts((d) => ({ ...d, [key]: e.target.value }))}
        />
        <div className="prompt-field-row">
          {text !== item.default && <span className="page-note">Changed from default</span>}
          <Button disabled={text === item.default} onClick={() => setDrafts((d) => ({ ...d, [key]: item.default }))}>
            Reset to default
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="profile-form">
      <p className="page-note">
        What the agent is told for each job. Every field starts with Vegapunk&apos;s default; your changes are kept in
        the database. To measure a change, run the evals: see <span className="vp-mono">docs/evals.md</span>.
      </p>
      {failure && <Alert tone="danger" title={failure} />}
      {JOBS.map((job) => {
        const shown = preview && preview.task === job.task ? preview.result : null
        return (
          <FoldSection
            key={job.id}
            title={job.title}
            changed={job.keys.filter((k) => byKey[k] && byKey[k].text !== byKey[k].default).length}
            id={foldId(job.id)}
            open={open.has(job.id)}
            onToggle={() => setOpen((current) => toggled(current, job.id))}
          >
            {job.keys.map(field)}
            {job.task && (
              <div className="prompt-preview">
                <div className="prompt-field-row">
                  <Button
                    loading={previewing === job.task}
                    onClick={() => void showPreview(job.task as Task, job.keys)}
                  >
                    Preview
                  </Button>
                  {shown && <Button onClick={() => setPreview(null)}>Close preview</Button>}
                </div>
                {previewFailure?.task === job.task && <Alert tone="danger" title={previewFailure.text} />}
                {shown && (
                  <>
                    <h3 className="settings-subhead">System prompt</h3>
                    <pre className="prompt-preview-text" tabIndex={0}>
                      {shown.system}
                    </pre>
                    {shown.request !== null && (
                      <>
                        <h3 className="settings-subhead">Messages sent</h3>
                        <pre className="prompt-preview-text" tabIndex={0}>
                          {shown.request}
                        </pre>
                      </>
                    )}
                  </>
                )}
              </div>
            )}
          </FoldSection>
        )
      })}
    </div>
  )
}
