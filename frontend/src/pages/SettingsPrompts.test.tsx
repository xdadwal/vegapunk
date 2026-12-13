import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, hostPayload, metricsPayload, SOURCE_NEVER } from '../test-fixtures'
import type { PromptItem } from '../types'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const KEYS = [
  'about_host',
  'web',
  'chat',
  'check',
  'check_request_daily',
  'check_request_focus',
  'check_answer',
  'propose',
  'propose_request',
  'propose_answer',
  'fix',
  'fix_request',
  'title',
]

function items(over: Record<string, Partial<PromptItem>> = {}): { items: PromptItem[] } {
  return {
    items: KEYS.map((key) => ({
      key,
      text: `default ${key}`,
      default: `default ${key}`,
      edited: false,
      hint: `When ${key} runs.`,
      max_length: 1000,
      ...over[key],
    })),
  }
}

async function promptsPage(body = items(), extra: Parameters<typeof stubApi>[0] = {}, path = '/settings?tab=prompts') {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': { body: CONFIGURED },
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 30, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    'GET /prompts': { body },
    ...extra,
  })
  renderApp(path)
  await screen.findByRole('tab', { name: /^Prompts/ })
  return api
}

const saveButton = () => screen.getByRole('button', { name: 'Save' })

/** The folding section with this title. */
async function section(title: string) {
  const panel = document.getElementById('settings-panel-prompts') as HTMLElement
  const summary = await within(panel).findByText(title, { selector: '.fold-section-title' })
  return summary.closest('details') as HTMLDetailsElement
}

async function openSection(title: string) {
  const details = await section(title)
  if (!details.open) await userEvent.click(details.querySelector('summary') as HTMLElement)
  return details
}

