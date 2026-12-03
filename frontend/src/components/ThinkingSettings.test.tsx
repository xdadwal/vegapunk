import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'

import { AuthProvider } from '../auth/AuthProvider'
import { CONFIGURED } from '../test-fixtures'
import { ADMIN, stubApi } from '../test-utils'
import type { AiSettings, Capabilities, ThinkingCheck } from '../types'
import { AiProviderForm } from './AiProviderForm'

const BASE = {
  'GET /setup/status': { body: { admin_created: true } },
  'GET /me': { body: ADMIN },
}

const GLM: Capabilities = { reasoned: true, switch: true, effort: false, measured_at: '2026-12-02T10:42:00Z' }
const BOTH: Capabilities = { reasoned: false, switch: true, effort: true, measured_at: '2026-12-02T10:42:00Z' }
const NOTHING: Capabilities = { reasoned: true, switch: false, effort: false, measured_at: '2026-12-02T10:42:00Z' }

function check(over: Partial<ThinkingCheck> = {}): ThinkingCheck {
  return { state: 'idle', model: 'gpt-x', request: 0, max_requests: 5, error: null, capabilities: null, ...over }
}

function renderForm(initial: AiSettings, routes: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({ ...BASE, ...routes })
  const onSaved = vi.fn()
  render(
    <MemoryRouter>
      <AuthProvider>
        <AiProviderForm initial={initial} onSaved={onSaved} />
      </AuthProvider>
    </MemoryRouter>,
  )
  return { ...api, onSaved }
}

describe('Thinking settings', () => {
  it('asks for a test when the model was never checked', async () => {
    renderForm(CONFIGURED)
    expect(
      await screen.findByText('Test connection to check whether gpt-x lets you change its thinking.'),
    ).toBeVisible()
    expect(screen.queryByLabelText('Thinking')).not.toBeInTheDocument()
  })

  it('shows what was measured and only the controls the model responds to', async () => {
    renderForm(CONFIGURED, { 'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: GLM }) } })
    expect(await screen.findByLabelText('Thinking')).toHaveAccessibleDescription(/Off answers faster/)
    expect(screen.queryByLabelText('Effort')).not.toBeInTheDocument()
    const list = screen.getByLabelText('What gpt-x supports')
    expect(list).toHaveTextContent('Thinks by defaultYes')
    expect(list).toHaveTextContent('Thinking on and offSupported')
    expect(list).toHaveTextContent('Effort levelsNot supported')
  })

  it('says so when nothing could be changed', async () => {
    renderForm(CONFIGURED, { 'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: NOTHING }) } })
    expect(
      await screen.findByText(/couldn’t change gpt-x’s thinking through its API, so it uses the model’s default/),
    ).toBeVisible()
    expect(screen.queryByLabelText('Thinking')).not.toBeInTheDocument()
  })

  it('holds effort until thinking is on for a model that does not think unless asked', async () => {
    renderForm(CONFIGURED, { 'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: BOTH }) } })
    const effort = await screen.findByLabelText('Effort')
    expect(effort).toBeDisabled()
    expect(effort).toHaveAccessibleDescription('Turn Thinking on to set effort: gpt-x doesn’t think unless asked.')
    await userEvent.selectOptions(screen.getByLabelText('Thinking'), 'on')
    expect(effort).toBeEnabled()
    await userEvent.selectOptions(screen.getByLabelText('Thinking'), 'off')
    expect(effort).toBeDisabled()
    expect(effort).toHaveAccessibleDescription('Thinking is Off, so effort doesn’t apply.')
  })

  it('saves thinking and effort with the form, only when changed', async () => {
    const { sent } = renderForm(
      { ...CONFIGURED, thinking: 'on', effort: null },
      {
        'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: BOTH }) },
        'PUT /settings/ai': { body: CONFIGURED },
      },
    )
    await userEvent.selectOptions(await screen.findByLabelText('Effort'), 'high')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(sent('PUT /settings/ai')).toHaveLength(1))
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ thinking: 'on', effort: 'high' })
  })

  it('checks after a successful test and shows progress, then the result', { timeout: 10_000 }, async () => {
    // Like the server: idle until a check starts, running for one poll, then done.
    let started = false
    let polls = 0
    const { sent } = renderForm(CONFIGURED, {
      'POST /settings/ai/test': { body: { ok: true, models: ['gpt-x'] } },
      'POST /settings/ai/thinking': () => {
        started = true
        return { body: check({ state: 'running', request: 1 }) }
      },
      'GET /settings/ai/thinking': () => {
        if (!started) return { body: check() }
        polls += 1
        if (polls === 1) return { body: check({ state: 'running', request: 2 }) }
        return { body: check({ state: 'done', request: 4, capabilities: GLM }) }
      },
    })
    await screen.findByText(/Test connection to check whether/)
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText(/Checking what gpt-x supports: request [12] of 5/)).toBeVisible()
    expect(sent('POST /settings/ai/thinking')).toEqual([
      { base_url: 'https://api.example.com/v1', model: 'gpt-x', api_key: null },
    ])
    expect(await screen.findByLabelText('Thinking', {}, { timeout: 6000 })).toBeVisible()
  })

  it('shows why a check stopped, with Re-check', async () => {
    const { sent } = renderForm(CONFIGURED, {
      'GET /settings/ai/thinking': {
        body: check({
          state: 'failed',
          error: 'Couldn’t check what gpt-x supports: a request took longer than 90 seconds.',
        }),
      },
    })
    expect(await screen.findByText(/took longer than 90 seconds/)).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Re-check' }))
    await waitFor(() => expect(sent('POST /settings/ai/thinking')).toHaveLength(1))
  })

  it('shows a refusal for the saved model only', async () => {
    renderForm(
      { ...CONFIGURED, thinking: 'off', thinking_refused_at: '2026-12-02T11:00:00Z' },
      { 'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: GLM }) } },
    )
    expect(await screen.findByText('gpt-x refused its thinking setting.')).toBeVisible()
    await userEvent.clear(screen.getByLabelText('Model'))
    await userEvent.type(screen.getByLabelText('Model'), 'other')
    expect(screen.queryByText('gpt-x refused its thinking setting.')).not.toBeInTheDocument()
  })

  it('reports a check that could not start', async () => {
    renderForm(CONFIGURED, {
      'GET /settings/ai/thinking': { body: check({ state: 'done', capabilities: GLM }) },
      'POST /settings/ai/thinking': {
        status: 409,
        body: { detail: 'Vegapunk is already checking glm on this server.' },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Re-check' }))
    expect(await screen.findByText('Vegapunk is already checking glm on this server.')).toBeVisible()
  })

  it('shows nothing until there is a model and a server', async () => {
    renderForm({ ...CONFIGURED, model: '' })
    await screen.findByLabelText('Base URL')
    expect(screen.queryByText(/Test connection to check/)).not.toBeInTheDocument()
  })
})
