import { useEffect, useImperativeHandle, useRef, useState } from 'react'
import type { Ref } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { Input } from '../components/Input'
import type { SectionHandle } from '../components/section'
import { Select } from '../components/Select'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import { formatClock } from '../format'
import type { LangfuseRegion, TraceDestination, TracePass, TraceSettings } from '../types'
import './settingsTracing.css'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

/** A header row: `hint` is set for a saved header, whose value stays saved while `value` is empty. */
type HeaderRow = { key: number; name: string; value: string; hint: string | null }

const DESTINATIONS = [
  { value: 'langfuse', label: 'Langfuse' },
  { value: 'otlp', label: 'Other OTLP endpoint' },
]
const REGIONS = [
  { value: 'eu', label: 'EU (cloud.langfuse.com)' },
  { value: 'us', label: 'US (us.cloud.langfuse.com)' },
  { value: 'self', label: 'Self-hosted' },
]
const INTERVALS = [
  { value: '1', label: 'Every minute' },
  { value: '5', label: 'Every 5 minutes' },
  { value: '15', label: 'Every 15 minutes' },
  { value: '60', label: 'Every hour' },
]
const MAX_HEADERS = 10
const SEND_POLLS = 20
const SEND_POLL_MS = 1000

let nextKey = 1
const rowsOf = (saved: TraceSettings): HeaderRow[] =>
  saved.otlp_headers.map((h) => ({ key: nextKey++, name: h.name, value: '', hint: h.hint }))

/** What the last send did, in one line. */
function passLine(pass: TracePass): string {
  const at = formatClock(pass.at)
  if (pass.error) return `Last send ${at} stopped: ${pass.error}`
  const traces = `${pass.sent} ${pass.sent === 1 ? 'trace' : 'traces'}`
  const dropped = pass.dropped ? `, ${pass.dropped} refused and skipped` : ''
  const more = pass.caught_up ? '' : ' More are waiting.'
  return `Last sent ${at}: ${traces}${dropped}.${more}`
}

/** The Tracing tab: records agent runs as OpenTelemetry traces and sends them to Langfuse or
 * another OTLP/HTTP endpoint. Saved with the page's Save; Test and Send now are their own. */
