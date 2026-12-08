import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, hostPayload, metricsPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const option = (over: object) => ({
  key: 'x.y',
  name: 'Thing',
  type: 'int',
  value: 5,
  default: 5,
  min: 1,
  max: 100,
  unit: null,
  hint: 'What it does.',
  locked_by_env: false,
  env: null,
  logpose: null,
  ...over,
})

function state(over: object = {}) {
  return {
    path: '/data/settings.toml',
    version: 'v1',
    error: null,
    warnings: [],
    groups: [
      {
        key: 'watch',
        title: 'Investigations',
        options: [
          option({ key: 'watch.per_day', name: 'Investigations a day', value: 20, default: 20, hint: 'The cap.' }),
          option({
            key: 'watch.cooldown',
            name: 'Cooldown',
            type: 'duration',
            value: '6h',
            default: '6h',
            min: null,
            max: null,
            hint: 'Between runs.',
          }),
          option({ key: 'watch.on', name: 'Watch on', type: 'bool', value: true, default: true, hint: 'Switch.' }),
          option({
            key: 'watch.steps',
            name: 'Steps',
            type: 'int_list',
            value: [1, 2],
            default: [1, 2],
            hint: 'A list.',
          }),
        ],
      },
      {
        key: 'capture',
        title: 'Capture',
        options: [
          option({
            key: 'capture.interval',
            name: 'Interval',
            type: 'duration',
            value: '15s',
            default: '30s',
            min: '1s',
            max: '1h',
            hint: 'How often.',
            locked_by_env: true,
            env: 'VEGAPUNK_CAPTURE_INTERVAL',
          }),
        ],
      },
    ],
    ...over,
  }
}

async function limitsPage(options: object, extra: Parameters<typeof stubApi>[0] = {}, path = '/settings?tab=limits') {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': { body: CONFIGURED },
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    'GET /options': { body: options },
    ...extra,
  })
  renderApp(path)
  await screen.findByRole('tab', { name: /^Limits/ })
  return api
}

/** The folded section with this title. */
async function section(title: string) {
  const panel = document.getElementById('settings-panel-limits') as HTMLElement
  const summary = await within(panel).findByText(title, { selector: '.fold-section-title' })
  return summary.closest('details') as HTMLDetailsElement
}

async function openSection(title: string) {
  const details = await section(title)
  if (!details.open) await userEvent.click(details.querySelector('summary') as HTMLElement)
  return details
}

