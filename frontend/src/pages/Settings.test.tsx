import { cleanup, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, aiSettings, gitHubState, hostPayload, metricsPayload, repo } from '../test-fixtures'
import { ADMIN, renderApp, stubApi, pickOption, selectValue, openOptions } from '../test-utils'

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
async function openTab(name: 'AI provider' | 'Checks' | 'GitHub' | 'General' | 'Limits'): Promise<HTMLElement> {
  await userEvent.click(await screen.findByRole('tab', { name: new RegExp(`^${name}`) }))
  return screen.getByRole('tabpanel', { name: new RegExp(`^${name}`) })
}

describe('Settings', () => {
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
      'General',
      'Limits',
      'Prompts',
    ])
    expect(screen.getAllByRole('tabpanel')).toHaveLength(1) // the other panels are hidden
  })

  it('points to the Prompts page for what the agent is told about the host', async () => {
    settingsPage(CONFIGURED)
    await screen.findByLabelText('Base URL')
    expect(screen.queryByLabelText('Instructions')).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Prompts tab' })).toHaveAttribute('href', '/settings?tab=prompts')
  })

  it('has one Save button, with nothing to save until something changes', async () => {
    settingsPage(CONFIGURED)
    await screen.findByLabelText('Base URL')
    expect(screen.getAllByRole('button', { name: 'Save' })).toHaveLength(1)
    expect(saveButton()).toBeDisabled()
    expect(screen.getByText('Nothing to save.')).toBeVisible()
    await openTab('Checks')
    await openTab('General')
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
    await userEvent.keyboard('{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}')
    expect(screen.getByRole('tab', { name: 'AI provider' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{End}')
    expect(screen.getByRole('tab', { name: 'Prompts' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.keyboard('{Home}{ArrowLeft}')
    expect(screen.getByRole('tab', { name: 'Prompts' })).toHaveAttribute('aria-selected', 'true')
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
    expect(await screen.findByText('Saved.')).toBeVisible()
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
          today: { runs: 3, input_tokens: 12000, output_tokens: 800, cost: 0.0456 },
          week: { runs: 20, input_tokens: 90000, output_tokens: 5000, cost: null },
          by_kind: {},
        },
      },
    })
    const input = await screen.findByLabelText('Price per million input tokens')
    const output = screen.getByLabelText('Price per million output tokens')
    const hint =
      'Optional. With both set, Vegapunk shows what each agent run cost. Find these on your provider\u2019s pricing page. Cached tokens are counted as input, so the cost may be a little high.'
    expect(input).toHaveAccessibleDescription(hint)
    expect(output).toHaveAccessibleDescription(hint)
    const today = await screen.findByRole('region', { name: 'Today (UTC)' })
    expect(within(today).getByText('12,000')).toBeVisible()
    expect(within(today).getByText('$0.0456')).toBeVisible()
    const week = screen.getByRole('region', { name: 'Last 7 days (UTC)' })
    expect(within(week).getByText('90,000')).toBeVisible()
    expect(within(week).getByText('Set both prices to see it.')).toBeVisible()

    await userEvent.type(input, '2.5')
    await userEvent.type(output, '10')
    await userEvent.click(saveButton())
    await screen.findByText('Saved.')
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ price_in: 2.5, price_out: 10 })
  })

  it('refuses a negative price without sending anything', async () => {
    const { sent } = settingsPage(CONFIGURED)
    await userEvent.type(await screen.findByLabelText('Price per million input tokens'), '-1')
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
    expect(screen.getByRole('tab', { name: /General/ })).not.toHaveTextContent('edited')

    await userEvent.click(saveButton())
    expect(await screen.findByText('Saved.')).toBeVisible()
    expect(sent('PUT /settings/ai')).toHaveLength(1)
    expect(sent('PUT /settings/ai')[0]).toMatchObject({ model: 'gpt-y' })
    expect(sent('PUT /settings/checks')).toEqual([{ enabled: true, hour: 5, minute: 30, watch_enabled: true }])
    expect(sent('PUT /settings/display')).toHaveLength(0) // nothing changed there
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
    const { sent } = settingsPage(CONFIGURED, {
      'GET /settings/display': { body: { timezone: null, host_timezone: 'Europe/Berlin', effective: 'Europe/Berlin' } },
    })
    const notes = await screen.findByLabelText('Model')
    await userEvent.type(notes, '-more')
    await userEvent.type(screen.getByLabelText('API key'), 'sk-typed-key-00001')
    const checks = await openTab('Checks')
    // The time first: turning the daily check off disables its time.
    await pickOption(await within(checks).findByLabelText('Time of day'), '5:30')
    await userEvent.click(within(checks).getByRole('switch', { name: 'Run a check every day' }))
    const general = await openTab('General')
    await pickOption(within(general).getByLabelText('Time zone'), 'UTC')
    expect(screen.getByText('Unsaved changes in AI provider, Checks and General.')).toBeVisible()

    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(screen.getByText('Nothing to save.')).toBeVisible()
    expect(saveButton()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Reset' })).toBeDisabled()
    expect(selectValue(within(general).getByLabelText('Time zone'))).toBe('')
    for (const tab of screen.getAllByRole('tab')) expect(tab).not.toHaveTextContent('edited')
    const again = await openTab('Checks')
    expect(within(again).getByRole('switch', { name: 'Run a check every day' })).toBeChecked()
    expect(selectValue(within(again).getByLabelText('Time of day'))).toBe('2:0')
    await openTab('AI provider')
    expect(screen.getByLabelText('Model')).toHaveValue('gpt-x')
    expect(screen.getByLabelText('API key')).toHaveValue('')
    for (const route of ['PUT /settings/ai', 'PUT /settings/checks', 'PUT /settings/display']) {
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
    expect(time).toHaveAccessibleDescription('In UTC, the time zone chosen under General.')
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
    expect(await screen.findByText('Saved.')).toBeVisible()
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
      'Once a day the agent reviews every container and the host, and reports what it finds. One request to your AI provider a day.',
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
  const display = (timezone: string | null, host_timezone: string | null) => ({
    timezone,
    host_timezone,
    effective: timezone ?? host_timezone ?? 'UTC',
  })
  const REJECTED = { ...CONFIGURED, key_rejected_at: '2026-11-26T09:42:00Z' }

  it("uses the host's time zone until one is chosen", async () => {
    settingsPage(CONFIGURED, { 'GET /settings/display': { body: display(null, 'Europe/Berlin') } })
    const box = await openTab('General')
    const select = within(box).getByLabelText('Time zone')
    expect(selectValue(select)).toBe('')
    await openOptions(select)
    expect(within(box).getByRole('option', { name: "The host's time zone (Europe/Berlin)" })).toBeInTheDocument()
    expect(within(box).getByRole('option', { name: 'Europe/Paris' })).toBeInTheDocument()
    expect(within(box).getByRole('option', { name: 'UTC' })).toBeInTheDocument()
    expect(select).toHaveAccessibleDescription(/shown in this time zone, now (GMT\+[12]|CES?T)\./)
  })

  it('narrows the time zone list as you type, keeping the chosen zone', async () => {
    settingsPage(CONFIGURED, { 'GET /settings/display': { body: display('UTC', null) } })
    const box = await openTab('General')
    const search = within(box).getByLabelText('Find a time zone')
    await userEvent.type(search, 'new york')
    const zone = within(box).getByLabelText('Time zone')
    const names = (await openOptions(zone)).map((o) => o.textContent)
    expect(names).toEqual(["The host's time zone (not known, so UTC)", 'UTC', 'America/New_York'])
    expect(search).toHaveAccessibleDescription(/: 1 of \d+ shown\.$/)
    expect(selectValue(zone)).toBe('UTC')
  })

  it('says so when the host does not report a time zone', async () => {
    settingsPage(CONFIGURED)
    const box = await openTab('General')
    const zone = within(box).getByLabelText('Time zone')
    await openOptions(zone)
    expect(within(box).getByRole('option', { name: "The host's time zone (not known, so UTC)" })).toBeInTheDocument()
    expect(zone).toHaveAccessibleDescription(/now UTC\./)
  })

  it('changes nothing until Save, then shows every time in the chosen zone', async () => {
    let current = display(null, null)
    const { sent } = settingsPage(REJECTED, {
      'GET /settings/display': () => ({ body: current }),
      'PUT /settings/display': ({ body }) => {
        current = display((body as { timezone: string | null }).timezone, null)
        return { body: current }
      },
    })
    expect(await screen.findByText(/paused since 9:42 AM UTC/)).toBeVisible()
    let box = await openTab('General')
    // Browsers list India's zone under its old or its new name; either is the same zone.
    const zone = within(box).getByLabelText('Time zone')
    await openOptions(zone)
    const india =
      within(box)
        .getByRole('option', { name: /^Asia\/(Kolkata|Calcutta)$/ })
        .getAttribute('data-value') ?? ''
    await pickOption(zone, india)
    expect(sent('PUT /settings/display')).toHaveLength(0)
    expect(screen.getByText(/paused since 9:42 AM UTC/)).toBeVisible()
    expect(screen.getByText('Unsaved changes in General.')).toBeVisible()

    await userEvent.click(saveButton())
    expect(await screen.findByText(/paused since 3:12 PM GMT\+5:30/)).toBeVisible()
    expect(sent('PUT /settings/display')).toEqual([{ timezone: india }])
    // the page was redrawn in the new zone: still on the same tab, and still saying it saved
    expect(await screen.findByText('Saved.')).toBeVisible()
    box = screen.getByRole('tabpanel', { name: 'General' })
    expect(selectValue(within(box).getByLabelText('Time zone'))).toBe(india)
    expect(saveButton()).toBeDisabled()

    // the daily check's time is kept in UTC and shown as it falls in the chosen zone
    const checks = await openTab('Checks')
    const time = await within(checks).findByLabelText('Time of day')
    const times = await openOptions(time)
    expect(within(checks).getByRole('option', { name: '7:30 AM' })).toHaveAttribute('data-value', '2:0')
    expect(within(checks).getByRole('option', { name: '7:00 AM' })).toHaveAttribute('data-value', '1:30')
    expect(times[0]).toHaveTextContent('12:00 AM')
    expect(time).toHaveAccessibleDescription('In GMT+5:30, the time zone chosen under General.')
    await userEvent.keyboard('{Escape}')

    box = await openTab('General')
    await pickOption(within(box).getByLabelText('Time zone'), '')
    await userEvent.click(saveButton())
    expect(await screen.findByText(/paused since 9:42 AM UTC/)).toBeVisible()
    expect(sent('PUT /settings/display')[1]).toEqual({ timezone: null })
  })

  it('keeps a saved zone the browser does not list, and shows why a save failed', async () => {
    settingsPage(CONFIGURED, {
      'GET /settings/display': { body: display('Mars/Olympus_Mons', null) },
      'PUT /settings/display': { status: 422, body: { detail: "That isn't a time zone name, such as Europe/Berlin." } },
    })
    const box = await openTab('General')
    expect(selectValue(within(box).getByLabelText('Time zone'))).toBe('Mars/Olympus_Mons')
    expect(within(box).getByLabelText('Time zone')).toHaveAccessibleDescription(/now UTC\./)
    await pickOption(within(box).getByLabelText('Time zone'), 'UTC')
    await userEvent.click(saveButton())
    expect(await within(box).findByText("That isn't a time zone name, such as Europe/Berlin.")).toBeVisible()
    expect(screen.getByText("Couldn't save General.")).toBeVisible()
  })

  it('shows times in UTC when the setting cannot be read', async () => {
    settingsPage(REJECTED, { 'GET /settings/display': { status: 500, body: { detail: 'boom' } } })
    expect(await screen.findByText(/paused since 9:42 AM UTC/)).toBeVisible()
    expect(within(await openTab('General')).getByLabelText('Time zone')).toBeDisabled()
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
    expect(within(box).queryByRole('button', { name: 'Remove token' })).not.toBeInTheDocument()
    expect(within(box).getByRole('button', { name: 'Add repository' })).toBeDisabled()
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
    await userEvent.click(within(box).getByRole('button', { name: 'Add repository' }))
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
    await userEvent.click(within(box).getByRole('button', { name: 'Add repository' }))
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
    expect(await screen.findByText('Saved.')).toBeVisible()
    expect(sent('PUT /github/token')).toEqual([{ token: 'github_pat_abc1234' }])
    const token = within(box).getByLabelText('GitHub token')
    expect(token).toHaveValue('')
    expect(token).toHaveAttribute('placeholder', 'git••••••••••••1234')
    expect(token).toHaveAccessibleDescription('Saved token. Type a new one to replace it.')

    await userEvent.click(within(box).getByRole('button', { name: 'Remove token' }))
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
    expect(within(box).getByRole('button', { name: 'Add repository' })).toBeDisabled()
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
    await userEvent.click(within(box).getByRole('button', { name: 'Add repository' }))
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
    await userEvent.click(within(box).getByRole('button', { name: 'Add repository' }))
    await vi.waitFor(() => expect(sent('POST /github/repos')).toEqual([{ repo: 'docker/compose' }]))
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
    await userEvent.click(await within(box).findByRole('button', { name: 'Refresh the repository list' }))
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
    await userEvent.click(within(box).getByRole('button', { name: 'Refresh the repository list' }))
    expect(await within(box).findByText("Couldn't reach GitHub.")).toBeVisible()
  })

  it('offers to list repositories when a token is saved but GitHub was never asked', async () => {
    settingsPage(CONFIGURED, {
      'GET /github': { body: gitHubState({ token_saved: true, token_hint: 'git…1234', available: null, repos: [] }) },
      'POST /github/available': { body: { ...WITH_TOKEN, repos: [] } },
    })
    const box = await openTab('GitHub')
    expect((await within(box).findByLabelText('Add a repository')).tagName).toBe('INPUT')
    await userEvent.click(within(box).getByRole('button', { name: 'Refresh the repository list' }))
    await vi.waitFor(() => expect(within(box).getByLabelText('Add a repository')).toHaveRole('combobox'))
  })

  it('has no list and no refresh without a token', async () => {
    settingsPage(CONFIGURED)
    const box = await openTab('GitHub')
    expect((await within(box).findByLabelText('Add a repository')).tagName).toBe('INPUT')
    expect(within(box).queryByRole('button', { name: 'Refresh the repository list' })).not.toBeInTheDocument()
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