export function TracingSection({ ref, onDirty }: Props) {
  const { request } = useAuth()
  const [saved, setSaved] = useState<TraceSettings | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [destination, setDestination] = useState<TraceDestination>('langfuse')
  const [region, setRegion] = useState<LangfuseRegion>('eu')
  const [langfuseUrl, setLangfuseUrl] = useState('')
  const [publicKey, setPublicKey] = useState('')
  const [secretKey, setSecretKey] = useState('')
  const [otlpUrl, setOtlpUrl] = useState('')
  const [headers, setHeaders] = useState<HeaderRow[]>([])
  const [capture, setCapture] = useState(true)
  const [every, setEvery] = useState('5')
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState<'test' | 'send' | 'remove' | null>(null)
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)
  const [sendNote, setSendNote] = useState<string | null>(null)
  const [removing, setRemoving] = useState(false)

  function load(settings: TraceSettings) {
    setSaved(settings)
    setEnabled(settings.enabled)
    setDestination(settings.destination)
    setRegion(settings.langfuse_region)
    setLangfuseUrl(settings.langfuse_url ?? '')
    setPublicKey(settings.public_key ?? '')
    setSecretKey('')
    setOtlpUrl(settings.otlp_url ?? '')
    setHeaders(rowsOf(settings))
    setCapture(settings.capture_content)
    setEvery(String(settings.interval_minutes))
  }

  useEffect(() => {
    let current = true
    request<TraceSettings>('/settings/tracing').then(
      (loaded) => {
        if (!current) return
        load(loaded)
        setLoadFailed(false)
      },
      () => current && setLoadFailed(true),
    )
    return () => {
      current = false
    }
  }, [request, attempt])

  const headersChanged =
    saved !== null &&
    (headers.length !== saved.otlp_headers.length ||
      headers.some((h, i) => h.value !== '' || h.name.trim() !== saved.otlp_headers[i]?.name))
  // Only the chosen destination is saved, so only its fields count as changes.
  const langfuseChanged =
    region !== saved?.langfuse_region ||
    (region === 'self' && langfuseUrl.trim() !== (saved?.langfuse_url ?? '')) ||
    publicKey.trim() !== (saved?.public_key ?? '') ||
    secretKey !== ''
  const otlpChanged = otlpUrl.trim() !== (saved?.otlp_url ?? '') || headersChanged
  const dirty =
    saved !== null &&
    (enabled !== saved.enabled ||
      destination !== saved.destination ||
      (destination === 'langfuse' ? langfuseChanged : otlpChanged) ||
      capture !== saved.capture_content ||
      every !== String(saved.interval_minutes))
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  // Only the chosen destination's fields are sent: the server keeps the other one as saved,
  // so a field the page hides never fails a save.
  function body(over: { enabled?: boolean; secret_key?: string } = {}) {
    const fields =
      destination === 'langfuse'
        ? {
            langfuse_region: region,
            ...(region === 'self' ? { langfuse_url: langfuseUrl.trim() || null } : {}),
            public_key: publicKey.trim() || null,
            // Left out keeps the saved key; typed, it replaces it.
            ...(secretKey.trim() ? { secret_key: secretKey.trim() } : {}),
          }
        : {
            otlp_url: otlpUrl.trim() || null,
            otlp_headers: headers
              .filter((h) => h.name.trim() || h.value)
              .map((h) => ({ name: h.name.trim(), value: h.value === '' && h.hint ? null : h.value })),
          }
    return {
      enabled,
      destination,
      ...fields,
      capture_content: capture,
      interval_minutes: Number(every),
      ...over,
    }
  }

  // Removing a row unmounts the focused Remove button: move focus to the previous row's name,
  // else to Add header, once the rows have re-rendered.
  const headersBox = useRef<HTMLFieldSetElement>(null)
  const [focusAfter, setFocusAfter] = useState<number | null>(null)
  function removeHeader(key: number, index: number) {
    setHeaders((rows) => rows.filter((row) => row.key !== key))
    setFocusAfter(index - 1)
  }
  useEffect(() => {
    if (focusAfter === null) return
    setFocusAfter(null)
    const box = headersBox.current
    const rows = box?.querySelectorAll<HTMLElement>('.trace-header') ?? []
    const target =
      rows[Math.max(focusAfter, 0)]?.querySelector<HTMLElement>('input') ??
      box?.querySelector<HTMLElement>('.ai-actions button')
    target?.focus()
  }, [focusAfter, headers])

  async function put(sent: ReturnType<typeof body>): Promise<boolean> {
    setFailure(null)
    try {
      load(await request<TraceSettings>('/settings/tracing', { method: 'PUT', body: sent }))
      return true
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't save the tracing settings.")
      return false
    }
  }
  const save = () => put(body())
  function reset() {
    if (saved) load(saved)
    setFailure(null)
    setResult(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  async function test() {
    setBusy('test')
    setResult(null)
    try {
      setResult(
        await request<{ ok: boolean; message: string }>('/settings/tracing/test', { method: 'POST', body: body() }),
      )
    } catch (error) {
      setResult({ ok: false, message: error instanceof ApiError ? error.detail : "Couldn't reach the server." })
    } finally {
      setBusy(null)
    }
  }

  async function sendNow() {
    setBusy('send')
    setSendNote(null)
    try {
      await request('/settings/tracing/send', { method: 'POST' })
      setSendNote('Sending…')
      const before = saved?.last_pass?.at
      // The pass runs in the background: read its outcome back for up to 20 seconds.
      for (let i = 0; i < SEND_POLLS; i++) {
        await new Promise((done) => setTimeout(done, SEND_POLL_MS))
        const fresh = await request<TraceSettings>('/settings/tracing')
        if (fresh.last_pass && fresh.last_pass.at !== before) {
          // Only the last send: edits not yet saved stay as they are.
          setSaved((current) => (current ? { ...current, last_pass: fresh.last_pass } : current))
          setSendNote(null)
          return
        }
      }
      setSendNote('Still sending. The line above updates once it is done.')
    } catch (error) {
      setSendNote(error instanceof ApiError ? error.detail : "Couldn't reach the server.")
    } finally {
      setBusy(null)
    }
  }

  /** Forgets the saved secret key and nothing else: edits on the page stay as they are. The
   * server turns a Langfuse export off with it, since it can't send without the key. */
  async function removeSecret() {
    setRemoving(false)
    setBusy('remove')
    setFailure(null)
    try {
      const fresh = await request<TraceSettings>('/settings/tracing/secret', { method: 'DELETE' })
      setSaved(fresh)
      setEnabled(fresh.enabled)
      setSecretKey('')
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't remove the secret key.")
    } finally {
      setBusy(null)
    }
  }

  function edit(key: number, change: Partial<HeaderRow>) {
    setHeaders((rows) => rows.map((h) => (h.key === key ? { ...h, ...change } : h)))
    setResult(null)
  }

  if (!saved) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the tracing settings"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={6} label="Loading the tracing settings" />
    )
  }

  const off = !enabled
  // A saved secret is only sent to the address it was saved for: after a change of address it
  // must be typed again, and the server refuses to save or test until it is.
  const langfuseAt = (r: string, url: string) => (r === 'self' ? url.trim().replace(/\/+$/, '') : r)
  const secretMoved =
    saved.secret_set &&
    !secretKey.trim() &&
    (saved.secret_moved ||
      langfuseAt(region, langfuseUrl) !== langfuseAt(saved.langfuse_region, saved.langfuse_url ?? ''))
  const headersMoved = saved.headers_moved || otlpUrl.trim() !== (saved.otlp_url ?? '')
  const changed = () => setResult(null)
  return (
    <div className="profile-form">
      <Switch
        label="Enabled"
        checked={enabled}
        onChange={setEnabled}
        hint="Records each agent run as a trace and sends it to the platform below. Chat titles are not traced."
      />
      <Select
        label="Destination"
        options={DESTINATIONS}
        value={destination}
        disabled={off}
        onChange={(e) => {
          setDestination(e.target.value as TraceDestination)
          changed()
        }}
        hint="Where traces go. Langfuse fills in the address and sign-in; any other platform that takes OTLP over HTTP works with its traces URL and headers."
      />
      {destination === 'langfuse' ? (
        <>
          <Select
            label="Region"
            options={REGIONS}
            value={region}
            disabled={off}
            onChange={(e) => {
              setRegion(e.target.value as LangfuseRegion)
              changed()
            }}
            hint="The Langfuse Cloud region your project is in, or Self-hosted for your own Langfuse."
          />
          {region === 'self' && (
            <Input
              label="Langfuse address"
              mono
              autoComplete="off"
              spellCheck={false}
              value={langfuseUrl}
              disabled={off}
              placeholder="http://langfuse:3000"
              onChange={(e) => {
                setLangfuseUrl(e.target.value)
                changed()
              }}
              hint="Its base address, for example http://langfuse:3000. With http:// the traces cross your network unencrypted."
            />
          )}
          <Input
            label="Public key"
            mono
            autoComplete="off"
            spellCheck={false}
            value={publicKey}
            disabled={off}
            placeholder="pk-lf-…"
            onChange={(e) => {
              setPublicKey(e.target.value)
              changed()
            }}
            hint="From your Langfuse project's settings, under API keys."
          />
          <Input
            label="Secret key"
            type="password"
            mono
            autoComplete="off"
            spellCheck={false}
            value={secretKey}
            disabled={off}
            placeholder={saved.secret_hint ?? 'sk-lf-…'}
            onChange={(e) => {
              setSecretKey(e.target.value)
              changed()
            }}
            error={secretMoved ? 'Enter the secret key again for the new address.' : undefined}
            hint={
              saved.secret_set
                ? `Saved (${saved.secret_hint ?? 'hidden'}), encrypted, and never shown again. It is only sent to the address it was saved for. Type a new one to replace it.`
                : 'Kept encrypted, and never shown again once saved.'
            }
          />
          {saved.secret_set && (
            <div className="ai-actions">
              <Button disabled={busy !== null} loading={busy === 'remove'} onClick={() => setRemoving(true)}>
                Remove secret key
              </Button>
            </div>
          )}
        </>
      ) : (
        <>
          <Input
            label="Traces URL"
            mono
            autoComplete="off"
            spellCheck={false}
            value={otlpUrl}
            disabled={off}
            placeholder="https://otel.example.org/v1/traces"
            onChange={(e) => {
              setOtlpUrl(e.target.value)
              changed()
            }}
            hint="The full OTLP/HTTP traces URL, usually ending in /v1/traces. No keys in it: put them in a header. With http:// the traces cross your network unencrypted."
          />
          <fieldset className="trace-headers" disabled={off} ref={headersBox}>
            <legend className="vp-label">Headers</legend>
            {headers.map((h, i) => (
              <div className="trace-header" key={h.key}>
                <Input
                  label={`Header ${i + 1} name`}
                  mono
                  autoComplete="off"
                  spellCheck={false}
                  value={h.name}
                  placeholder="Authorization"
                  onChange={(e) => edit(h.key, { name: e.target.value })}
                  hint="As the platform names it, such as Authorization or x-api-key."
                />
                <Input
                  label={`Header ${i + 1} value`}
                  type="password"
                  mono
                  autoComplete="off"
                  spellCheck={false}
                  value={h.value}
                  placeholder={h.hint ?? ''}
                  onChange={(e) => edit(h.key, { value: e.target.value })}
                  error={h.hint && !h.value && headersMoved ? 'Enter the value again for the new URL.' : undefined}
                  hint={
                    h.hint
                      ? `Saved (${h.hint}), only sent to the URL it was saved for. Type a new value to replace it.`
                      : 'Kept encrypted, and never shown again once saved.'
                  }
                />
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Remove header ${h.name.trim() || i + 1}`}
                  onClick={() => removeHeader(h.key, i)}
                >
                  Remove
                </Button>
              </div>
            ))}
            <div className="ai-actions">
              <Button
                size="sm"
                disabled={off || headers.length >= MAX_HEADERS}
                onClick={() => setHeaders((rows) => [...rows, { key: nextKey++, name: '', value: '', hint: null }])}
              >
                Add header
              </Button>
            </div>
            <p className="vp-hint">
              Sent with every request, such as the platform&rsquo;s API key. Values are kept encrypted and never shown
              again. At most {MAX_HEADERS}.
            </p>
          </fieldset>
        </>
      )}
      <Switch
        label="Include prompts and answers"
        checked={capture}
        disabled={off}
        onChange={setCapture}
        hint="Traces carry what the agent was given and wrote: prompts, answers, reasoning, tool inputs and results, including container log lines (redacted as for the AI provider). Off, traces keep timings, tokens, models, tool names and errors only. It applies to runs from now on: traces already recorded are sent as they were recorded. Each model call stores its prompt again, so one check or fix can take a few MB of disk, kept for as long as agent run records, sent or not."
      />
      <Select
        label="Send every"
        options={INTERVALS}
        value={every}
        disabled={off}
        onChange={(e) => setEvery(e.target.value)}
        hint="How often finished traces are sent. Traces wait here for as long as agent run records are kept, sent or not, then are deleted."
      />
      <p className="vp-hint">
        How long that is is set in <Link to="/settings?tab=limits&open=capture">Settings › Limits › Data kept</Link>.
      </p>
      <div className="ai-actions">
        <Button disabled={busy !== null} loading={busy === 'test'} onClick={() => void test()}>
          Test
        </Button>
        {result && (
          <span className="vp-hint" role="status">
            {result.ok ? `Works. ${result.message}` : result.message}
          </span>
        )}
      </div>
      <p className="vp-hint">Test sends one empty request with the settings above, saved or not. It sends no trace.</p>
      <div className="ai-actions">
        <span className="vp-hint" role="status">
          {saved.last_pass ? passLine(saved.last_pass) : 'Nothing sent yet.'}
        </span>
        <Button
          size="sm"
          variant="quiet"
          disabled={!saved.enabled || !saved.configured || busy !== null}
          loading={busy === 'send'}
          onClick={() => void sendNow()}
        >
          Send now
        </Button>
      </div>
      {sendNote && (
        <p className="vp-hint" role="status">
          {sendNote}
        </p>
      )}
      {failure && <Alert tone="danger" title={failure} />}
      <ConfirmDialog
        open={removing}
        title="Remove the Langfuse secret key?"
        confirmLabel="Remove secret key"
        tone="danger"
        busy={busy === 'remove'}
        onCancel={() => setRemoving(false)}
        onConfirm={() => void removeSecret()}
      >
        Only the key is removed; your other changes on this tab stay unsaved. Trace export to Langfuse turns off until
        you enter a key again. Traces recorded so far stay here until they are sent or deleted.
      </ConfirmDialog>
    </div>
  )
}
