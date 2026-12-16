import { cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, aiSettings, gitHubState, hostPayload, metricsPayload, repo } from '../test-fixtures'
import { ADMIN, renderApp, stubApi, pickOption, selectValue, openOptions } from '../test-utils'

const PRICE_HINT =
  'Optional. With input and output set, Vegapunk shows what each agent run cost. Find these on your provider\u2019s pricing page.'
const CACHED_AS_INPUT =
  'Cached tokens are priced as input while no cached price is set, so the cost may be a little high.'
const CACHED_HINT =
  'Optional. Input tokens your provider served from its cache, usually cheaper. Empty prices them as input.'

function settingsPage(payload: object | (() => object), extra: Parameters<typeof stubApi>[0] = {}, path = '/settings') {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': typeof payload === 'function' ? () => ({ body: payload() }) : { body: payload },
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    ...extra,
  })
  renderApp(path)
  return api
}

const saveButton = () => screen.getByRole('button', { name: 'Save' })

/** Open a tab and give its panel. Only the open tab's panel can be reached. */
async function openTab(name: 'AI provider' | 'Checks' | 'GitHub' | 'Limits'): Promise<HTMLElement> {
  await userEvent.click(await screen.findByRole('tab', { name: new RegExp(`^${name}`) }))
  return screen.getByRole('tabpanel', { name: new RegExp(`^${name}`) })
}

