import { RefreshCw } from 'lucide-react'
import { useCallback, useEffect, useImperativeHandle, useState } from 'react'
import type { Ref } from 'react'

import { ApiError } from '../api'
import { useAuth } from '../auth/auth-context'
import { Icon } from '../components/Icon'
import { Alert } from '../components/Alert'
import { Button } from '../components/Button'
import { Input } from '../components/Input'
import type { SectionHandle } from '../components/section'
import { Slider } from '../components/Slider'
import { Skeleton } from '../components/Skeleton'
import { Switch } from '../components/Switch'
import type { LimitOption, LimitsState, OptionValue } from '../types'

type Props = { ref: Ref<SectionHandle>; onDirty: (dirty: boolean) => void }
type Draft = string | boolean

const DURATION = /^[0-9]+[smhd]?$/

/** Shares from 0 to 1, moved in steps of 0.05. */
const RATIOS = new Set(['rules.coverage'])

/** How an option is shown as a slider, or null to keep it a field. */
function sliderOf(option: LimitOption): { min: number; max: number; step: number; unit: string } | null {
  if (option.type === 'int' && (option.unit === 'percent' || option.unit === '%')) {
    return { min: option.min ?? 0, max: option.max ?? 100, step: 1, unit: '%' }
  }
  if (option.type === 'float' && RATIOS.has(option.key)) {
    return { min: option.min ?? 0, max: option.max ?? 1, step: 0.05, unit: '' }
  }
  return null
}

function toDraft(value: OptionValue): Draft {
  if (Array.isArray(value)) return value.join(', ')
  return typeof value === 'boolean' ? value : String(value)
}

/** The value to send for a draft, or a message saying why it can't be one. */
function parse(option: LimitOption, draft: Draft): { value: OptionValue } | { error: string } {
  const text = typeof draft === 'string' ? draft.trim() : ''
  switch (option.type) {
    case 'bool':
      return { value: draft === true }
    case 'duration':
      return DURATION.test(text) ? { value: text } : { error: 'Use a number with s, m, h or d, like 30m or 6h.' }
    case 'int_list': {
      const parts = text === '' ? [] : text.split(',').map((p) => p.trim())
      if (parts.some((p) => !/^[0-9]+$/.test(p))) return { error: 'Use whole numbers separated by commas.' }
      return { value: parts.map(Number) }
    }
    case 'str':
      return { value: text }
    default: {
      const n = Number(text)
      if (text === '' || !Number.isFinite(n)) return { error: 'Enter a number.' }
      if (option.type === 'int' && !Number.isInteger(n)) return { error: 'Enter a whole number.' }
      return { value: n }
    }
  }
}

function hintOf(option: LimitOption): string {
  if (option.locked_by_env) return `${option.hint} Set by ${option.env ?? 'an environment variable'}; change it there.`
  const unit = option.unit && option.type !== 'bool' ? ` ${option.unit}` : ''
  // A duration box takes a number with its unit: 30s, 15m, 6h or 2d.
  const units = option.type === 'duration' ? ' Takes s, m, h or d.' : ''
  return `${option.hint} Default: ${String(toDraft(option.default))}${unit}.${units}`
}

