import { useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Ref } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { formatDayTime, zoneLabel } from '../format'
import type { Capabilities, Effort, Thinking, ThinkingCheck } from '../types'
import { Alert } from './Alert'
import { Button } from './Button'
import { DescriptionList } from './DescriptionList'
import { Select } from './Select'
import { Spinner } from './Spinner'

type Props = {
  /** The server and model as typed (the base URL normalised). */
  baseUrl: string
  model: string
  /** A key typed but not saved yet, for a check of a new server. */
  apiKey: string
  thinking: Thinking | null
  effort: Effort | null
  onChange: (thinking: Thinking | null, effort: Effort | null) => void
  disabled?: boolean
  /** `check()` runs the check: after each successful Test connection or Refresh. */
  ref?: Ref<{ check: () => void }>
  /** The saved model's thinking setting was refused by its provider. */
  refused: boolean
}

const POLL_MS = 2_000
const LOOKUP_MS = 400 // after typing stops

const THINKING_OPTIONS = [
  { value: '', label: 'Model default' },
  { value: 'on', label: 'On' },
  { value: 'off', label: 'Off' },
]
const EFFORT_OPTIONS = [
  { value: '', label: 'Model default' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
]

function looksLikeUrl(url: string): boolean {
  return /^https?:\/\/\S+$/.test(url)
}

/** Whether the model thinks, and the controls for it, as Test connection measured them. */
export function ThinkingSettings({
  baseUrl,
  model,
  apiKey,
  thinking,
  effort,
  onChange,
  disabled = false,
  ref,
  refused,
}: Props) {
  const { request } = useAuth()
  const name = model.trim()
  const key = `${baseUrl}\n${name}`
  // Each reply is kept with the server and model it is about, and shown only while they are
  // still the ones typed: a reply that comes back after either changed is ignored.
  const [found, setFound] = useState<{ key: string; status: ThinkingCheck | null; problem: string | null }>({
    key: '',
    status: null,
    problem: null,
  })
  const status = found.key === key ? found.status : null
  const problem = found.key === key ? found.problem : null
  const ready = name !== '' && looksLikeUrl(baseUrl)

  // Only the newest request's reply is kept: an older lookup that comes back late must not
  // undo a check started since.
  const latest = useRef(0)

  async function lookUp(forKey: string) {
    const mine = ++latest.current
    try {
      const reply = await request<ThinkingCheck>(
        `/settings/ai/thinking?base_url=${encodeURIComponent(baseUrl)}&model=${encodeURIComponent(name)}`,
      )
      if (mine === latest.current) setFound({ key: forKey, status: reply, problem: null })
    } catch {
      if (mine === latest.current) setFound({ key: forKey, status: null, problem: null })
    }
  }

  async function check() {
    const forKey = key
    const mine = ++latest.current
    try {
      const reply = await request<ThinkingCheck>('/settings/ai/thinking', {
        method: 'POST',
        body: { base_url: baseUrl, model: name, api_key: apiKey.trim() || null },
      })
      if (mine === latest.current) setFound({ key: forKey, status: reply, problem: null })
    } catch (error) {
      if (mine !== latest.current) return
      const text = error instanceof ApiError ? error.detail : "Couldn't reach the server."
      setFound((was) => ({ key: forKey, status: was.key === forKey ? was.status : null, problem: text }))
    }
  }

  // What is known about this server and model: looked up once typing stops.
  useEffect(() => {
    if (!ready) return
    const forKey = key
    const timer = window.setTimeout(() => void lookUp(forKey), LOOKUP_MS)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` covers the server and model
  }, [key, ready])

  // A successful Test connection or Refresh checks the model.
  useImperativeHandle(ref, () => ({
    check: () => {
      if (ready) void check()
    },
  }))

  // While a check runs, read its progress.
  const running = status?.state === 'running'
  useEffect(() => {
    if (!running) return
    const forKey = key
    const timer = window.setTimeout(() => void lookUp(forKey), POLL_MS)
    return () => window.clearTimeout(timer)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- re-armed by each new status
  }, [status])

  if (!ready) return null
  const caps: Capabilities | null = status?.capabilities ?? null
  const recheck = (
    <Button size="sm" variant="quiet" disabled={disabled || running} onClick={() => void check()}>
      Re-check
    </Button>
  )
  // Effort was measured with thinking on: on by default, or turned on with the switch.
  const effortOff = thinking === 'off' || (caps !== null && !caps.reasoned && thinking !== 'on')
  let effortHint = 'Higher effort reasons longer and uses more tokens.'
  if (thinking === 'off') effortHint = 'Thinking is Off, so effort doesn’t apply.'
  else if (effortOff) effortHint = `Turn Thinking on to set effort: ${name} doesn’t think unless asked.`

  return (
    <div className="ai-thinking">
      <h3 className="settings-subhead">Thinking</h3>
      {refused && (
        <Alert tone="danger" title={`${name} refused its thinking setting.`} action={recheck}>
          Re-check, or set Thinking and Effort to Model default.
        </Alert>
      )}
      {problem && <Alert tone="warning" title={problem} />}
      {running && (
        <p className="vp-hint ai-thinking-checking" role="status">
          <Spinner size={14} /> Checking what {name} supports: request {Math.max(status.request, 1)} of{' '}
          {status.max_requests}. This sends a few short requests, about 2,000 tokens at most.
        </p>
      )}
      {status?.state === 'failed' && status.error && <Alert tone="warning" title={status.error} action={recheck} />}
      {!running && !caps && status?.state !== 'failed' && (
        <p className="vp-hint">Test connection to check whether {name} lets you change its thinking.</p>
      )}
      {caps && (
        <>
          <DescriptionList
            label={`What ${name} supports`}
            items={[
              { term: 'Thinks by default', value: caps.reasoned ? 'Yes' : 'No' },
              { term: 'Thinking on and off', value: caps.switch ? 'Supported' : 'Not supported' },
              { term: 'Effort levels', value: caps.effort ? 'Supported' : 'Not supported' },
              {
                term: 'Checked',
                value: (
                  <span className="ai-thinking-checked">
                    {formatDayTime(caps.measured_at)} {zoneLabel(new Date(caps.measured_at))}
                    {!running && status?.state !== 'failed' && !refused && recheck}
                  </span>
                ),
              },
            ]}
          />
          {!caps.switch && !caps.effort && (
            <p className="vp-hint">
              Vegapunk couldn&rsquo;t change {name}&rsquo;s thinking through its API, so it uses the model&rsquo;s
              default.
            </p>
          )}
          {caps.switch && (
            <Select
              disabled={disabled}
              label="Thinking"
              value={thinking ?? ''}
              options={THINKING_OPTIONS}
              onChange={(e) => onChange((e.target.value || null) as Thinking | null, effort)}
              hint="Off answers faster and uses fewer tokens; On reasons first, which can help with investigations and fixes. Applies to chat, checks and fixes."
            />
          )}
          {caps.effort && (
            <Select
              disabled={disabled || effortOff}
              label="Effort"
              value={effort ?? ''}
              options={EFFORT_OPTIONS}
              onChange={(e) => onChange(thinking, (e.target.value || null) as Effort | null)}
              hint={effortHint}
            />
          )}
        </>
      )}
    </div>
  )
}
