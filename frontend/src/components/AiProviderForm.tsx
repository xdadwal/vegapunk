import { useEffect, useId, useImperativeHandle, useState } from 'react'
import type { FormEvent, ReactNode, Ref } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatDayTime, zoneLabel } from '../format'
import type { AiSettings } from '../types'
import { Alert } from './Alert'
import { Button } from './Button'
import { Input } from './Input'
import type { SectionHandle } from './section'
import { Select } from './Select'
import { Switch } from './Switch'
import { Textarea } from './Textarea'
import './AiProviderForm.css'

type Props = {
  initial: AiSettings
  onSaved: (saved: AiSettings) => void
  submitLabel?: string
  secondaryAction?: ReactNode
  /** Part of a page with its own Save button: no Save here, and `ref.save()` saves it. */
  embedded?: boolean
  ref?: Ref<SectionHandle>
  /** Told whenever there start or stop being changes to save. */
  onDirty?: (dirty: boolean) => void
}

type Outcome = { tone: 'success' | 'danger'; text: string }

type TestReply =
  { ok: true; models: string[]; models_fetched_at?: string | null } | { ok: false; code: string; message: string }

/** A list of models and the server it came from. */
type Listed = { url: string; models: string[]; fetchedAt: string | null }

const OTHER = ' other' // not a name a server can list: the names are trimmed
const MASK = '•'.repeat(12)

function normalise(url: string): string {
  return url.trim().replace(/\/+$/, '')
}