describe('Settings limits', () => {
  it('opens the section a link names, and only that one', async () => {
    const scrolled = vi.fn()
    Element.prototype.scrollIntoView = scrolled
    await limitsPage(state(), {}, '/settings?tab=limits&open=capture')
    await vi.waitFor(async () => expect((await section('Capture')).open).toBe(true))
    expect((await section('Investigations')).open).toBe(false)
    await vi.waitFor(() => expect(scrolled).toHaveBeenCalled())
    expect(scrolled.mock.contexts[0]).toBe(document.getElementById('fold-capture'))
  })

  it('ignores a section the tab does not have', async () => {
    await limitsPage(state(), {}, '/settings?tab=limits&open=nope')
    expect((await section('Capture')).open).toBe(false)
    expect((await section('Investigations')).open).toBe(false)
  })

  it('shows groups, fields, hints, defaults and the file path', async () => {
    await limitsPage(state())
    await openSection('Investigations')
    await openSection('Capture')
    expect(screen.getByText('/data/settings.toml')).toHaveClass('vp-mono')
    expect(screen.getByText('/data/settings.toml').parentElement).toHaveTextContent(/^Saved in \/data\/settings.toml\./)
    expect(screen.getByLabelText('Investigations a day')).toHaveValue(20)
    expect(screen.getByText('The cap. Default: 20.')).toBeVisible()
    expect(screen.getByLabelText('Cooldown')).toHaveValue('6h')
    expect(screen.getByLabelText('Steps')).toHaveValue('1, 2')
    expect(screen.getByRole('switch', { name: 'Watch on' })).toBeChecked()
    expect(screen.getByLabelText('Interval')).toBeDisabled()
    expect(screen.getByText('How often. Set by VEGAPUNK_CAPTURE_INTERVAL; change it there.')).toBeVisible()
  })

  it('labels a duration with no unit and says which units it takes', async () => {
    await limitsPage(state())
    expect(await screen.findByLabelText('Cooldown')).toHaveAccessibleDescription(
      'Between runs. Default: 6h. Takes s, m, h or d.',
    )
  })

  it('sends only changed keys with the version, then reloads', async () => {
    const saved = state({ version: 'v2' })
    const { sent } = await limitsPage(state(), { 'PUT /options': { body: saved } })
    const field = await screen.findByLabelText('Investigations a day')
    await userEvent.clear(field)
    await userEvent.type(field, '10')
    expect(screen.getByRole('tab', { name: /Limits.*edited/ })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /options')).toEqual([{ changes: { 'watch.per_day': 10 }, version: 'v1' }])
  })

  it('shows a size in a readable unit and saves it in bytes', async () => {
    const sized = state({
      groups: [
        {
          key: 'tools',
          title: 'Tools',
          options: [
            option({
              key: 'tools.max_log_bytes',
              name: 'max_log_bytes',
              value: 2_000_000,
              default: 2_000_000,
              min: 10_000,
              max: 50_000_000,
              unit: 'bytes',
              hint: 'Most bytes read.',
            }),
          ],
        },
      ],
    })
    const { sent } = await limitsPage(sized, { 'PUT /options': { body: sized } })
    await openSection('Tools')
    const field = screen.getByLabelText('max_log_bytes')
    expect(field).toHaveValue('2 MB')
    expect(field).toHaveAccessibleDescription(
      'Most bytes read. Default: 2 MB. From 10 KB to 50 MB. Takes KB, MB or GB, like 512 KB; saved in bytes.',
    )
    await userEvent.clear(field)
    await userEvent.type(field, '2000000')
    expect(screen.getByRole('tab', { name: /^Limits/ })).not.toHaveTextContent('edited')
    await userEvent.clear(field)
    await userEvent.type(field, '100 MB')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Enter a size from 10 KB to 50 MB.')).toBeVisible()
    await userEvent.clear(field)
    await userEvent.type(field, '5 mb')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    expect(sent('PUT /options')).toEqual([{ changes: { 'tools.max_log_bytes': 5_000_000 }, version: 'v1' }])
  })

  it('sends a list and a switch as typed values', async () => {
    const { sent } = await limitsPage(state(), { 'PUT /options': { body: state() } })
    const steps = await screen.findByLabelText('Steps')
    await userEvent.clear(steps)
    await userEvent.type(steps, '3, 4')
    await userEvent.click(screen.getByRole('switch', { name: 'Watch on' }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    expect(sent('PUT /options')).toEqual([{ changes: { 'watch.steps': [3, 4], 'watch.on': false }, version: 'v1' }])
  })

  it('puts a field back to its default with Reset', async () => {
    const { sent } = await limitsPage(
      state({
        groups: [
          {
            key: 'watch',
            title: 'Investigations',
            options: [option({ key: 'a.b', name: 'Cap', value: 7, default: 20 })],
          },
        ],
      }),
      { 'PUT /options': { body: state() } },
    )
    const field = await screen.findByLabelText('Cap')
    expect(field).toHaveValue(7)
    await userEvent.click(screen.getByRole('button', { name: 'Reset Cap to its default' }))
    expect(field).toHaveValue(20)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    expect(sent('PUT /options')).toEqual([{ changes: { 'a.b': 20 }, version: 'v1' }])
  })

  it('shows server field errors and opens the tab', async () => {
    await limitsPage(state(), {
      'PUT /options': { status: 422, body: { detail: { 'watch.per_day': 'At most 100.' } } },
    })
    const field = await screen.findByLabelText('Investigations a day')
    await userEvent.type(field, '5')
    await userEvent.click(await screen.findByRole('tab', { name: /^AI provider/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('tab', { name: /^Limits/ })).toHaveAttribute('aria-selected', 'true'))
    expect(await screen.findByText('At most 100.')).toBeVisible()
    expect(screen.getByText("Couldn't save Limits.")).toBeVisible()
  })

  it('blocks a bad duration on the client', async () => {
    const { sent } = await limitsPage(state())
    const field = await screen.findByLabelText('Cooldown')
    await userEvent.clear(field)
    await userEvent.type(field, 'soon')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText(/Use a number with s, m, h or d/)).toBeVisible()
    expect(sent('PUT /options')).toEqual([])
  })

  it('offers a reload when the file changed underneath', async () => {
    const { sent } = await limitsPage(state(), {
      'PUT /options': { status: 409, body: { detail: 'The file changed. Reload.' } },
    })
    await userEvent.type(await screen.findByLabelText('Investigations a day'), '1')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    const alert = await screen.findByText('The file changed. Reload.')
    expect(alert).toBeVisible()
    await userEvent.click(
      within(alert.closest('[role="alert"]') as HTMLElement).getByRole('button', { name: 'Reload the file' }),
    )
    expect(await screen.findByLabelText('Investigations a day')).toHaveValue(20)
    expect(sent('PUT /options')).toHaveLength(1)
    expect(screen.queryByText('The file changed. Reload.')).toBeNull()
  })

  it('keeps the drafts and offers no reload when a save fails for another reason', async () => {
    await limitsPage(state(), { 'PUT /options': { status: 500, body: { detail: 'Disk full.' } } })
    const field = await screen.findByLabelText('Investigations a day')
    await userEvent.type(field, '1')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('Disk full.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Reload the file' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Try again' })).toBeNull()
    expect(field).toHaveValue(201)
  })

  it('shows a broken file and rewrites it with Use these values', async () => {
    const { sent } = await limitsPage(
      state({ error: 'settings.toml: line 3 is not valid.', warnings: ['Unknown key z.'] }),
      {
        'POST /options/overwrite': { body: state() },
      },
    )
    expect(await screen.findByText('settings.toml: line 3 is not valid.')).toBeVisible()
    expect(screen.getByText('Unknown key z.')).toBeVisible()
    expect(
      screen.getByText(
        'Vegapunk is using the values below: the last good ones, or the defaults if the file was already broken when it started. "Use these values" replaces the file with them.',
      ),
    ).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Use these values' }))
    await screen.findByText('Investigations')
    expect(sent('POST /options/overwrite')).toHaveLength(1)
  })

  it('uses sliders for percentages, and sends numbers', async () => {
    const rules = state({
      groups: [
        {
          key: 'rules',
          title: 'Rules',
          options: [
            option({ key: 'rules.high_percent', name: 'high_percent', value: 90, default: 90, unit: 'percent' }),
            option({ key: 'rules.restart_count', name: 'restart_count', value: 3, default: 3 }),
          ],
        },
      ],
    })
    const { sent } = await limitsPage(rules, { 'PUT /options': { body: rules } })
    const high = await screen.findByRole('slider', { name: 'high_percent' })
    expect(high).toHaveAttribute('min', '1')
    expect(high).toHaveAttribute('max', '100')
    expect(high).toHaveAttribute('aria-valuetext', '90%')
    expect(screen.getByRole('spinbutton', { name: 'restart_count' })).toHaveValue(3)
    fireEvent.change(high, { target: { value: '75' } })
    expect(screen.getByRole('tab', { name: /Limits.*edited/ })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    expect(sent('PUT /options')).toEqual([{ changes: { 'rules.high_percent': 75 }, version: 'v1' }])
  })

  it('starts every section folded and says how many settings differ from the default', async () => {
    await limitsPage(state())
    const investigations = await section('Investigations')
    const capture = await section('Capture')
    expect(investigations.open).toBe(false)
    expect(capture.open).toBe(false)
    expect(investigations.querySelector('summary')).toHaveTextContent(/^Investigations$/)
    expect(capture.querySelector('summary')).toHaveTextContent(/^Capture · 1 changed$/)
  })

  it('keeps a section open once a field in it is edited, also after saving', async () => {
    const saved = state({ version: 'v2' })
    await limitsPage(state(), { 'PUT /options': { body: saved } })
    const details = await openSection('Investigations')
    const field = screen.getByLabelText('Investigations a day')
    await userEvent.clear(field)
    await userEvent.type(field, '10')
    expect(details.open).toBe(true)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect((await section('Investigations')).open).toBe(true)
  })

  it('opens a folded section to show an error from the save', async () => {
    const withContext = state({
      groups: [
        ...state().groups,
        {
          key: 'context',
          title: 'Model context (logpose)',
          options: [
            option({
              key: 'context.compact_to',
              name: 'Summarize to',
              type: 'float',
              value: 0.6,
              default: 0.6,
              min: 0.05,
              max: 0.95,
              logpose: 'compaction_target',
            }),
          ],
        },
      ],
    })
    await limitsPage(withContext, {
      'PUT /options': {
        status: 422,
        body: { detail: { 'context.compact_to': 'compact_to must be below compact_at.' } },
      },
    })
    await openSection('Investigations')
    await userEvent.type(screen.getByLabelText('Investigations a day'), '5')
    expect((await section('Model context (logpose)')).open).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('compact_to must be below compact_at.')).toBeVisible()
    const context = await section('Model context (logpose)')
    expect(context.open).toBe(true)
    // It can still be folded by hand once the error has been seen.
    await userEvent.click(context.querySelector('summary') as HTMLElement)
    expect(context.open).toBe(false)
  })

  it('tags a setting passed to logpose and names the argument in its hint', async () => {
    await limitsPage(
      state({
        groups: [
          {
            key: 'chat',
            title: 'Chat',
            options: [
              option({
                key: 'chat.max_steps',
                name: 'Max steps',
                value: 30,
                default: 30,
                logpose: 'max_iterations',
                hint: 'Turns.',
              }),
              option({ key: 'chat.max_lookups', name: 'Max lookups', value: 50, default: 50, hint: 'Lookups.' }),
            ],
          },
        ],
      }),
    )
    await openSection('Chat')
    const steps = screen.getByLabelText('Max steps')
    expect(steps).toHaveAccessibleDescription('Turns. Default: 30. Passed to logpose as max_iterations.')
    const field = steps.closest('.limits-field') as HTMLElement
    expect(within(field).getByText('logpose')).toBeVisible()
    const lookups = screen.getByLabelText('Max lookups').closest('.limits-field') as HTMLElement
    expect(within(lookups).queryByText('logpose')).toBeNull()
  })
})