/** The Limits tab: the numbers in the settings file, saved by the page's Save. */
export function LimitsSection({ ref, onDirty }: Props) {
  const { request } = useAuth()
  const [state, setState] = useState<LimitsState | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  const [draft, setDraft] = useState<Record<string, Draft>>({})
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [failure, setFailure] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const apply = useCallback((loaded: LimitsState) => {
    setState(loaded)
    const next: Record<string, Draft> = {}
    for (const g of loaded.groups) for (const o of g.options) next[o.key] = toDraft(o.value)
    setDraft(next)
    setErrors({})
    setLoadFailed(false)
  }, [])

  useEffect(() => {
    let current = true
    request<LimitsState>('/options').then(
      (loaded) => current && apply(loaded),
      () => current && setLoadFailed(true),
    )
    return () => {
      current = false
    }
  }, [request, attempt, apply])

  const options = (state?.groups ?? []).flatMap((g) => g.options)
  const changed = options.filter((o) => !o.locked_by_env && draft[o.key] !== toDraft(o.value))
  const dirty = changed.length > 0
  useEffect(() => onDirty(dirty), [dirty, onDirty])

  async function save(): Promise<boolean> {
    if (!state) return true
    setFailure(null)
    const problems: Record<string, string> = {}
    const changes: Record<string, OptionValue> = {}
    for (const o of changed) {
      const parsed = parse(o, draft[o.key])
      if ('error' in parsed) problems[o.key] = parsed.error
      else changes[o.key] = parsed.value
    }
    setErrors(problems)
    if (Object.keys(problems).length > 0) return false
    try {
      apply(await request<LimitsState>('/options', { method: 'PUT', body: { changes, version: state.version } }))
      return true
    } catch (error) {
      if (error instanceof ApiError && error.status === 422) {
        const detail = (error.body as { detail?: unknown } | undefined)?.detail
        if (typeof detail === 'object' && detail !== null) {
          setErrors(detail as Record<string, string>)
          return false
        }
      }
      setFailure(error instanceof ApiError ? error.detail : "Couldn't save the limits.")
      return false
    }
  }
  function reset() {
    if (state) apply(state)
    setFailure(null)
  }
  useImperativeHandle(ref, () => ({ save, reset }))

  async function overwrite() {
    setBusy(true)
    try {
      apply(await request<LimitsState>('/options/overwrite', { method: 'POST' }))
      setFailure(null)
    } catch (error) {
      setFailure(error instanceof ApiError ? error.detail : "Couldn't write the file.")
    } finally {
      setBusy(false)
    }
  }

  if (!state) {
    return loadFailed ? (
      <div className="profile-form">
        <Alert
          tone="warning"
          title="Couldn't load the limits"
          action={
            <Button size="sm" onClick={() => setAttempt((n) => n + 1)}>
              <Icon icon={RefreshCw} />
              Try again
            </Button>
          }
        />
      </div>
    ) : (
      <Skeleton variant="text" lines={6} label="Loading the limits" />
    )
  }

  function field(o: LimitOption) {
    const edited = !o.locked_by_env && draft[o.key] !== toDraft(o.value)
    const isDefault = draft[o.key] === toDraft(o.default)
    const label = o.unit && o.type !== 'bool' ? `${o.name} (${o.unit})` : o.name
    const slider = sliderOf(o)
    const control = slider ? (
      <Slider
        label={o.name}
        min={slider.min}
        max={slider.max}
        step={slider.step}
        unit={slider.unit}
        value={Number(draft[o.key])}
        disabled={o.locked_by_env}
        // Rounded so a step of 0.05 is sent as 0.85, not 0.8500000000000001.
        onChange={(v) => setDraft((d) => ({ ...d, [o.key]: String(Math.round(v * 100) / 100) }))}
        hint={hintOf(o)}
      />
    ) : o.type === 'bool' ? (
      <Switch
        label={o.name}
        checked={draft[o.key] === true}
        disabled={o.locked_by_env}
        onChange={(v) => setDraft((d) => ({ ...d, [o.key]: v }))}
        hint={hintOf(o)}
      />
    ) : (
      <Input
        label={label}
        type={o.type === 'int' || o.type === 'float' ? 'number' : 'text'}
        step={o.type === 'float' ? 'any' : undefined}
        min={o.min ?? undefined}
        max={o.max ?? undefined}
        placeholder={o.type === 'duration' ? '6h' : undefined}
        value={String(draft[o.key] ?? '')}
        disabled={o.locked_by_env}
        error={errors[o.key]}
        onChange={(e) => setDraft((d) => ({ ...d, [o.key]: e.target.value }))}
        hint={hintOf(o)}
      />
    )
    return (
      <div key={o.key}>
        {control}
        {errors[o.key] && (o.type === 'bool' || slider) && <div className="vp-hint vp-hint-error">{errors[o.key]}</div>}
        {!o.locked_by_env && !isDefault && (
          <div className="vp-hint">
            {edited && <span>edited · </span>}
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Reset ${o.name} to its default`}
              onClick={() => setDraft((d) => ({ ...d, [o.key]: toDraft(o.default) }))}
            >
              Reset
            </Button>
          </div>
        )}
      </div>
    )
  }

  return (
    <div className="profile-form">
      <p className="page-note">
        Saved in <span className="vp-mono">{state.path}</span>. You can also edit this file by hand; changes are picked
        up within a few seconds.
      </p>
      {state.error && (
        <Alert
          tone="danger"
          title={state.error}
          action={
            <Button loading={busy} onClick={() => void overwrite()}>
              Use these values
            </Button>
          }
        >
          Vegapunk is using the values below: the last good ones, or the defaults if the file was already broken when it
          started. &quot;Use these values&quot; replaces the file with them.
        </Alert>
      )}
      {state.warnings.length > 0 && (
        <Alert tone="info" title="About the settings file">
          {state.warnings.join(' ')}
        </Alert>
      )}
      {failure && (
        <Alert
          tone="danger"
          title={failure}
          action={<Button onClick={() => setAttempt((n) => n + 1)}>Reload</Button>}
        />
      )}
      {state.groups.map((g) => (
        <fieldset key={g.key} className="vp-card profile-form">
          <legend className="vp-label">{g.title}</legend>
          {g.options.map(field)}
        </fieldset>
      ))}
    </div>
  )
}
