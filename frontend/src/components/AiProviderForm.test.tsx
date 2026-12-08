import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'

import { AuthProvider } from '../auth/AuthProvider'
import { CONFIGURED, aiSettings } from '../test-fixtures'
import { ADMIN, stubApi, pickOption, openOptions, selectValue } from '../test-utils'
import type { AiSettings } from '../types'
import { AiProviderForm } from './AiProviderForm'

const BASE = {
  'GET /setup/status': { body: { admin_created: true } },
  'GET /me': { body: ADMIN },
}

function renderForm(initial: AiSettings, routes: Parameters<typeof stubApi>[0] = {}, extra = {}) {
  const api = stubApi({ ...BASE, ...routes })
  const onSaved = vi.fn()
  render(
    <MemoryRouter>
      <AuthProvider>
        <AiProviderForm initial={initial} onSaved={onSaved} {...extra} />
      </AuthProvider>
    </MemoryRouter>,
  )
  return { ...api, onSaved }
}

/** Settings whose provider has already listed its models. */
const LISTED: AiSettings = {
  ...CONFIGURED,
  models: ['model-a', 'model-b'],
  models_fetched_at: '2026-11-28T14:05:00Z',
}

const field = (name: string) => screen.findByLabelText(name)

describe('AiProviderForm', () => {
  it('shows the saved key masked in the field and never as a value', async () => {
    renderForm({ ...CONFIGURED, key_hint: 'sk-…1234' })
    const key = await field('API key')
    expect(key).toHaveValue('')
    expect(key).toHaveAttribute('type', 'password')
    expect(key).toHaveAttribute('placeholder', 'sk-••••••••••••1234')
    expect(key).toHaveAccessibleDescription('Saved key. Type a new one to replace it.')
    expect(screen.getByRole('button', { name: 'Remove API key' })).toBeVisible()
  })

  it('starts with the saved base URL, model and no instructions', async () => {
    renderForm(CONFIGURED)
    expect(await field('Base URL')).toHaveValue('https://api.example.com/v1')
    expect(screen.getByLabelText('Model')).toHaveValue('gpt-x')
    expect(screen.queryByLabelText('Instructions')).not.toBeInTheDocument()
  })

  it('has a different hint and no Remove key when no key is saved', async () => {
    renderForm(aiSettings())
    expect(await field('API key')).toHaveAccessibleDescription('Leave blank for a server that needs no key.')
    expect(screen.queryByRole('button', { name: 'Remove API key' })).not.toBeInTheDocument()
  })

  it('tests the connection and offers the models it found', async () => {
    const { sent } = renderForm(CONFIGURED, {
      'POST /settings/ai/test': { body: { ok: true, models: ['model-a', 'model-b'] } },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText('Connected. 2 models available.')).toBeVisible()
    expect(sent('POST /settings/ai/test')).toEqual([{ base_url: 'https://api.example.com/v1', api_key: null }])
    const model = screen.getByLabelText('Model')
    expect(model).toHaveRole('combobox')
    expect((await openOptions(model)).map((o) => o.textContent)).toContain('model-a')
    // the saved model is not one the server lists, so it stays as a typed name under "Other…"
    expect(screen.getByRole('option', { name: 'Other…' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByLabelText('Model name')).toHaveValue('gpt-x')
  })

  it('masks a short saved key completely, and shows no mask once the URL is changed', async () => {
    renderForm({ ...CONFIGURED, key_hint: '…' })
    const key = await field('API key')
    expect(key).toHaveAttribute('placeholder', '••••••••••••')
    await userEvent.type(screen.getByLabelText('Base URL'), 'x')
    expect(key).not.toHaveAttribute('placeholder')
  })

  it('offers the saved model list without testing, and says when it was fetched', async () => {
    renderForm({ ...LISTED, model: 'model-b' })
    const model = await field('Model')
    expect(model).toHaveRole('combobox')
    expect(selectValue(model)).toBe('model-b')
    expect(model).toHaveAccessibleDescription(
      'Used by chat, the daily check, investigations and fixes. Listed by the server on Nov 28, 2:05 PM UTC.',
    )
    expect(screen.queryByLabelText('Model name')).not.toBeInTheDocument()
  })

  it('lets a model the server does not list be typed under "Other…"', async () => {
    const { sent } = renderForm({ ...LISTED, model: 'model-b' }, { 'PUT /settings/ai': () => ({ body: LISTED }) })
    await pickOption(await field('Model'), 'Other…')
    const name = screen.getByLabelText('Model name')
    expect(name).toHaveValue('')
    await userEvent.type(name, 'my-finetune')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Saved.')
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ model: 'my-finetune' })
    await pickOption(screen.getByLabelText('Model'), 'model-a')
    expect(screen.queryByLabelText('Model name')).not.toBeInTheDocument()
    expect(selectValue(screen.getByLabelText('Model'))).toBe('model-a')
  })

  it('keeps the typed name field while an unlisted saved model is edited', async () => {
    renderForm({ ...LISTED, model: 'gpt-x' })
    const name = await field('Model name')
    await userEvent.clear(name)
    expect(screen.getByLabelText('Model name')).toHaveValue('')
    await userEvent.type(screen.getByLabelText('Model name'), 'model-a')
    expect(screen.getByLabelText('Model name')).toHaveValue('model-a')
    expect(selectValue(screen.getByLabelText('Model'))).toBe(' other')
  })

  it('asks for a choice when a list is saved but no model is', async () => {
    renderForm({ ...LISTED, model: '' })
    const model = await field('Model')
    expect(selectValue(model)).toBe('')
    expect(model).toHaveTextContent('Choose a model')
  })

  it('refreshes the model list', async () => {
    const { sent } = renderForm(
      { ...LISTED, model: 'model-b' },
      {
        'POST /settings/ai/test': {
          body: { ok: true, models: ['model-b', 'model-c'], models_fetched_at: '2026-11-29T09:30:00Z' },
        },
      },
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Refresh the model list' }))
    await screen.findByText(/Nov 29, 9:30 AM UTC/)
    const model = screen.getByLabelText('Model')
    const names = (await openOptions(model)).map((o) => o.textContent)
    expect(names).toContain('model-c')
    expect(names).not.toContain('model-a')
    expect(model).toHaveAccessibleDescription(
      'Used by chat, the daily check, investigations and fixes. Listed by the server on Nov 29, 9:30 AM UTC.',
    )
    expect(sent('POST /settings/ai/test')).toEqual([{ base_url: 'https://api.example.com/v1', api_key: null }])
  })

  it('hides the saved list while the URL is different, and brings it back with the URL', async () => {
    renderForm({ ...LISTED, model: 'model-b' })
    const url = await field('Base URL')
    await userEvent.type(url, 'x')
    expect(screen.getByLabelText('Model').tagName).toBe('INPUT')
    await userEvent.type(url, '{Backspace}')
    expect(screen.getByLabelText('Model')).toHaveRole('combobox')
  })

  it('does not carry "Other…" over to a list from another server', async () => {
    renderForm(
      { ...LISTED, model: 'model-b' },
      { 'POST /settings/ai/test': { body: { ok: true, models: ['model-z'], models_fetched_at: null } } },
    )
    await pickOption(await field('Model'), 'Other…')
    const url = screen.getByLabelText('Base URL')
    await userEvent.clear(url)
    await userEvent.type(url, 'https://other.example.com/v1')
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    await screen.findByText('Connected. 1 model available.')
    expect(selectValue(screen.getByLabelText('Model'))).toBe('')
    expect(screen.getByLabelText('Model')).toHaveTextContent('Choose a model')
    expect(screen.queryByLabelText('Model name')).not.toBeInTheDocument()
  })

  it('falls back to a text box when the server lists no models', async () => {
    renderForm({ ...LISTED, models: [] })
    expect((await field('Model')).tagName).toBe('INPUT')
    expect(screen.queryByRole('button', { name: 'Refresh the model list' })).not.toBeInTheDocument()
  })

  it('says "1 model" for one', async () => {
    renderForm(CONFIGURED, { 'POST /settings/ai/test': { body: { ok: true, models: ['only-one'] } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText('Connected. 1 model available.')).toBeVisible()
  })

  it('sends the typed key when testing', async () => {
    const { sent } = renderForm(aiSettings(), { 'POST /settings/ai/test': { body: { ok: true, models: [] } } })
    await userEvent.type(await field('API key'), 'sk-typed-key-00001')
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    await screen.findByText(/Connected\./)
    expect(sent('POST /settings/ai/test')).toEqual([
      { base_url: 'https://api.openai.com/v1', api_key: 'sk-typed-key-00001' },
    ])
  })

  it('shows the server message when the key is rejected or the server is unreachable', async () => {
    let reply: object = { ok: false, code: 'key_rejected', message: 'The server rejected the API key.' }
    renderForm(CONFIGURED, { 'POST /settings/ai/test': () => ({ body: reply }) })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText('The server rejected the API key.')).toBeVisible()
    reply = { ok: false, code: 'unreachable', message: "Couldn't reach https://api.example.com/v1." }
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText("Couldn't reach https://api.example.com/v1.")).toBeVisible()
    expect(screen.queryByText('The server rejected the API key.')).not.toBeInTheDocument()
  })

  it('shows a network failure while testing', async () => {
    renderForm(CONFIGURED, { 'POST /settings/ai/test': { networkError: true } })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText("Couldn't reach the server.")).toBeVisible()
  })

  it('saves base URL and model, never instructions, and sends the key only when one was typed', async () => {
    const { sent, onSaved } = renderForm(CONFIGURED, { 'PUT /settings/ai': () => ({ body: CONFIGURED }) })
    const model = await field('Model')
    await userEvent.clear(model)
    await userEvent.type(model, 'gpt-y')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Saved.')).toBeVisible()
    expect(sent('PUT /settings/ai')).toEqual([{ base_url: 'https://api.example.com/v1', model: 'gpt-y' }])
    expect(onSaved).toHaveBeenCalledWith(CONFIGURED)

    await userEvent.type(screen.getByLabelText('API key'), 'sk-new-key-123456')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await vi.waitFor(() => expect(sent('PUT /settings/ai')).toHaveLength(2))
    expect(sent('PUT /settings/ai')[1]).toMatchObject({ api_key: 'sk-new-key-123456' })
  })

  it('clears the key field after a successful save', async () => {
    renderForm(aiSettings(), { 'PUT /settings/ai': () => ({ body: CONFIGURED }) })
    await userEvent.type(await field('Model'), 'gpt-x')
    await userEvent.type(screen.getByLabelText('API key'), 'sk-new-key-123456')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Saved.')
    expect(screen.getByLabelText('API key')).toHaveValue('')
  })

  it('has no on/off switch and sends none when it is not part of a page with its own Save', async () => {
    const { sent } = renderForm(CONFIGURED, { 'PUT /settings/ai': () => ({ body: CONFIGURED }) })
    await field('Base URL')
    expect(screen.queryByRole('switch')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findByText('Saved.')
    expect(sent('PUT /settings/ai')[0]).not.toHaveProperty('active')
  })

  it('says what to type for the model while no list is known', async () => {
    renderForm(aiSettings())
    expect(await field('Model')).toHaveAccessibleDescription(
      'The model’s name as your server knows it. Test connection lists the ones it offers.',
    )
  })

  it('uses the submit label it is given', async () => {
    renderForm(aiSettings(), {}, { submitLabel: 'Save and continue' })
    expect(await screen.findByRole('button', { name: 'Save and continue' })).toBeVisible()
  })

  it('shows its secondary action', async () => {
    renderForm(aiSettings(), {}, { secondaryAction: <a href="#skip">Skip it</a> })
    expect(await screen.findByRole('link', { name: 'Skip it' })).toBeVisible()
  })

  it('removes the saved key', async () => {
    const { sent, onSaved } = renderForm(CONFIGURED, {
      'PUT /settings/ai': () => ({ body: { ...CONFIGURED, key_saved: false, key_hint: null } }),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Remove API key' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Remove the API key?' })
    expect(sent('PUT /settings/ai')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove API key' }))
    expect(await screen.findByText('Saved.')).toBeVisible()
    expect(sent('PUT /settings/ai')).toEqual([
      {
        base_url: 'https://api.example.com/v1',
        model: 'gpt-x',
        remove_key: true,
      },
    ])
    expect(onSaved).toHaveBeenCalled()
  })

  it('explains that the saved key belongs to the saved URL when the URL is changed', async () => {
    renderForm(CONFIGURED)
    const url = await field('Base URL')
    await userEvent.clear(url)
    await userEvent.type(url, 'https://other.example.com/v1')
    expect(screen.getByLabelText('API key')).toHaveAccessibleDescription(
      'The saved key is for https://api.example.com/v1. Enter the key for this server, or remove it.',
    )
  })

  it('sends no key when testing a different URL', async () => {
    const { sent } = renderForm(CONFIGURED, { 'POST /settings/ai/test': { body: { ok: true, models: [] } } })
    const url = await field('Base URL')
    await userEvent.clear(url)
    await userEvent.type(url, 'https://other.example.com/v1')
    await userEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    await screen.findByText(/Connected\./)
    expect(sent('POST /settings/ai/test')).toEqual([{ base_url: 'https://other.example.com/v1', api_key: null }])
  })

  it('shows the 422 when saving a changed URL without a new key, and keeps what was typed', async () => {
    renderForm(CONFIGURED, {
      'PUT /settings/ai': {
        status: 422,
        body: { detail: 'You changed the Base URL, so enter the API key again, or remove the saved key.' },
      },
    })
    const url = await field('Base URL')
    await userEvent.clear(url)
    await userEvent.type(url, 'https://other.example.com/v1')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(
      await screen.findByText('You changed the Base URL, so enter the API key again, or remove the saved key.'),
    ).toBeVisible()
    expect(screen.getByLabelText('Base URL')).toHaveValue('https://other.example.com/v1')
    expect(screen.queryByText('Saved.')).not.toBeInTheDocument()
  })

  it('shows a network failure while saving, and keeps what was typed', async () => {
    renderForm(CONFIGURED, { 'PUT /settings/ai': { networkError: true } })
    await userEvent.type(await field('API key'), 'sk-new-key-123456')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText("Couldn't reach the server.")).toBeVisible()
    expect(screen.getByLabelText('API key')).toHaveValue('sk-new-key-123456')
  })

  it('disables the buttons while a request is in flight', async () => {
    renderForm(CONFIGURED, { 'POST /settings/ai/test': () => new Promise<never>(() => {}) })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(screen.getByRole('button', { name: /Test connection/ })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Remove API key' })).toBeDisabled()
  })

  it('replaces an old test result when the URL changes', async () => {
    renderForm(CONFIGURED, { 'POST /settings/ai/test': { body: { ok: true, models: ['model-a'] } } })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    await screen.findByText('Connected. 1 model available.')
    await userEvent.type(screen.getByLabelText('Base URL'), 'x')
    expect(screen.queryByText('Connected. 1 model available.')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Model').tagName).toBe('INPUT') // the old list belongs to the old URL
  })
})