describe('Settings', () => {
  it('holds the usage figures at their size while they load, and says so if they fail', async () => {
    let fail = false
    settingsPage(CONFIGURED, {
      'GET /agent-runs/usage': () => (fail ? { networkError: true } : (new Promise(() => {}) as never)),
    })
    expect(await screen.findByText('Loading usage')).toBeInTheDocument()
    cleanup()
    fail = true
    settingsPage(CONFIGURED, { 'GET /agent-runs/usage': () => ({ networkError: true }) })
    expect(await screen.findByText(/Couldn.t load what the agent used/)).toBeVisible()
  })

  it('loads in the shape of the page: the tab bar over a card', async () => {
    settingsPage(CONFIGURED, { 'GET /settings/ai': () => new Promise(() => {}) as never })
    const loading = await screen.findByText('Loading settings')
    const body = loading.closest('.settings-body') as HTMLElement
    expect(body).toHaveAttribute('aria-busy', 'true')
    expect(body.querySelector('.vp-tablist')).not.toBeNull()
    expect(body.querySelector('.vp-card')).toContainElement(loading)
  })

  it('says what Test connection costs beside it, not only in a tooltip', async () => {
    settingsPage(CONFIGURED)
    const test = await screen.findByRole('button', { name: 'Test connection' })
    expect(test).not.toHaveAttribute('title')
    expect(screen.getByText(/a few short requests, about 2,000 tokens\./)).toBeVisible()
  })

  it('asks before the browser tab closes with unsaved changes, and not otherwise', async () => {
    settingsPage(CONFIGURED)
    const leave = () => {
      const event = new Event('beforeunload', { cancelable: true })
      window.dispatchEvent(event)
      return event.defaultPrevented
    }
    const url = await screen.findByLabelText('Base URL')
    expect(leave()).toBe(false)
    await userEvent.type(url, '/x')
    expect(leave()).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(leave()).toBe(false)
  })

  it('says AI is off when nothing is saved', async () => {
    settingsPage(aiSettings())
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    expect(await screen.findByText('No AI provider connected')).toBeVisible()
    expect(screen.getByText('The agent chat is paused until you connect a provider.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Turn off AI' })).not.toBeInTheDocument()
  })

  it('opens on the AI provider tab with the saved values', async () => {
    settingsPage(CONFIGURED)
    expect(await screen.findByRole('tab', { name: 'AI provider' })).toHaveAttribute('aria-selected', 'true')
    expect(await screen.findByLabelText('Base URL')).toHaveValue('https://api.example.com/v1')
    expect(screen.queryByText('No AI provider connected')).not.toBeInTheDocument()
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
      'AI provider',
      'Checks',
      'GitHub',
      'Web search',
      'Tracing',
      'Limits',
      'Prompts',
      'Access',
    ])
    expect(screen.getAllByRole('tabpanel')).toHaveLength(1) // the other panels are hidden
  })

  it('points to the Prompts page for what the agent is told about the host', async () => {
    settingsPage(CONFIGURED)
    await screen.findByLabelText('Base URL')
    expect(screen.queryByLabelText('Instructions')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Prompts tab' })).toHaveAttribute(
      'href',
      '/settings?tab=prompts&open=about_host',
    )
  })

  it('has one Save button, with nothing to save until something changes', async () => {
    settingsPage(CONFIGURED)
    await screen.findByLabelText('Base URL')
    expect(screen.getAllByRole('button', { name: 'Save' })).toHaveLength(1)
    expect(saveButton()).toBeDisabled()
    expect(screen.getByText('Nothing to save.')).toBeVisible()
    await openTab('Checks')
    await openTab('Limits')
    expect(screen.getAllByRole('button', { name: 'Save' })).toHaveLength(1)
  })

  it('opens the tab named in the address, and moves between tabs with the arrow keys', async () => {
    settingsPage(CONFIGURED, {}, '/settings?tab=checks')
    const checks = await screen.findByRole('tab', { name: 'Checks' })
    expect(checks).toHaveAttribute('aria-selected', 'true')
    checks.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'GitHub' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('tab', { name: 'GitHub' })).toHaveFocus()
    await userEvent.keyboard('{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'AI provider' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{End}')
    expect(screen.getByRole('tab', { name: 'Access' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{Home}{ArrowLeft}')
    expect(screen.getByRole('tab', { name: 'Access' })).toHaveAttribute('aria-selected', 'true')
  })

  it('falls back to the first tab for a tab it does not have', async () => {
    settingsPage(CONFIGURED, {}, '/settings?tab=nope')
    expect(await screen.findByRole('tab', { name: 'AI provider' })).toHaveAttribute('aria-selected', 'true')
  })

  it('shows the rejected-key banner with the time', async () => {
    settingsPage({ ...CONFIGURED, key_rejected_at: '2026-11-26T15:12:00Z' })
    const alert = await screen.findByText('Your AI provider rejected the API key')
    expect(alert).toBeVisible()
    expect(
      screen.getByText(
        'The agent chat has been paused since 3:12 PM UTC. Monitoring keeps working. Save a working key to resume.',
      ),
    ).toBeVisible()
  })

  it('clears the banner after saving a working key', async () => {
    let state: object = { ...CONFIGURED, key_rejected_at: '2026-11-26T15:12:00Z' }
    const { sent } = settingsPage(() => state, {
      'PUT /settings/ai': () => {
        state = CONFIGURED
        return { body: CONFIGURED }
      },
    })
    await screen.findByText('Your AI provider rejected the API key')
    await userEvent.type(screen.getByLabelText('API key'), 'sk-new-key-123456')
    expect(screen.getByRole('tab', { name: /AI provider/ })).toHaveTextContent('edited')
    expect(screen.getByText('Unsaved changes in AI provider.')).toBeVisible()
    await userEvent.click(saveButton())
    await vi.waitFor(() => expect(screen.queryByText('Your AI provider rejected the API key')).not.toBeInTheDocument())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /settings/ai')).toEqual([
      {
        base_url: 'https://api.example.com/v1',
        model: 'gpt-x',
        active: true,
        api_key: 'sk-new-key-123456',
      },
    ])
    expect(screen.getByRole('tab', { name: /AI provider/ })).not.toHaveTextContent('edited')
    expect(saveButton()).toBeDisabled()
  })

  it('still tests the connection and removes the key from the AI provider tab', async () => {
    const { sent } = settingsPage(CONFIGURED, {
      'POST /settings/ai/test': { body: { ok: true, models: ['model-a'] } },
      'PUT /settings/ai': { body: { ...CONFIGURED, key_saved: false, key_hint: null } },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText('Connected. 1 model available.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Remove API key' }))
    // It asks first: nothing is sent until the removal is confirmed.
    const dialog = await screen.findByRole('alertdialog', { name: 'Remove the API key?' })
    expect(sent('PUT /settings/ai')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove API key' }))
    await vi.waitFor(() => expect(sent('PUT /settings/ai')).toHaveLength(1))
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ remove_key: true })
  })

  it('warns when the saved key cannot be read', async () => {
    settingsPage({ ...CONFIGURED, key_unreadable: true })
    expect(await screen.findByText("The saved API key can't be read")).toBeVisible()
  })

  it('has an "Enabled" switch in place of a Turn off button, on while the agent is on', async () => {
    settingsPage(CONFIGURED)
    const toggle = await screen.findByRole('switch', { name: 'Enabled' })
    expect(toggle).toBeChecked()
    expect(toggle).toHaveAccessibleDescription(
      'Off pauses chat, the daily check and investigations, and nothing is sent to your AI provider. These settings are kept.',
    )
    expect(screen.queryByRole('button', { name: /Turn off AI/ })).not.toBeInTheDocument()
    expect(screen.queryByText('The agent is switched off')).not.toBeInTheDocument()
  })

  it('saves optional prices per million tokens, with hints, and shows what the agent used', async () => {
    const { sent } = settingsPage(CONFIGURED, {
      'PUT /settings/ai': ({ body }) => ({ body: { ...CONFIGURED, ...(body as object) } }),
      'GET /agent-runs/usage': {
        body: {
          days_in: 'UTC',
          currency: 'USD',
          since: null,
          today: { runs: 3, input_tokens: 12000, output_tokens: 800, cost: 0.0456 },
          week: { runs: 20, input_tokens: 90000, output_tokens: 5000, cost: null },
          by_kind: {},
        },
      },
    })
    const input = await screen.findByLabelText('Input, per million tokens (USD)')
    const cached = screen.getByLabelText('Cached input, per million tokens (USD)')
    const output = screen.getByLabelText('Output, per million tokens (USD)')
    expect(input).toHaveAccessibleDescription(PRICE_HINT + ' ' + CACHED_AS_INPUT)
    expect(output).toHaveAccessibleDescription(PRICE_HINT + ' ' + CACHED_AS_INPUT)
    expect(cached).toHaveAccessibleDescription(CACHED_HINT)
    const today = await screen.findByRole('region', { name: 'Today (UTC)' })
    expect(within(today).getByText('12,000')).toBeVisible()
    expect(within(today).getByText('$0.0456')).toBeVisible()
    const week = screen.getByRole('region', { name: 'Last 7 days (UTC)' })
    expect(within(week).getByText('90,000')).toBeVisible()
    expect(within(week).getByText('Set the input and output prices to see it.')).toBeVisible()
    expect(screen.queryByText(/^Since /)).not.toBeInTheDocument()

    await userEvent.type(input, '2.5')
    await userEvent.type(output, '10')
    await userEvent.click(saveButton())
    await screen.findAllByText('Settings saved')
    const body = sent('PUT /settings/ai')[0] as Record<string, unknown>
    expect(body).toMatchObject({ price_in: 2.5, price_out: 10, price_cached: null })
    expect(body).not.toHaveProperty('currency')
  })

  it('picks a currency and a cached price, names the currency in the labels, and sends only what changed', async () => {
    const { sent } = settingsPage(CONFIGURED, {
      'PUT /settings/ai': ({ body }) => ({ body: { ...CONFIGURED, ...(body as object) } }),
    })
    const currency = await screen.findByRole('combobox', { name: 'Currency' })
    expect(selectValue(currency)).toBe('USD')
    expect(currency).toHaveAccessibleDescription(
      'Type the prices in this currency, and costs are shown in it. Nothing is converted: changing it or a price re-prices past runs.',
    )
    await pickOption(currency, 'INR')
    const input = screen.getByLabelText('Input, per million tokens (INR)')
    const cached = screen.getByLabelText('Cached input, per million tokens (INR)')
    await userEvent.type(cached, '0.25')
    // With a cached price, cached tokens are no longer said to be priced as input.
    expect(input).toHaveAccessibleDescription(PRICE_HINT)
    await userEvent.click(saveButton())
    await screen.findAllByText('Settings saved')
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ currency: 'INR', price_cached: 0.25 })
  })

  it('refuses a cached price out of range without sending anything', async () => {
    const { sent } = settingsPage(CONFIGURED)
    await userEvent.type(await screen.findByLabelText('Cached input, per million tokens (USD)'), '1001')
    expect(screen.getByText('Enter a price from 0 to 1,000.')).toBeVisible()
    await userEvent.click(saveButton())
    expect(await screen.findByText("Couldn't save AI provider.")).toBeVisible()
    expect(sent('PUT /settings/ai')).toHaveLength(0)
  })

  it('says the totals are unchanged when a reset fails', async () => {
    settingsPage(CONFIGURED, {
      'GET /agent-runs/usage': {
        body: {
          days_in: 'UTC',
          currency: 'USD',
          since: null,
          today: { runs: 1, input_tokens: 10, output_tokens: 1, cost: null },
          week: { runs: 1, input_tokens: 10, output_tokens: 1, cost: null },
          by_kind: {},
        },
      },
      'POST /settings/ai/reset-costs': { status: 409, body: { detail: 'Save the AI provider first.' } },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Reset cost metrics' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Reset cost metrics?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reset cost metrics' }))
    expect(
      await screen.findByText(
        'Couldn\u2019t reset cost metrics. The totals are unchanged. Save the AI provider first.',
      ),
    ).toBeVisible()
  })

  it('shows costs in the chosen currency and since when, and resets cost metrics after asking', async () => {
    const usage = {
      days_in: 'UTC',
      currency: 'INR',
      since: '2026-11-20T09:30:00Z',
      today: { runs: 3, input_tokens: 12000, output_tokens: 800, cost: 12.5 },
      week: { runs: 20, input_tokens: 90000, output_tokens: 5000, cost: 40 },
      by_kind: {},
    }
    const { sent } = settingsPage(
      { ...CONFIGURED, currency: 'INR', price_in: 1, price_out: 2 },
      {
        'GET /agent-runs/usage': { body: usage },
        'POST /settings/ai/reset-costs': {
          body: {
            ...usage,
            since: '2026-11-25T10:00:00Z',
            today: { runs: 0, input_tokens: 0, output_tokens: 0, cost: 0 },
            week: { runs: 0, input_tokens: 0, output_tokens: 0, cost: 0 },
          },
        },
      },
    )
    const today = await screen.findByRole('region', { name: 'Today (UTC)' })
    expect(within(today).getByText('₹12.50')).toBeVisible()
    expect(screen.getByText(/^Since Nov 20, .*9:30 AM UTC$/)).toHaveClass('usage-since')

    await userEvent.click(screen.getByRole('button', { name: 'Reset cost metrics' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Reset cost metrics?' })
    expect(
      within(dialog).getByText(
        'Usage and cost totals start again from zero, and earlier runs show no cost. Each run\u2019s token counts are kept, and nothing is deleted.',
      ),
    ).toBeVisible()
    expect(sent('POST /settings/ai/reset-costs')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reset cost metrics' }))
    expect((await screen.findAllByText('Cost metrics reset'))[0]).toBeVisible()
    expect(sent('POST /settings/ai/reset-costs')).toHaveLength(1)
    expect(screen.getByText(/^Since Nov 25, .*10:00 AM UTC$/)).toBeVisible()
    expect(within(screen.getByRole('region', { name: 'Today (UTC)' })).getAllByText('₹0.00')).toHaveLength(1)
    // Resetting is not a change for the page's Save.
    expect(screen.queryByText('edited')).not.toBeInTheDocument()
  })

  it('refuses a negative price without sending anything', async () => {
    const { sent } = settingsPage(CONFIGURED)
    await userEvent.type(await screen.findByLabelText('Input, per million tokens (USD)'), '-1')
    expect(screen.getByText('Enter a price from 0 to 1,000.')).toBeVisible()
    await userEvent.click(saveButton())
    expect(await screen.findByText("Couldn't save AI provider.")).toBeVisible()
    expect(sent('PUT /settings/ai')).toHaveLength(0)
  })

  it('switches the agent off with Save, keeping its settings, and on again the same way', async () => {
    let state = CONFIGURED
    const { sent } = settingsPage(() => state, {
      'PUT /settings/ai': ({ body }) => {
        state = { ...CONFIGURED, active: (body as { active: boolean }).active }
        return { body: state }
      },
    })
    const toggle = await screen.findByRole('switch', { name: 'Enabled' })
    await userEvent.click(toggle)
    expect(toggle).not.toBeChecked()
    expect(sent('PUT /settings/ai')).toHaveLength(0) // nothing happens until Save
    expect(screen.getByText('Unsaved changes in AI provider.')).toBeVisible()
    await userEvent.click(saveButton())
    expect(await screen.findByText('The agent is switched off')).toBeVisible()
    expect(sent('PUT /settings/ai')).toEqual([
      {
        base_url: 'https://api.example.com/v1',
        model: 'gpt-x',
        active: false,
      },
    ])
    expect(sent('DELETE /settings/ai')).toHaveLength(0)
    expect(screen.getByLabelText('Base URL')).toHaveValue('https://api.example.com/v1') // nothing was forgotten
    expect(screen.getByRole('switch', { name: 'Enabled' })).not.toBeChecked()

    await userEvent.click(screen.getByRole('switch', { name: 'Enabled' }))
    await userEvent.click(saveButton())
    await vi.waitFor(() => expect(screen.queryByText('The agent is switched off')).not.toBeInTheDocument())
    expect(sent('PUT /settings/ai')[1]).toMatchObject({ active: true })
  })

  it('shows the switch off for an agent that is off, and Reset puts a flipped switch back', async () => {
    settingsPage({ ...CONFIGURED, active: false })
    const toggle = await screen.findByRole('switch', { name: 'Enabled' })
    expect(toggle).not.toBeChecked()
    expect(screen.getByText('The agent is switched off')).toBeVisible()
    await userEvent.click(toggle)
    expect(saveButton()).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(toggle).not.toBeChecked()
    expect(saveButton()).toBeDisabled()
  })

  it('disables the fields under the switch while it is off, as soon as it is flipped', async () => {
    settingsPage({ ...CONFIGURED, models: ['gpt-x', 'gpt-y'], models_fetched_at: '2026-11-28T14:05:00Z' })
    const toggle = await screen.findByRole('switch', { name: 'Enabled' })
    const fields = () => [
      screen.getByLabelText('Base URL'),
      screen.getByLabelText('API key'),
      screen.getByLabelText('Model'),
      screen.getByRole('button', { name: 'Refresh the model list' }),
      screen.getByRole('button', { name: 'Test connection' }),
      screen.getByRole('button', { name: 'Remove API key' }),
    ]
    for (const field of fields()) expect(field).toBeEnabled()
    await userEvent.click(toggle)
    for (const field of fields()) expect(field).toBeDisabled()
    expect(toggle).toBeEnabled()
    expect(saveButton()).toBeEnabled() // switching off is itself a change to save
    await userEvent.click(toggle)
    for (const field of fields()) expect(field).toBeEnabled()
  })

  it('opens with the fields disabled when the agent is saved as off, and Reset keeps them so', async () => {
    settingsPage({ ...CONFIGURED, active: false })
    await screen.findByRole('switch', { name: 'Enabled' })
    expect(screen.getByLabelText('Base URL')).toBeDisabled()
    expect(screen.getByLabelText('Base URL')).toHaveValue('https://api.example.com/v1') // still shown
    await userEvent.click(screen.getByRole('switch', { name: 'Enabled' }))
    expect(screen.getByLabelText('Base URL')).toBeEnabled()
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.getByLabelText('Base URL')).toBeDisabled()
  })

  it('has no switch until a provider is saved', async () => {
    settingsPage(aiSettings())
    await screen.findByLabelText('Base URL')
    expect(screen.queryByRole('switch', { name: 'Enabled' })).not.toBeInTheDocument()
  })

  it('shows a retryable error when settings cannot be loaded', async () => {
    let attempts = 0
    settingsPage(aiSettings(), {
      'GET /settings/ai': () => {
        attempts += 1
        return attempts === 1 ? { networkError: true } : { body: CONFIGURED }
      },
    })
    expect(await screen.findByText("Couldn't load settings")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByLabelText('Base URL')).toBeVisible()
  })

  it('is reachable from the account menu', async () => {
    settingsPage(CONFIGURED, {}, '/')
    await userEvent.click(await screen.findByRole('button', { name: /admin/ }))
    const menu = within(screen.getByRole('list', { name: 'Account' }))
    await userEvent.click(menu.getByRole('link', { name: 'Settings' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
  })
})

describe('Settings: one Save for every tab', () => {
  it('keeps a change while another tab is open, and saves all of them together', async () => {
    let saved = CONFIGURED
    const { sent } = settingsPage(() => saved, {
      'PUT /settings/ai': () => {
        saved = { ...CONFIGURED, model: 'gpt-y' }
        return { body: saved }
      },
      'PUT /settings/checks': { body: { enabled: true, hour: 5, minute: 30, watch_enabled: true } },
    })
    const notes = await screen.findByLabelText('Model')
    await userEvent.clear(notes)
    await userEvent.type(notes, 'gpt-y')
    const checks = await openTab('Checks')
    await pickOption(await within(checks).findByLabelText('Time of day'), '5:30')
    expect(screen.getByText('Unsaved changes in AI provider and Checks.')).toBeVisible()
    expect(screen.getByRole('tab', { name: /AI provider/ })).toHaveTextContent('edited')
    expect(screen.getByRole('tab', { name: /Checks/ })).toHaveTextContent('edited')
    expect(screen.getByRole('tab', { name: /GitHub/ })).not.toHaveTextContent('edited')

    await userEvent.click(saveButton())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /settings/ai')).toHaveLength(1)
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ model: 'gpt-y' })
    expect(sent('PUT /settings/checks')).toEqual([{ enabled: true, hour: 5, minute: 30, watch_enabled: true }])
    await vi.waitFor(() => expect(screen.getByText('Nothing to save.')).toBeVisible())
  })

  it('saves what it can, opens the tab that failed and keeps its change', async () => {
    const { sent } = settingsPage(CONFIGURED, {
      'PUT /settings/ai': { status: 422, body: { detail: 'Enter a model name of 1 to 200 characters.' } },
      'PUT /settings/checks': { body: { enabled: false, hour: 2, minute: 0, watch_enabled: true } },
    })
    const notes = await screen.findByLabelText('Model')
    await userEvent.type(notes, '-more')
    const checks = await openTab('Checks')
    await userEvent.click(await within(checks).findByRole('switch', { name: 'Run a check every day' }))
    await userEvent.click(saveButton())

    expect(await screen.findByText("Couldn't save AI provider.")).toBeVisible()
    // switching tab goes through the address, so it lands a moment after the message
    await vi.waitFor(() =>
      expect(screen.getByRole('tab', { name: /AI provider/ })).toHaveAttribute('aria-selected', 'true'),
    )
    expect(await screen.findByText('Enter a model name of 1 to 200 characters.')).toBeVisible()
    expect(screen.getByLabelText('Model')).toHaveValue('gpt-x-more')
    expect(sent('PUT /settings/checks')).toHaveLength(1)
    expect(screen.getByText('Unsaved changes in AI provider.')).toBeVisible()
  })

  it('puts Save on the right, after Reset', async () => {
    settingsPage(CONFIGURED)
    await screen.findByLabelText('Base URL')
    const actions = saveButton().parentElement as HTMLElement
    expect(actions).toHaveClass('settings-save-actions')
    expect(
      within(actions)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['Reset', 'Save'])
    expect(screen.getByRole('button', { name: 'Reset' })).toBeDisabled()
  })

  it('Reset puts back what is saved in every tab, and sends nothing', async () => {
    const { sent } = settingsPage(CONFIGURED)
    const notes = await screen.findByLabelText('Model')
    await userEvent.type(notes, '-more')
    await userEvent.type(screen.getByLabelText('API key'), 'sk-typed-key-00001')
    const checks = await openTab('Checks')
    // The time first: turning the daily check off disables its time.
    await pickOption(await within(checks).findByLabelText('Time of day'), '5:30')
    await userEvent.click(within(checks).getByRole('switch', { name: 'Run a check every day' }))
    expect(screen.getByText('Unsaved changes in AI provider and Checks.')).toBeVisible()

    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.getByText('Nothing to save.')).toBeVisible()
    expect(saveButton()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reset' })).toBeDisabled()
    for (const tab of screen.getAllByRole('tab')) expect(tab).not.toHaveTextContent('edited')
    const again = await openTab('Checks')
    expect(within(again).getByRole('switch', { name: 'Run a check every day' })).toBeChecked()
    expect(selectValue(within(again).getByLabelText('Time of day'))).toBe('2:0')
    await openTab('AI provider')
    expect(screen.getByLabelText('Model')).toHaveValue('gpt-x')
    expect(screen.getByLabelText('API key')).toHaveValue('')
    for (const route of ['PUT /settings/ai', 'PUT /settings/checks']) {
      expect(sent(route)).toHaveLength(0)
    }
  })

  it('Reset clears a failed save and its message', async () => {
    settingsPage(CONFIGURED, {
      'PUT /settings/checks': { status: 422, body: { detail: 'Hour out of range.' } },
    })
    const checks = await openTab('Checks')
    await pickOption(await within(checks).findByLabelText('Time of day'), '5:0')
    await userEvent.click(saveButton())
    expect(await screen.findByText("Couldn't save Checks.")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.queryByText("Couldn't save Checks.")).not.toBeInTheDocument()
    expect(screen.queryByText('Hour out of range.')).not.toBeInTheDocument()
    expect(selectValue(within(checks).getByLabelText('Time of day'))).toBe('2:0')
  })

  it('undoing a change leaves nothing to save', async () => {
    settingsPage(CONFIGURED)
    const checks = await openTab('Checks')
    const daily = await within(checks).findByRole('switch', { name: 'Run a check every day' })
    await userEvent.click(daily)
    expect(saveButton()).toBeEnabled()
    await userEvent.click(daily)
    expect(saveButton()).toBeDisabled()
  })
})

describe('Settings checks', () => {
  const checks = (
    body: object = { enabled: true, hour: 2, minute: 0, watch_enabled: true },
    extra: Parameters<typeof stubApi>[0] = {},
  ) => settingsPage(CONFIGURED, { 'GET /settings/checks': { body }, ...extra })
  const section = async () => {
    const box = await openTab('Checks')
    await within(box).findAllByRole('switch')
    return box
  }

  it('says who host commands run as, or why they cannot run', async () => {
    const agent = (extra: object) => ({
      'GET /settings/agent': { body: { permission_level: 'ask_first', ...extra } },
    })
    checks(undefined, agent({ host_identity: { user: 'alice', uid: 1000, gid: 1000, home: '/home/alice' } }))
    const box = await section()
    expect(
      await within(box).findByText(
        (_, el) => el?.textContent === 'Host commands run as alice (uid 1000, gid 1000), home /home/alice.',
      ),
    ).toBeVisible()
    cleanup()
    checks(undefined, agent({ host_identity: null, host_reason: "Vegapunk isn't running as root." }))
    const again = await section()
    expect(await within(again).findByText("Host commands can't run: Vegapunk isn't running as root.")).toBeVisible()
    cleanup()
    checks(
      undefined,
      agent({ host_identity: null, host_reason: null, host_root_only: "uid 501 doesn't exist on the host" }),
    )
    const rootOnly = await section()
    expect(
      await within(rootOnly).findByText(
        "Host commands can't run as the user: uid 501 doesn't exist on the host. Root commands still run after you approve them.",
      ),
    ).toBeVisible()
  })

  it('loads the current values', async () => {
    checks({ enabled: true, hour: 14, minute: 30, watch_enabled: false })
    const box = await section()
    expect(within(box).getByRole('switch', { name: 'Run a check every day' })).toBeChecked()
    expect(within(box).getByRole('switch', { name: 'Investigation' })).not.toBeChecked()
    expect(selectValue(within(box).getByLabelText('Time of day'))).toBe('14:30')
  })

  it('offers every half hour, without the time zone in each choice', async () => {
    checks()
    const box = await section()
    const time = within(box).getByLabelText('Time of day')
    const options = await openOptions(time)
    expect(options).toHaveLength(48)
    expect(options.slice(0, 4).map((o) => o.textContent)).toEqual(['12:00 AM', '12:30 AM', '1:00 AM', '1:30 AM'])
    expect(options.at(-1)?.textContent).toBe('11:30 PM')
    expect(within(box).getByRole('option', { name: '2:00 AM' })).toHaveAttribute('data-value', '2:0')
    expect(time).toHaveAccessibleDescription('In UTC, like every time in Vegapunk.')
  })

  it('treats a server that sends no minute as on the hour', async () => {
    checks({ enabled: true, hour: 14, watch_enabled: true })
    expect(selectValue(within(await section()).getByLabelText('Time of day'))).toBe('14:0')
  })

  it('disables the time while the daily switch is off, whatever the watch switch says', async () => {
    checks({ enabled: false, hour: 2, watch_enabled: true })
    const box = await section()
    const time = within(box).getByLabelText('Time of day')
    expect(time).toBeDisabled()
    await userEvent.click(within(box).getByRole('switch', { name: 'Investigation' }))
    expect(time).toBeDisabled()
    await userEvent.click(within(box).getByRole('switch', { name: 'Run a check every day' }))
    expect(time).toBeEnabled()
  })

  it('lists the daily switch and time before the watch switch', async () => {
    checks()
    const box = await section()
    const daily = within(box).getByRole('switch', { name: 'Run a check every day' })
    const watch = within(box).getByRole('switch', { name: 'Investigation' })
    const time = within(box).getByLabelText('Time of day')
    expect(within(box).getAllByRole('switch')).toHaveLength(2)
    expect(daily.compareDocumentPosition(time) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(time.compareDocumentPosition(watch) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('sends watch_enabled false after the watch switch is turned off', async () => {
    const api = checks(undefined, {
      'PUT /settings/checks': { body: { enabled: true, hour: 2, minute: 0, watch_enabled: false } },
    })
    const box = await section()
    const watch = within(box).getByRole('switch', { name: 'Investigation' })
    await userEvent.click(watch)
    expect(watch).not.toBeChecked()
    await userEvent.click(saveButton())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(api.sent('PUT /settings/checks')).toEqual([{ enabled: true, hour: 2, minute: 0, watch_enabled: false }])
  })

  it('shows the server message when saving fails', async () => {
    checks(undefined, { 'PUT /settings/checks': { status: 422, body: { detail: 'Hour out of range.' } } })
    const box = await section()
    await pickOption(within(box).getByLabelText('Time of day'), '5:0')
    await userEvent.click(saveButton())
    expect(await within(box).findByText('Hour out of range.')).toBeVisible()
    expect(screen.getByText("Couldn't save Checks.")).toBeVisible()
    expect(selectValue(within(box).getByLabelText('Time of day'))).toBe('5:0')
  })

  it('explains what each switch does', async () => {
    checks()
    const box = await section()
    // each switch says what it does and what it costs, as its own description
    expect(within(box).getByRole('switch', { name: 'Run a check every day' })).toHaveAccessibleDescription(
      'Once a day the agent reviews every container and the host, and reports what it finds. One agent run a day, which can make up to 60 requests to your AI provider (see the Limits tab).',
    )
    expect(within(box).getByRole('switch', { name: 'Investigation' })).toHaveAccessibleDescription(
      /^When a container crashes, .* by default at most 100 investigations a day, .*\(Limits tab\)\. Off, findings are still raised, without a diagnosis\.$/i,
    )
    expect(within(box).queryByText(/background watch/i)).not.toBeInTheDocument()
  })

  it('retries loading the checks from their own tab', async () => {
    let calls = 0
    settingsPage(CONFIGURED, {
      'GET /settings/checks': () =>
        ++calls === 1
          ? { status: 500, body: { detail: 'nope' } }
          : { body: { enabled: true, hour: 2, watch_enabled: true } },
    })
    const box = await openTab('Checks')
    await userEvent.click(await within(box).findByRole('button', { name: 'Try again' }))
    expect(await within(box).findByRole('switch', { name: 'Run a check every day' })).toBeChecked()
    expect(calls).toBe(2)
  })
})

describe('Settings time zone', () => {
  it('has no time zone setting: every time is UTC', async () => {
    const { sent } = settingsPage(CONFIGURED, {}, '/settings?tab=general')
    expect(await screen.findByRole('tab', { name: 'AI provider' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('tab', { name: /General/ })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('Time zone')).not.toBeInTheDocument()
    expect(sent('GET /settings/display')).toHaveLength(0)
  })
})

describe('Settings GitHub', () => {
  it('explains the optional token and says when nothing is linked', async () => {
    settingsPage(CONFIGURED)
    const box = await openTab('GitHub')
    const token = await within(box).findByLabelText('GitHub token')
    expect(token).toHaveAttribute('type', 'password')
    expect(token).toHaveAccessibleDescription(
      /^Optional\. Without one, only public repositories can be read, at 60 requests an hour\./,
    )
    expect(within(box).getByText('No repositories are linked yet.')).toBeVisible()
    expect(within(box).queryByRole('button', { name: 'Remove GitHub token' })).not.toBeInTheDocument()
    expect(within(box).getByRole('button', { name: 'Add' })).toBeDisabled()
  })

  it('lists linked repositories with their release and containers', async () => {
    settingsPage(CONFIGURED, {
      'GET /github': {
        body: gitHubState({
          repos: [
            { ...repo(), containers: ['web', 'web-2'] },
            {
              ...repo({ id: 2, owner: 'acme', name: 'api', url: 'https://github.com/acme/api', description: null }),
              latest: null,
              private: true,
              error: "GitHub's request limit is used up.",
              containers: [],
            },
          ],
        }),
      },
    })
    const box = await openTab('GitHub')
    const list = await within(box).findByRole('list', { name: 'Linked repositories' })
    const [web, api] = within(list).getAllByRole('listitem')
    expect(within(web).getByRole('link', { name: 'Acme/Web' })).toHaveAttribute('href', 'https://github.com/Acme/Web')
    expect(web).toHaveTextContent('The web app')
    expect(web).toHaveTextContent('Latest release v2.1.0, Nov 20 · Linked to web, web-2')
    expect(within(web).getByRole('link', { name: 'web-2' })).toHaveAttribute('href', '/containers/web-2')
    expect(api).toHaveTextContent('acme/api (private)')
    expect(api).toHaveTextContent('No release published · Not linked to a container')
    expect(api).toHaveTextContent("Last check failed: GitHub's request limit is used up.")
  })

  it('adds a repository at once, without Save, and clears the box', async () => {
    const { sent } = settingsPage(CONFIGURED, { 'POST /github/repos': { status: 201, body: gitHubState() } })
    const box = await openTab('GitHub')
    await userEvent.type(await within(box).findByLabelText('Add a repository'), ' acme/web ')
    await userEvent.click(within(box).getByRole('button', { name: 'Add' }))
    expect(await within(box).findByRole('link', { name: 'Acme/Web' })).toBeVisible()
    expect(sent('POST /github/repos')).toEqual([{ repo: 'acme/web' }])
    expect(within(box).getByLabelText('Add a repository')).toHaveValue('')
    expect(saveButton()).toBeDisabled()
  })

  it('shows why a repository could not be added and keeps what was typed', async () => {
    settingsPage(CONFIGURED, {
      'POST /github/repos': {
        status: 422,
        body: {
          detail: "GitHub has no such repository, or it can't be read. A private repository needs a GitHub token.",
        },
      },
    })
    const box = await openTab('GitHub')
    await userEvent.type(await within(box).findByLabelText('Add a repository'), 'acme/secret')
    await userEvent.click(within(box).getByRole('button', { name: 'Add' }))
    expect(await within(box).findByText(/A private repository needs a GitHub token\./)).toBeVisible()
    expect(within(box).getByLabelText('Add a repository')).toHaveValue('acme/secret')
  })

  it('checks and removes a repository', async () => {
    let state = gitHubState()
    const { sent } = settingsPage(CONFIGURED, {
      'GET /github': () => ({ body: state }),
      'POST /github/repos/1/check': () => {
        state = gitHubState({
          repos: [{ ...repo(), containers: ['web'], latest: { ...repo().latest!, tag: 'v3.0.0' } }],
        })
        return { body: state }
      },
      'DELETE /github/repos/1': () => {
        state = gitHubState({ repos: [] })
        return { status: 204 }
      },
    })
    const box = await openTab('GitHub')
    await userEvent.click(await within(box).findByRole('button', { name: 'Check Acme/Web now' }))
    expect(await within(box).findByText('v3.0.0')).toHaveClass('vp-mono')
    expect(within(box).getByText('v3.0.0').parentElement).toHaveTextContent(/Latest release v3\.0\.0/)
    await userEvent.click(within(box).getByRole('button', { name: 'Remove Acme/Web' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Remove Acme/Web?' })
    expect(sent('DELETE /github/repos/1')).toHaveLength(0)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove Acme/Web' }))
    expect(await within(box).findByText('No repositories are linked yet.')).toBeVisible()
    expect(sent('DELETE /github/repos/1')).toHaveLength(1)
  })

  it('saves a typed token with the page Save, shows it masked, and can remove it', async () => {
    let state = gitHubState({ repos: [] })
    const { sent } = settingsPage(CONFIGURED, {
      'GET /github': () => ({ body: state }),
      'PUT /github/token': ({ body }) => {
        const token = (body as { token: string | null }).token
        state = gitHubState({ repos: [], token_saved: token !== null, token_hint: token ? 'git…1234' : null })
        return { body: state }
      },
    })
    const box = await openTab('GitHub')
    await userEvent.type(await within(box).findByLabelText('GitHub token'), 'github_pat_abc1234')
    expect(screen.getByText('Unsaved changes in GitHub.')).toBeVisible()
    expect(sent('PUT /github/token')).toHaveLength(0)
    await userEvent.click(saveButton())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /github/token')).toEqual([{ token: 'github_pat_abc1234' }])
    const token = within(box).getByLabelText('GitHub token')
    expect(token).toHaveValue('')
    expect(token).toHaveAttribute('placeholder', 'git••••••••••••1234')
    expect(token).toHaveAccessibleDescription('Saved token. Type a new one to replace it.')

    await userEvent.click(within(box).getByRole('button', { name: 'Remove GitHub token' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Remove the GitHub token?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove GitHub token' }))
    await vi.waitFor(() => expect(sent('PUT /github/token')[1]).toEqual({ token: null }))
    expect(await within(box).findByLabelText('GitHub token')).not.toHaveAttribute('placeholder')
  })

  it('Reset clears a typed token, and a refused token shows why', async () => {
    settingsPage(CONFIGURED, { 'PUT /github/token': { status: 422, body: { detail: "That isn't a GitHub token." } } })
    const box = await openTab('GitHub')
    const token = await within(box).findByLabelText('GitHub token')
    await userEvent.type(token, 'x')
    await userEvent.click(saveButton())
    expect(await within(box).findByText("That isn't a GitHub token.")).toBeVisible()
    expect(screen.getByText("Couldn't save GitHub.")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(token).toHaveValue('')
    expect(within(box).queryByText("That isn't a GitHub token.")).not.toBeInTheDocument()
  })

  const WITH_TOKEN = gitHubState({
    token_saved: true,
    token_hint: 'git…1234',
    available: [
      { owner: 'Acme', name: 'Web', private: false },
      { owner: 'acme', name: 'api', private: false },
      { owner: 'acme', name: 'secret', private: true },
    ],
    available_fetched_at: '2026-11-30T14:05:00Z',
  })

  it('offers the repositories the token can read, without the ones already linked', async () => {
    settingsPage(CONFIGURED, { 'GET /github': { body: WITH_TOKEN } })
    const box = await openTab('GitHub')
    const select = await within(box).findByLabelText('Add a repository')
    expect(select).toHaveRole('combobox')
    expect((await openOptions(select)).map((o) => o.textContent)).toEqual([
      'Choose a repository',
      'acme/api',
      'acme/secret (private)',
      'Other…',
    ])
    expect(select).toHaveAccessibleDescription(
      'The repositories your token can read, listed by GitHub on Nov 30, 2:05 PM UTC. Other… takes any public repository by name.',
    )
    expect(within(box).getByRole('button', { name: 'Add' })).toBeDisabled()
    expect(within(box).queryByLabelText('Repository name')).not.toBeInTheDocument()
  })

  it('adds the picked repository and returns the list to its start', async () => {
    let state = WITH_TOKEN
    const { sent } = settingsPage(CONFIGURED, {
      'GET /github': () => ({ body: state }),
      'POST /github/repos': () => {
        const api = {
          ...repo({ id: 2, owner: 'acme', name: 'api', url: 'https://github.com/acme/api' }),
          containers: [],
        }
        state = { ...WITH_TOKEN, repos: [...WITH_TOKEN.repos, api] }
        return { status: 201, body: state }
      },
    })
    const box = await openTab('GitHub')
    await pickOption(await within(box).findByLabelText('Add a repository'), 'acme/api')
    await userEvent.click(within(box).getByRole('button', { name: 'Add' }))
    expect(await within(box).findByRole('link', { name: 'acme/api' })).toBeVisible()
    expect(sent('POST /github/repos')).toEqual([{ repo: 'acme/api' }])
    const select = within(box).getByLabelText('Add a repository')
    expect(selectValue(select)).toBe('')
    expect((await openOptions(select)).map((o) => o.textContent)).not.toContain('acme/api')
  })

  it('takes a repository that is not listed under "Other…"', async () => {
    const { sent } = settingsPage(CONFIGURED, {
      'GET /github': { body: WITH_TOKEN },
      'POST /github/repos': { status: 201, body: WITH_TOKEN },
    })
    const box = await openTab('GitHub')
    await pickOption(await within(box).findByLabelText('Add a repository'), 'Other…')
    await userEvent.type(within(box).getByLabelText('Repository name'), 'docker/compose')
    await userEvent.click(within(box).getByRole('button', { name: 'Add' }))
    await vi.waitFor(() => expect(sent('POST /github/repos')).toEqual([{ repo: 'docker/compose' }]))
  })

  it('puts Refresh list by the Repositories heading and Add beside the field it adds from', async () => {
    settingsPage(CONFIGURED, { 'GET /github': { body: WITH_TOKEN } })
    const box = await openTab('GitHub')
    const select = await within(box).findByLabelText('Add a repository')
    const heading = within(box).getByRole('heading', { name: 'Repositories' })
    const refresh = within(box).getByRole('button', { name: 'Refresh list' })
    expect(refresh).toHaveClass('vp-btn-quiet')
    expect(heading.parentElement).toContainElement(refresh)
    const add = within(box).getByRole('button', { name: 'Add' })
    expect(add.closest('.settings-repo-row')).toContainElement(select)
    // Other… swaps in the name field, and Add follows it to its row.
    await pickOption(select, 'Other…')
    const name = within(box).getByLabelText('Repository name')
    const row = within(box).getByRole('button', { name: 'Add' }).closest('.settings-repo-row')
    expect(row).toContainElement(name)
    expect(row).not.toContainElement(within(box).getByLabelText('Add a repository'))
  })

  it('refreshes the list on demand', async () => {
    let state = WITH_TOKEN
    const { sent } = settingsPage(CONFIGURED, {
      'GET /github': () => ({ body: state }),
      'POST /github/available': () => {
        state = {
          ...WITH_TOKEN,
          available: [...WITH_TOKEN.available!, { owner: 'acme', name: 'new', private: false }],
          available_fetched_at: '2026-12-01T09:30:00Z',
        }
        return { body: state }
      },
    })
    const box = await openTab('GitHub')
    await userEvent.click(await within(box).findByRole('button', { name: 'Refresh list' }))
    const select = within(box).getByLabelText('Add a repository')
    await vi.waitFor(() => expect(select).toHaveAccessibleDescription(/listed by GitHub on Dec 1, 9:30 AM UTC/))
    expect((await openOptions(select)).map((o) => o.textContent)).toContain('acme/new')
    expect(sent('POST /github/available')).toHaveLength(1)
  })

  it('says so when every listed repository is linked, and why a refresh failed', async () => {
    settingsPage(CONFIGURED, {
      'GET /github': { body: { ...WITH_TOKEN, available: [{ owner: 'acme', name: 'web', private: false }] } },
      'POST /github/available': { status: 422, body: { detail: "Couldn't reach GitHub." } },
    })
    const box = await openTab('GitHub')
    const select = await within(box).findByLabelText('Add a repository')
    expect((await openOptions(select)).map((o) => o.textContent)).toEqual([
      'Every listed repository is linked',
      'Other…',
    ])
    await userEvent.click(within(box).getByRole('button', { name: 'Refresh list' }))
    expect(await within(box).findByText("Couldn't reach GitHub.")).toBeVisible()
  })

  it('offers to list repositories when a token is saved but GitHub was never asked', async () => {
    settingsPage(CONFIGURED, {
      'GET /github': { body: gitHubState({ token_saved: true, token_hint: 'git…1234', available: null, repos: [] }) },
      'POST /github/available': { body: { ...WITH_TOKEN, repos: [] } },
    })
    const box = await openTab('GitHub')
    expect((await within(box).findByLabelText('Add a repository')).tagName).toBe('INPUT')
    await userEvent.click(within(box).getByRole('button', { name: 'List my repositories' }))
    await vi.waitFor(() => expect(within(box).getByLabelText('Add a repository')).toHaveRole('combobox'))
  })

  it('has no list and no refresh without a token', async () => {
    settingsPage(CONFIGURED)
    const box = await openTab('GitHub')
    expect((await within(box).findByLabelText('Add a repository')).tagName).toBe('INPUT')
    expect(within(box).queryByRole('button', { name: 'Refresh list' })).not.toBeInTheDocument()
    expect(within(box).queryByRole('button', { name: 'List my repositories' })).not.toBeInTheDocument()
  })

  it('retries loading from its own tab', async () => {
    let calls = 0
    settingsPage(CONFIGURED, {
      'GET /github': () => (++calls === 1 ? { status: 500, body: { detail: 'nope' } } : { body: gitHubState() }),
    })
    const box = await openTab('GitHub')
    await userEvent.click(await within(box).findByRole('button', { name: 'Try again' }))
    expect(await within(box).findByRole('link', { name: 'Acme/Web' })).toBeVisible()
  })
})

describe('Settings agent permission level', () => {
  it('shows the level with its hint, and saves a change with the page', async () => {
    const api = settingsPage(CONFIGURED, {
      'PUT /settings/agent': { body: { permission_level: 'auto_fix' } },
    })
    const checks = await openTab('Checks')
    const level = await within(checks).findByLabelText('Agent permission level')
    expect(selectValue(level)).toBe('ask_first')
    expect(level).toHaveAccessibleDescription(
      'Ask first: the agent proposes fixes and nothing changes until you approve each one.',
    )
    await pickOption(level, 'auto_fix')
    expect(level).toHaveAccessibleDescription(
      'Auto-fix: a fix that only starts or restarts a container runs on its own, and its tool refuses anything else. Stopping, updating and cleaning up always ask.',
    )
    await userEvent.click(saveButton())
    await vi.waitFor(() => expect(api.sent('PUT /settings/agent')).toEqual([{ permission_level: 'auto_fix' }]))
    expect(api.sent('PUT /settings/checks')).toHaveLength(0)
  })
})
