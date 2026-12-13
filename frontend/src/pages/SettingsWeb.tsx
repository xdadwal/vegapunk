import { useEffect, useImperativeHandle, useState } from 'react'
import type { Ref } from 'react'
import { Link } from 'react-router'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { Input } from '../components/Input'
import type { SectionHandle } from '../components/section'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import { Textarea } from '../components/Textarea'
import type { WebSettings } from '../types'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }

const toLines = (sites: string[]) => sites.join('\n')
const fromLines = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)

/** The Web search tab: lets the agent search through the administrator's SearXNG. */
export function WebSection({ ref, onDirty }: Props) {
  const { request } = useAuth()
  const [saved, setSaved] = useState<WebSettings | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [url, setUrl] = useState('')
  const [sites, setSites] = useState('')
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [failure, setFailure] = useState<string | null>(null)
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null)

  function load(settings: WebSettings) {
    setSaved(settings)
    setEnabled(settings.enabled)
    setUrl(settings.searxng_url ?? '')
    setSites(toLines(settings.trusted_sites))
  }

  useEffect(() => {
    let current = true
    request<WebSettings>('/settings/web').then(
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

  const dirty =
    saved !== null &&
    (enabled !== saved.enabled ||
      url.trim() !== (saved.searxng_url ?? '') ||
      fromLines(sites).join('\n') !== saved.trusted_sites.join('\n'))
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    setFailure(null)
    try {
      load(
        await request<WebSettings>('/settings/web', {
          method: 'PUT',
          body: { enabled, searxng_url: url.trim(), trusted_sites: fromLines(sites) },
        }),
      )
      return true
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't save the web search settings.")
      return false
    }
  }
  function reset() {
    if (saved) load(saved)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  async function test() {
    setTesting(true)
    setResult(null)
    try {
      setResult(
        await request<{ ok: boolean; message: string }>('/settings/web/test', {
          method: 'POST',
          body: { searxng_url: url.trim() },
        }),
      )
    } catch (error) {
      setResult({ ok: false, message: error instanceof ApiError ? error.detail : "Couldn't reach the server." })
    } finally {
      setTesting(false)
    }
  }

  if (!saved) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the web search settings"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={4} label="Loading the web search settings" />
    )
  }

  return (
    <div className="profile-form">
      <Switch
        label="Enabled"
        checked={enabled}
        onChange={setEnabled}
        hint="Lets the agent search the web through your SearXNG and read public pages, in chat, checks and investigations. Searches go to the engines SearXNG uses, from this host's address."
      />
      <Input
        label="SearXNG address"
        mono
        autoComplete="off"
        spellCheck={false}
        value={url}
        disabled={!enabled}
        onChange={(e) => {
          setUrl(e.target.value)
          setResult(null)
        }}
        placeholder="http://searxng:8080"
        hint="Its address inside your network, for example http://searxng:8080. Its JSON format must be on."
      />
      <div className="ai-actions">
        <Button disabled={!enabled || testing} loading={testing} onClick={() => void test()}>
          Test
        </Button>
        {result && (
          <span className="vp-hint" role="status">
            {result.ok ? `Works. ${result.message}` : result.message}
          </span>
        )}
      </div>
      <Textarea
        label="Sites checks can open directly"
        mono
        spellCheck={false}
        value={sites}
        disabled={!enabled}
        onChange={(e) => setSites(e.target.value)}
        placeholder="docs.docker.com"
        hint="Checks and investigations open only pages their own search found, or pages on these sites and their sub-domains. Chat can open any public page. Empty means none. One domain per line."
      />
      <p className="vp-hint">
        The limits on searches and pages are in{' '}
        <Link to="/settings?tab=limits&open=web">Settings › Limits › Web search</Link>.
      </p>
      {failure && <Alert tone="danger" title={failure} />}
    </div>
  )
}
