import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import type { PromptItem } from '../types'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const KEYS = [
  'about_host',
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

function promptsPage(body = items(), extra: Parameters<typeof stubApi>[0] = {}, path = '/prompts') {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /prompts': { body },
    ...extra,
  })
  renderApp(path)
  return api
}

const saveButton = () => screen.getByRole('button', { name: 'Save' })

describe('Prompts', () => {
  it('is in the account menu', async () => {
    promptsPage(items(), {}, '/')
    await userEvent.click(await screen.findByRole('button', { name: /admin/ }))
    await userEvent.click(within(screen.getByRole('list', { name: 'Account' })).getByRole('link', { name: 'Prompts' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Prompts' })).toBeVisible()
  })

  it('has the tabs, and fields with a hint and a character count', async () => {
    promptsPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'Prompts' })).toBeVisible()
    expect((await screen.findAllByRole('tab')).map((t) => t.textContent)).toEqual([
      'This host',
      'Chat',
      'Checks',
      'Fix proposals',
      'Fix executor',
      'Titles',
    ])
    expect(screen.getByLabelText('About this host', { selector: 'textarea' })).toHaveValue('default about_host')
    expect(screen.getByText('When about_host runs. 18 of 1000 characters.')).toBeVisible()
    await userEvent.click(screen.getByRole('tab', { name: 'Checks' }))
    expect(await screen.findByLabelText('Daily check request')).toHaveValue('default check_request_daily')
    expect(screen.getAllByLabelText('System prompt')).toHaveLength(1)
    expect(screen.getByLabelText(/Request about one finding/)).toBeVisible()
    expect(screen.getByLabelText('Answer request')).toBeVisible()
  })

  it('opens the tab named in the address', async () => {
    promptsPage(items(), {}, '/prompts?tab=title')
    expect(await screen.findByLabelText('Title prompt')).toBeVisible()
    expect(screen.getByRole('tab', { name: 'Titles' })).toHaveAttribute('aria-selected', 'true')
  })

  it('marks an edited tab and a field changed from the default, and Reset to default undoes it', async () => {
    promptsPage(items({ chat: { text: 'mine' } }), {}, '/prompts?tab=chat')
    const field = await screen.findByLabelText('System prompt')
    expect(screen.getByText('Changed from default')).toBeVisible()
    expect(screen.getByRole('tab', { name: /^Chat/ })).not.toHaveTextContent('edited')
    await userEvent.type(field, '!')
    expect(screen.getByRole('tab', { name: /^Chat/ })).toHaveTextContent('edited')
    await userEvent.click(screen.getByRole('button', { name: 'Reset to default' }))
    expect(field).toHaveValue('default chat')
    expect(screen.queryByText('Changed from default')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Reset to default' })).toBeDisabled()
    expect(screen.getByRole('tab', { name: /^Chat/ })).toHaveTextContent('edited') // differs from saved
  })

  it('says what an empty field means', async () => {
    promptsPage()
    const field = await screen.findByLabelText('About this host', { selector: 'textarea' })
    await userEvent.clear(field)
    expect(screen.getByText(/Empty: the agent gets only the data Vegapunk adds\./)).toBeVisible()
  })

  it('saves only what changed, null for a default, and shows the saved result', async () => {
    const { sent } = promptsPage(items({ title: { text: 'mine' } }), {
      'PUT /prompts': { body: items({ about_host: { text: 'Tank.', edited: true } }) },
    })
    const about = await screen.findByLabelText('About this host', { selector: 'textarea' })
    expect(saveButton()).toBeDisabled()
    await userEvent.clear(about)
    await userEvent.type(about, 'Tank.')
    await userEvent.click(screen.getByRole('tab', { name: 'Titles' }))
    await userEvent.click(screen.getByRole('button', { name: 'Reset to default' }))
    await userEvent.click(saveButton())
    expect(await screen.findByText('Saved.')).toBeVisible()
    expect(sent('PUT /prompts')).toEqual([{ changes: { about_host: 'Tank.', title: null } }])
    expect(saveButton()).toBeDisabled()
  })

  it('Reset discards unsaved drafts and sends nothing', async () => {
    const { sent } = promptsPage()
    const about = await screen.findByLabelText('About this host', { selector: 'textarea' })
    await userEvent.type(about, ' more')
    await userEvent.click(screen.getByRole('button', { name: 'Reset' }))
    expect(about).toHaveValue('default about_host')
    expect(saveButton()).toBeDisabled()
    expect(sent('PUT /prompts')).toHaveLength(0)
  })

  it('shows why a save was refused and keeps the draft', async () => {
    promptsPage(items(), { 'PUT /prompts': { status: 422, body: { detail: 'The chat prompt is too long.' } } })
    const about = await screen.findByLabelText('About this host', { selector: 'textarea' })
    await userEvent.type(about, '!')
    await userEvent.click(saveButton())
    expect(await screen.findByText('The chat prompt is too long.')).toBeVisible()
    expect(about).toHaveValue('default about_host!')
    expect(saveButton()).toBeEnabled()
  })

  it('previews with the current drafts, showing the system prompt and the messages', async () => {
    const { sent } = promptsPage(items(), {
      'POST /prompts/preview': { body: { system: 'SYSTEM TEXT', request: 'REQUEST TEXT' } },
    })
    await screen.findByLabelText('About this host', { selector: 'textarea' })
    expect(screen.queryByRole('button', { name: 'Preview' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('tab', { name: 'Fix proposals' }))
    await userEvent.type(screen.getByLabelText('Request'), '!')
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('SYSTEM TEXT')).toBeVisible()
    expect(screen.getByText('REQUEST TEXT')).toBeVisible()
    expect(screen.getByText('Messages sent')).toBeVisible()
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
    await userEvent.click(screen.getByRole('button', { name: 'Close preview' }))
    expect(screen.queryByText('SYSTEM TEXT')).not.toBeInTheDocument()
  })

  it('leaves out the messages when there are none', async () => {
    promptsPage(items(), { 'POST /prompts/preview': { body: { system: 'ONLY SYSTEM', request: null } } })
    await userEvent.click(await screen.findByRole('tab', { name: /^Chat/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Preview' }))
    expect(await screen.findByText('ONLY SYSTEM')).toBeVisible()
    expect(screen.queryByText('Messages sent')).not.toBeInTheDocument()
  })
})