/** The one form for the AI provider, used by Setup step 2 and by Settings. */
export function AiProviderForm({
  initial,
  onSaved,
  submitLabel = 'Save',
  secondaryAction,
  embedded = false,
  ref,
  onDirty,
}: Props) {
  const { request } = useAuth()
  const [baseUrl, setBaseUrl] = useState(initial.base_url)
  const [apiKey, setApiKey] = useState('')
  const [model, setModel] = useState(initial.model)
  const [instructions, setInstructions] = useState(initial.instructions)
  // The agent's switch, offered once a provider is saved and the page has its own Save.
  const wasActive = initial.active !== false
  const [active, setActive] = useState(wasActive)
  const switchable = embedded && initial.configured
  // Switched off, the fields under the switch cannot be edited: there is nothing to configure
  // for an agent that is off. It follows the switch as it is flipped, before Save.
  const off = switchable && !active
  const [tested, setTested] = useState<Listed | null>(null)
  const [other, setOther] = useState(false)
  const [busy, setBusy] = useState<'test' | 'refresh' | 'save' | null>(null)
  const listedId = useId()
  const [test, setTest] = useState<Outcome | null>(null)
  const [saved, setSaved] = useState(false)
  const [failure, setFailure] = useState<string | null>(null)

  const typedKey = apiKey.trim()
  const urlChanged = normalise(baseUrl) !== initial.base_url

  let keyHint: string
  if (!initial.key_saved) keyHint = 'Leave blank for a server that needs no key.'
  else if (urlChanged)
    keyHint = `The saved key is for ${initial.base_url}. Enter the key for this server, or remove it.`
  else keyHint = 'Saved key. Type a new one to replace it.'
  // The saved key, masked: only the characters the server chose to show, never the key itself.
  const keyMask = initial.key_saved && !urlChanged ? (initial.key_hint ?? '…').replace('…', MASK) : undefined

  // A model list belongs to the server it came from: the one just tested, or the saved one.
  let listed: Listed | null = null
  if (tested && tested.url === normalise(baseUrl)) listed = tested
  else if (!urlChanged && initial.models)
    listed = { url: initial.base_url, models: initial.models, fetchedAt: initial.models_fetched_at }
  const choices = listed && listed.models.length > 0 ? listed.models : null
  const typing = choices !== null && (other || (model !== '' && !choices.includes(model)))

  function edited() {
    setSaved(false)
    setFailure(null)
  }

  async function testConnection(kind: 'test' | 'refresh') {
    const url = normalise(baseUrl)
    setBusy(kind)
    setTest(null)
    edited()
    try {
      const reply = await request<TestReply>('/settings/ai/test', {
        method: 'POST',
        body: { base_url: baseUrl, api_key: typedKey || null },
      })
      if (reply.ok) {
        setTested({ url, models: reply.models, fetchedAt: reply.models_fetched_at ?? null })
        setOther(false) // a fresh list: a name it has is picked from it, one it lacks stays under "Other…"
        const n = reply.models.length
        setTest({ tone: 'success', text: `Connected. ${n} ${n === 1 ? 'model' : 'models'} available.` })
      } else {
        setTest({ tone: 'danger', text: reply.message })
      }
    } catch (error) {
      setTest({ tone: 'danger', text: error instanceof ApiError ? error.detail : "Couldn't reach the server." })
    } finally {
      setBusy(null)
    }
  }

  async function save(removeKey: boolean): Promise<boolean> {
    setBusy('save')
    setFailure(null)
    setSaved(false)
    const body: Record<string, unknown> = { base_url: baseUrl, model, instructions }
    if (switchable) body.active = active
    if (removeKey) body.remove_key = true
    else if (typedKey) body.api_key = typedKey
    try {
      const result = await request<AiSettings>('/settings/ai', { method: 'PUT', body })
      setApiKey('')
      setSaved(true)
      onSaved(result)
      return true
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
      return false
    } finally {
      setBusy(null)
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    if (!embedded) void save(false)
  }

  const dirty =
    urlChanged ||
    typedKey !== '' ||
    model !== initial.model ||
    instructions !== initial.instructions ||
    (switchable && active !== wasActive)
  useEffect(() => onDirty?.(dirty), [dirty, onDirty])
  function reset() {
    setBaseUrl(initial.base_url)
    setApiKey('')
    setModel(initial.model)
    setInstructions(initial.instructions)
    setActive(wasActive)
    setOther(false)
    setTest(null)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save: () => save(false), reset }))

  return (
    <form className="ai-form" onSubmit={submit} noValidate>
      {failure && <Alert tone="danger" title={failure} />}
      {saved && !embedded && <Alert tone="success" title="Saved." />}
      {switchable && (
        <Switch
          label="Enabled"
          hint="Off pauses chat, the daily check and investigations, and nothing is sent to your AI provider. These settings are kept."
          checked={active}
          onChange={(value) => {
            setActive(value)
            edited()
          }}
        />
      )}
      <Input
        disabled={off}
        label="Base URL"
        mono
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        value={baseUrl}
        onChange={(e) => {
          setBaseUrl(e.target.value)
          setOther(false) // "Other…" was a choice against the previous server's list
          setTest(null)
          edited()
        }}
        hint="Any OpenAI-compatible server, such as OpenAI, Ollama or vLLM."
      />
      <Input
        disabled={off}
        label="API key"
        type="password"
        mono
        autoComplete="off"
        spellCheck={false}
        value={apiKey}
        onChange={(e) => {
          setApiKey(e.target.value)
          edited()
        }}
        placeholder={keyMask}
        hint={keyHint}
      />
      {choices && (
        <div className="vp-field">
          <div className="ai-model">
            <Select
              disabled={off}
              label="Model"
              value={typing ? OTHER : model}
              aria-describedby={listed?.fetchedAt ? listedId : undefined}
              onChange={(e) => {
                const picked = e.target.value
                setOther(picked === OTHER)
                setModel(picked === OTHER ? '' : picked)
                edited()
              }}
              options={[
                ...(model || typing ? [] : [{ value: '', label: 'Choose a model' }]),
                ...choices.map((m) => ({ value: m, label: m })),
                { value: OTHER, label: 'Other…' },
              ]}
            />
            <Button
              disabled={busy !== null || off}
              loading={busy === 'refresh'}
              aria-label="Refresh the model list"
              onClick={() => void testConnection('refresh')}
            >
              Refresh
            </Button>
          </div>
          {listed?.fetchedAt && (
            <div id={listedId} className="vp-hint">
              Listed by the server on {formatDayTime(listed.fetchedAt)} {zoneLabel(new Date(listed.fetchedAt))}.
            </div>
          )}
        </div>
      )}
      {(!choices || typing) && (
        <Input
          disabled={off}
          label={choices ? 'Model name' : 'Model'}
          mono
          autoComplete="off"
          spellCheck={false}
          value={model}
          onChange={(e) => {
            // Stay on "Other…" while the name is edited, even when it is empty or matches a listed one.
            if (choices) setOther(true)
            setModel(e.target.value)
            edited()
          }}
          hint={
            choices
              ? 'A model the server did not list.'
              : 'The model\u2019s name as your server knows it. Test connection lists the ones it offers.'
          }
        />
      )}
      <Textarea
        disabled={off}
        label="Instructions"
        value={instructions}
        onChange={(e) => {
          setInstructions(e.target.value)
          edited()
        }}
        hint="What the agent should know about this host: what runs here, what matters most, what to leave alone. These go to your AI provider, so leave out passwords and keys."
      />
      {test && <Alert tone={test.tone} title={test.text} />}
      <div className="ai-actions">
        {secondaryAction}
        <span className="ai-actions-spacer" />
        {initial.key_saved && (
          <Button disabled={busy !== null || off} onClick={() => void save(true)}>
            Remove key
          </Button>
        )}
        <Button disabled={busy !== null || off} loading={busy === 'test'} onClick={() => void testConnection('test')}>
          Test connection
        </Button>
        {!embedded && (
          <Button type="submit" variant="primary" disabled={busy !== null} loading={busy === 'save'}>
            {submitLabel}
          </Button>
        )}
      </div>
    </form>
  )
}