describe('Settings prompts', () => {
  it('opens the section a link names', async () => {
    Element.prototype.scrollIntoView = vi.fn()
    await promptsPage(items(), {}, '/settings?tab=prompts&open=about_host')
    await vi.waitFor(async () => expect((await section('This host')).open).toBe(true))
    expect((await section('Chat')).open).toBe(false)
  })

  it('is a Settings tab, and the old address leads to it', async () => {
    await promptsPage(items(), {}, '/prompts?tab=chat')
    expect(screen.getByRole('tab', { name: /^Prompts/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: /admin/ }))
    const menu = screen.getByRole('list', { name: 'Account' })
    expect(within(menu).queryByRole('link', { name: 'Prompts' })).not.toBeInTheDocument()
  })

  it('folds each job into a section that says how many prompts differ from the default', async () => {
    await promptsPage(items({ check: { text: 'mine' }, check_answer: { text: 'also mine' } }))
    await section('This host')
    const panel = document.getElementById('settings-panel-prompts') as HTMLElement
    const titles = [...panel.querySelectorAll('.fold-section-title')].map((t) => t.textContent)
    expect(titles).toEqual(['This host', 'Web search', 'Chat', 'Checks', 'Fix proposals', 'Fix executor', 'Titles'])
    const checks = await section('Checks')
    expect(checks.open).toBe(false)
    expect(checks.querySelector('summary')).toHaveTextContent(/^Checks · 2 changed$/)
    expect((await section('Chat')).querySelector('summary')).toHaveTextContent(/^Chat$/)
    await openSection('This host')
    expect(screen.getByLabelText('About this host', { selector: 'textarea' })).toHaveValue('default about_host')
    expect(screen.getByText('When about_host runs. 18 of 1000 characters.')).toBeVisible()
    await openSection('Checks')
    expect(screen.getByLabelText('Daily check request')).toBeVisible()
    expect(screen.getByLabelText(/Request about one finding/)).toBeVisible()
  })

  it('marks the tab edited and a field changed from the default, and Reset to default undoes it', async () => {
    await promptsPage(items({ chat: { text: 'mine' } }))
    const chat = await openSection('Chat')
    const field = within(chat).getByLabelText('System prompt')
    expect(within(chat).getByText('Changed from default')).toBeVisible()
    expect(screen.getByRole('tab', { name: /^Prompts/ })).not.toHaveTextContent('edited')
    await userEvent.type(field, '!')
    expect(screen.getByRole('tab', { name: /^Prompts/ })).toHaveTextContent('edited')
    await userEvent.click(within(chat).getByRole('button', { name: 'Reset to default' }))
    expect(field).toHaveValue('default chat')
    expect(within(chat).queryByText('Changed from default')).not.toBeInTheDocument()
    expect(within(chat).getByRole('button', { name: 'Reset to default' })).toBeDisabled()
    expect(chat.open).toBe(true)
  })

  it('has a Web search section that saves like the others', async () => {
    const { sent } = await promptsPage(items(), {
      'PUT /prompts': { body: items({ web: { text: 'Mine.', edited: true } }) },
    })
    const web = await openSection('Web search')
    const field = within(web).getByLabelText('Web search', { selector: 'textarea' })
    expect(field).toHaveValue('default web')
    await userEvent.clear(field)
    await userEvent.type(field, 'Mine.')
    await userEvent.click(saveButton())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /prompts')).toEqual([{ changes: { web: 'Mine.' } }])
  })

  it('says what an empty field means', async () => {
    await promptsPage()
    await openSection('This host')
    await userEvent.clear(screen.getByLabelText('About this host', { selector: 'textarea' }))
    expect(screen.getByText(/Empty: the agent gets only the data Vegapunk adds\./)).toBeVisible()
  })

  it("saves with the page's Save: only what changed, null for a default", async () => {
    const { sent } = await promptsPage(items({ title: { text: 'mine' } }), {
      'PUT /prompts': { body: items({ about_host: { text: 'Tank.', edited: true } }) },
    })
    expect(saveButton()).toBeDisabled()
    await openSection('This host')
    const about = screen.getByLabelText('About this host', { selector: 'textarea' })
    await userEvent.clear(about)
    await userEvent.type(about, 'Tank.')
    const titles = await openSection('Titles')
    await userEvent.click(within(titles).getByRole('button', { name: 'Reset to default' }))
    await userEvent.click(saveButton())
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(sent('PUT /prompts')).toEqual([{ changes: { about_host: 'Tank.', title: null } }])
    expect(saveButton()).toBeDisabled()
    expect((await section('This host')).open).toBe(true)
  })

  it('Reset puts the drafts back and sends nothing', async () => {
    const { sent } = await promptsPage()
    await openSection('This host')
    const about = screen.getByLabelText('About this host', { selector: 'textarea' })
    await userEvent.type(about, ' more')
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(about).toHaveValue('default about_host')
    expect(saveButton()).toBeDisabled()
    expect(sent('PUT /prompts')).toHaveLength(0)
  })

  it('shows why a save was refused and keeps the draft', async () => {
    await promptsPage(items(), { 'PUT /prompts': { status: 422, body: { detail: 'The chat prompt is too long.' } } })
    await openSection('This host')
    const about = screen.getByLabelText('About this host', { selector: 'textarea' })
    await userEvent.type(about, '!')
    await userEvent.click(saveButton())
    expect(await screen.findByText('The chat prompt is too long.')).toBeVisible()
    expect(screen.getByText("Couldn't save Prompts.")).toBeVisible()
    expect(about).toHaveValue('default about_host!')
    expect(saveButton()).toBeEnabled()
  })

  it('previews a job with the current drafts, showing the system prompt and the messages', async () => {
    const { sent } = await promptsPage(items(), {
      'POST /prompts/preview': { body: { system: 'SYSTEM TEXT', request: 'REQUEST TEXT' } },
    })
    const host = await openSection('This host')
    expect(within(host).queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument()
    const propose = await openSection('Fix proposals')
    await userEvent.type(within(propose).getByLabelText('Request'), '!')
    await userEvent.click(within(propose).getByRole('button', { name: 'Preview' }))
    expect(await within(propose).findByText('SYSTEM TEXT')).toBeVisible()
    expect(within(propose).getByText('REQUEST TEXT')).toBeVisible()
    expect(within(propose).getByText('Messages sent')).toBeVisible()
    expect(sent('POST /prompts/preview')).toEqual([
      {
        task: 'propose',
        texts: {
          about_host: 'default about_host',
          propose: 'default propose',
          propose_request: 'default propose_request!',
          propose_answer: 'default propose_answer',
        },
      },
    ])
    await userEvent.click(within(propose).getByRole('button', { name: 'Close preview' }))
    expect(screen.queryByText('SYSTEM TEXT')).not.toBeInTheDocument()
  })

  it('leaves out the messages when there are none', async () => {
    await promptsPage(items(), { 'POST /prompts/preview': { body: { system: 'ONLY SYSTEM', request: null } } })
    const chat = await openSection('Chat')
    await userEvent.click(within(chat).getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('ONLY SYSTEM')).toBeVisible()
    expect(screen.queryByText('Messages sent')).not.toBeInTheDocument()
  })
})
