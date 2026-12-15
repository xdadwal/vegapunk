import { act, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useNavigate } from 'react-router'

import App from '../App'

import { CONFIGURED, aiSettings, detailPayload, findingDetail, hostPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'
import { LocationProbe } from '../test-probe'
import type { AiSettings, ChatEvent } from '../types'

const CID = 'c'.repeat(32)
const line = (event: ChatEvent) => JSON.stringify(event) + '\n'
const enc = new TextEncoder()
// Stop ignores clicks right after Send (a double-click must not stop the answer)
// Past the half second in which Stop is held back. The test clock (test-setup.ts) follows real
// time only roughly under load, so it is moved on as well.
const later = async () => {
  await new Promise((resolve) => setTimeout(resolve, 550))
  vi.setSystemTime(Date.now() + 550)
}

const ANSWER: ChatEvent[] = [
  { type: 'conversation', id: CID, title: 'Is anything wrong?', finding_id: null },
  { type: 'step', id: 's1', label: 'Read the status of the containers', status: 'running' },
  { type: 'step', id: 's1', label: 'Read the status of the containers', status: 'done' },
  { type: 'text', text: '`db` is ' },
  { type: 'text', text: 'stopped.' },
  { type: 'done', usage: { input_tokens: 10, output_tokens: 5 } },
]

type Options = {
  settings?: AiSettings | (() => AiSettings)
  chat?: Parameters<typeof stubApi>[0][string]
  conversation?: Parameters<typeof stubApi>[0][string]
  extra?: Parameters<typeof stubApi>[0]
}

function agentPage({ settings = CONFIGURED, chat, conversation, extra }: Options = {}, path = '/agent') {
  const routes: Parameters<typeof stubApi>[0] = {
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': typeof settings === 'function' ? () => ({ body: settings() }) : { body: settings },
    'POST /agent/chat': chat ?? { stream: ANSWER.map(line) },
    ...extra,
  }
  if (conversation) routes[`GET /agent/conversations/${CID}`] = conversation
  const api = stubApi(routes)
  const view = renderApp(path, { probe: true })
  return { ...api, view }
}

const composer = () => screen.findByLabelText('Message the agent')
/** The suggested questions shown above an empty chat, in order. */
const suggestions = async () =>
  within(await screen.findByRole('group', { name: 'Suggested' }))
    .getAllByRole('button')
    .map((b) => b.textContent)
const suggestion = async (name: string) =>
  within(await screen.findByRole('group', { name: 'Suggested' })).getByRole('button', { name })

async function ask(text = 'Is anything wrong?') {
  const user = userEvent.setup()
  await user.type(await composer(), text)
  await user.click(screen.getByRole('button', { name: 'Send' }))
  return user
}

function chatCall(fetchMock: ReturnType<typeof stubApi>['fetchMock']) {
  return fetchMock.mock.calls.find(([url]) => url === '/api/agent/chat') as unknown as [string, RequestInit] | undefined
}

describe('Agent page', () => {
  it('says what the chat is for, and that it only reads', async () => {
    agentPage()
    expect(
      await screen.findByText(
        "Chat about this host's containers, logs and metrics · read-only: changes only through fixes you approve",
      ),
    ).toBeVisible()
  })

  it('offers starter questions while the conversation is empty, and sends the one picked', async () => {
    const { fetchMock } = agentPage()
    const starters = await screen.findByRole('group', { name: 'Suggested' })
    expect(
      within(starters)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual([
      'Is anything wrong right now?',
      'What restarted or crashed today?',
      'What uses the most CPU and memory?',
      'How much disk space is left?',
    ])
    await userEvent.click(within(starters).getByRole('button', { name: 'What restarted or crashed today?' }))
    await vi.waitFor(() => expect(chatCall(fetchMock)).toBeDefined())
    expect(JSON.parse(chatCall(fetchMock)![1].body as string)).toMatchObject({
      message: 'What restarted or crashed today?',
    })
    expect(screen.queryByRole('group', { name: 'Suggested' })).not.toBeInTheDocument()
  })

  it('shows the header and the empty thread prompt', async () => {
    agentPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'Agent' })).toBeVisible()
    expect(screen.queryByText(/The agent only reads/)).not.toBeInTheDocument()
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(screen.getByText('Pick a question below, or write your own.')).toBeVisible()
    await composer()
    expect(screen.getByText('Vegapunk is powered by an LLM and can make mistakes.')).toBeVisible()
    expect(screen.getByRole('link', { name: 'History' })).toHaveAttribute('href', '/agent/history')
    expect(screen.getByRole('link', { name: 'History' })).toHaveClass('vp-btn-quiet') // the design's secondary header link
  })

  it('sends a message, shows it, then streams the answer with its steps', async () => {
    const { sent } = agentPage()
    await ask()
    expect(await screen.findByRole('article', { name: 'You' })).toHaveTextContent('Is anything wrong?')
    const answer = await screen.findByRole('article', { name: 'Agent' })
    await vi.waitFor(() => expect(answer).toHaveTextContent('`db` is stopped.'.replace(/`/g, '')))
    const steps = within(answer).getByRole('list', { name: 'Steps' })
    expect(steps).toHaveTextContent('Done: Read the status of the containers')
    expect(within(answer).queryByText('Thinking…')).not.toBeInTheDocument()
    expect(answer).not.toHaveAttribute('aria-busy')
    expect(sent('POST /agent/chat')).toEqual([{ message: 'Is anything wrong?', conversation_id: null }])
    expect(await composer()).toHaveValue('')
    expect(screen.getByRole('button', { name: 'Send' })).not.toHaveTextContent('Send') // the icon alone
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('shows Thinking…, then the text as it streams, with steps as they happen', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    agentPage({ chat: { stream: (c) => void (stream = c) } })
    await ask()
    const answer = await screen.findByRole('article', { name: 'Agent' })
    expect(within(answer).getByText('Thinking…')).toBeVisible()
    expect(answer).toHaveAttribute('aria-busy', 'true')

    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
      stream.enqueue(enc.encode(line({ type: 'step', id: 's', label: 'Read the host', status: 'running' })))
    })
    expect(within(answer).getByText(/Running:/)).toBeVisible()
    expect(within(answer).getByText('Thinking…')).toBeVisible() // steps alone are not an answer

    await act(async () => stream.enqueue(enc.encode(line({ type: 'text', text: 'Partly' }))))
    expect(within(answer).queryByText('Thinking…')).not.toBeInTheDocument()
    expect(answer).toHaveTextContent('Partly')
    expect(answer.querySelector('.vp-caret')).not.toBeNull()

    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } })))
      stream.close()
    })
    expect(answer.querySelector('.vp-caret')).toBeNull()
  })

  it("writes the new conversation's id into the URL", async () => {
    agentPage()
    await ask()
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/agent?c=${CID}`))
  })

  it('continues the same conversation with the next message', async () => {
    const { sent } = agentPage()
    const user = await ask('one')
    await screen.findByRole('button', { name: 'Send' })
    await user.type(await composer(), 'two')
    await user.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(2))
    expect(sent('POST /agent/chat')[1]).toEqual({ message: 'two', conversation_id: CID })
  })

  it('Enter sends and Shift+Enter adds a line', async () => {
    const { sent } = agentPage()
    const user = userEvent.setup()
    await user.type(await composer(), 'one{Shift>}{Enter}{/Shift}two{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toMatchObject({ message: 'one\ntwo' })
  })

  it('refuses an empty or whitespace-only message without calling the API', async () => {
    const { sent } = agentPage()
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Send' }))
    await user.type(await composer(), '   {Enter}')
    expect(sent('POST /agent/chat')).toHaveLength(0)
  })

  it('refuses an over-long message with a clear message, and keeps what was typed', async () => {
    const { sent } = agentPage()
    const box = await composer()
    fireEvent.change(box, { target: { value: 'x'.repeat(4_001) } })
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(box).toHaveAccessibleDescription('Messages can be up to 4,000 characters.')
    expect(box).toHaveValue('x'.repeat(4_001))
    expect(sent('POST /agent/chat')).toHaveLength(0)
    fireEvent.change(box, { target: { value: 'x'.repeat(4_000) } })
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
  })

  it('counts characters, not UTF-16 units, for the limit', async () => {
    const { sent } = agentPage()
    fireEvent.change(await composer(), { target: { value: '\u{1F600}'.repeat(3_000) } })
    await userEvent.click(screen.getByRole('button', { name: 'Send' }))
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
  })

  it('turns Send into Stop and stops the answer, keeping the partial text', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    const { fetchMock } = agentPage({ chat: { stream: (c) => void (stream = c) }, extra: { [STOP]: { status: 204 } } })
    const user = await ask()
    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
      stream.enqueue(enc.encode(line({ type: 'text', text: 'Part of an answer' })))
    })
    expect(await screen.findByText('Part of an answer')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()
    await later()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await vi.waitFor(() => expect(chatCall(fetchMock)![1].signal!.aborted).toBe(true))
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
    expect(screen.getByText('Part of an answer')).toBeVisible()
    expect(screen.getByRole('article', { name: 'Agent' })).not.toHaveAttribute('aria-busy')
    expect(await composer()).toBeEnabled()
  })

  it('says Stopped. when there was nothing to keep', async () => {
    agentPage({
      chat: {
        stream: (c) => c.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null }))),
      },
      extra: { [STOP]: { status: 204 } },
    })
    const user = await ask()
    await screen.findByRole('button', { name: 'Stop' })
    await later()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    expect(await screen.findByText('Stopped.')).toBeVisible()
  })

  it('does not start a second answer while one is being written', async () => {
    const { sent } = agentPage({ chat: { stream: () => {} } })
    const user = await ask('first')
    await screen.findByRole('button', { name: 'Stop' })
    await user.type(await composer(), 'second{Enter}')
    expect(sent('POST /agent/chat')).toHaveLength(1)
  })

  it('keeps the composer and thread usable after an error event', async () => {
    const { sent } = agentPage({
      chat: {
        stream: [
          line({ type: 'conversation', id: CID, title: 't', finding_id: null }),
          line({ type: 'error', code: 'timeout', message: 'The agent took too long to answer.' }),
        ],
      },
    })
    const user = await ask('first')
    expect(await screen.findByText('The agent took too long to answer.')).toBeVisible()
    expect(await composer()).toBeEnabled()
    await user.type(await composer(), 'again{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(2))
  })
})

describe('Agent page: key rejected', () => {
  it('shows the banner and disables the composer after the error event', async () => {
    let rejected = false
    agentPage({
      settings: () => (rejected ? { ...CONFIGURED, key_rejected_at: '2026-11-26T15:12:00Z' } : CONFIGURED),
      chat: () => {
        rejected = true // the provider rejects the key as the answer is asked for
        return {
          stream: [
            line({ type: 'conversation', id: CID, title: 't', finding_id: null }),
            line({ type: 'error', code: 'key_rejected', message: 'Your AI provider rejected the API key.' }),
          ],
        }
      },
    })
    await ask()
    // the persistent banner (its title has no full stop; the answer's own message does)
    const banner = (await screen.findByText('Your AI provider rejected the API key')).closest('.vp-alert')!
    await vi.waitFor(() =>
      expect(banner).toHaveTextContent('Chat is paused since 3:12 PM UTC. Save a working key in Settings.'),
    )
    expect(screen.getByText('Your AI provider rejected the API key.')).toBeVisible() // under the answer
    expect(await composer()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('shows the banner on arrival when settings say so', async () => {
    agentPage({ settings: { ...CONFIGURED, key_rejected_at: '2026-11-26T15:12:00Z' } })
    expect(await screen.findByText('Your AI provider rejected the API key')).toBeVisible()
    expect(await composer()).toBeDisabled()
  })
})

describe('Agent page: AI off', () => {
  it('shows the AI-off state, with a way to Settings and no composer', async () => {
    agentPage({ settings: aiSettings() })
    expect(await screen.findByText('No AI provider connected')).toBeVisible()
    expect(
      screen.getByText('Connect an AI provider to chat with the agent. Monitoring keeps working without it.'),
    ).toBeVisible()
    expect(screen.getByRole('link', { name: 'Open Settings' })).toHaveAttribute('href', '/settings')
    expect(screen.queryByLabelText('Message the agent')).not.toBeInTheDocument()
  })

  it('moves to the AI-off state when the server says so before streaming', async () => {
    let off = false
    agentPage({
      settings: () => (off ? aiSettings() : CONFIGURED),
      chat: () => {
        off = true
        return { status: 409, body: { detail: 'Connect an AI provider first.', code: 'ai_off' } }
      },
    })
    await ask()
    expect(await screen.findByText('No AI provider connected', {}, { timeout: 3_000 })).toBeVisible()
  })
})

describe('Agent page: conversations', () => {
  const STORED = {
    id: CID,
    title: 'Is anything wrong?',
    updated_at: '2026-01-01T12:00:00Z',
    available: true,
    messages: [
      { role: 'user', text: 'Is anything wrong?', steps: [] },
      {
        role: 'assistant',
        text: '`db` is stopped.',
        steps: [{ label: 'Read the status of the containers', status: 'done' }],
      },
    ],
  }

  it("shows the chat's details beside it, and remembers when they are closed", async () => {
    localStorage.setItem('vegapunk.chatDetails', 'open')
    try {
      agentPage(
        {
          conversation: { body: STORED },
          extra: {
            [`GET /agent/conversations/${CID}/details`]: {
              body: {
                answers: 2,
                failed: 0,
                model: 'glm-5.3-flash',
                thinking: null,
                effort: null,
                tokens: { input: 1200, cached: 300, output: 100, reasoning: 0 },
                cost: 0.012,
                priced: true,
                currency: 'USD',
                since: null,
                context: { used: 1500, budget: 64000, compact_at: 0.85 },
                average_seconds: 4,
                tokens_per_second: 12.5,
                title: 'Why is db stopped?',
                first_at: '2026-11-26T15:00:00Z',
                last_at: '2026-11-26T15:05:00Z',
                keep_days: 7,
              },
            },
          },
        },
        `/agent?c=${CID}`,
      )
      const panel = await screen.findByRole('complementary', { name: 'Chat details' })
      expect(await within(panel).findByText('glm-5.3-flash')).toBeVisible()
      // The chat's title leads the About section, before what the chat is about.
      const about = within(panel).getByRole('heading', { level: 3, name: 'About' }).closest('section') as HTMLElement
      expect(within(about).getByText('Title')).toBeVisible()
      expect(within(about).getByText('Why is db stopped?')).toBeVisible()
      expect(within(panel).getByText('$0.012')).toBeVisible()
      expect(within(panel).getByRole('meter', { name: 'Used' })).toHaveAttribute('aria-valuetext', '1.5k of 64k tokens')
      expect(within(panel).getByText('Answers from the last 7 days.')).toBeVisible()
      const hide = screen.getByRole('button', { name: 'Hide chat details' })
      expect(hide).toHaveAttribute('aria-expanded', 'true')
      expect(within(panel).queryByRole('button')).not.toBeInTheDocument()
      await userEvent.click(hide)
      // Still in the page so it can slide out, but hidden from everyone and out of the tab order.
      expect(screen.queryByRole('complementary', { name: 'Chat details' })).not.toBeInTheDocument()
      expect(document.getElementById('agent-panel')).toHaveAttribute('inert')
      const show = screen.getByRole('button', { name: 'Show chat details' })
      expect(show).toHaveAttribute('aria-expanded', 'false')
      expect(localStorage.getItem('vegapunk.chatDetails')).toBe('closed')
      await userEvent.click(show)
      expect(screen.getByRole('complementary', { name: 'Chat details' })).toBeVisible()
      expect(document.getElementById('agent-panel')).not.toHaveAttribute('inert')
    } finally {
      localStorage.removeItem('vegapunk.chatDetails')
    }
  })

  it('names the configured model in the details of a new chat', async () => {
    localStorage.setItem('vegapunk.chatDetails', 'open')
    try {
      agentPage()
      const panel = await screen.findByRole('complementary', { name: 'Chat details' })
      expect(within(panel).getByText(CONFIGURED.model)).toBeVisible()
      expect(within(panel).getByText('Shown after the next answer.')).toBeVisible()
    } finally {
      localStorage.removeItem('vegapunk.chatDetails')
    }
  })

  it('loads and shows a stored conversation from ?c=, and continues it', async () => {
    const { sent } = agentPage({ conversation: { body: STORED } }, `/agent?c=${CID}`)
    expect(await screen.findByRole('article', { name: 'You' })).toHaveTextContent('Is anything wrong?')
    expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('db is stopped.')
    expect(screen.getByRole('list', { name: 'Steps' })).toHaveTextContent('Done: Read the status of the containers')
    await userEvent.type(await composer(), 'And now?{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toEqual({ message: 'And now?', conversation_id: CID })
  })

  it('says when a conversation is gone', async () => {
    agentPage({ conversation: { status: 404, body: { detail: 'That chat no longer exists.' } } }, `/agent?c=${CID}`)
    expect(await screen.findByText('That chat no longer exists.')).toBeVisible()
    expect(await composer()).toBeDisabled()
    expect(screen.getByRole('button', { name: 'New chat' })).toBeVisible()
  })

  it('says when a conversation is no longer available, and starts a new one on request', async () => {
    agentPage({ conversation: { body: { ...STORED, available: false, messages: [] } } }, `/agent?c=${CID}`)
    expect(await screen.findByText('This chat is no longer available. Start a new one.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/)
    expect(await composer()).toBeEnabled()
  })

  it('shows a retryable error when the conversation cannot be loaded', async () => {
    let attempts = 0
    agentPage(
      {
        conversation: () => {
          attempts += 1
          return attempts === 1 ? { networkError: true } : { body: STORED }
        },
      },
      `/agent?c=${CID}`,
    )
    expect(await screen.findByText("Couldn't load this chat")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('article', { name: 'Agent' })).toBeVisible()
  })

  it('New conversation clears the thread and the URL', async () => {
    agentPage()
    const user = await ask()
    await screen.findByText(/stopped\./)
    await user.click(screen.getByRole('button', { name: 'New chat' }))
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/)
  })

  it('does not reload a conversation it has just created', async () => {
    agentPage({ conversation: { body: { ...STORED, messages: [] } } })
    await ask()
    await screen.findByText(/stopped\./)
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`?c=${CID}`))
    expect(screen.getByRole('article', { name: 'You' })).toBeVisible() // not wiped by a reload of an empty history
  })
})

describe('Agent page: failures before streaming', () => {
  it('handles busy: shows why, takes the message back out of the thread and restores it', async () => {
    agentPage({ chat: { status: 409, body: { detail: 'The agent is already answering.', code: 'busy' } } })
    await ask('my question')
    expect(await screen.findByText('The agent is already answering. Wait for it to finish.')).toBeVisible()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    expect(await composer()).toHaveValue('my question')
  })

  it('handles a conversation that no longer exists', async () => {
    agentPage(
      {
        chat: { status: 404, body: { detail: 'That chat no longer exists.' } },
        conversation: {
          body: {
            id: CID,
            title: 't',
            updated_at: '2026-01-01T12:00:00Z',
            available: true,
            messages: [{ role: 'user', text: 'q', steps: [] }],
          },
        },
      },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('article', { name: 'You' })
    await ask('another')
    expect(await screen.findByText('That chat no longer exists.')).toBeVisible()
    expect(screen.getByRole('button', { name: 'New chat' })).toBeVisible()
  })

  it('shows a network failure and keeps the text', async () => {
    agentPage({ chat: { networkError: true } })
    await ask('my question')
    expect(await screen.findByText("Couldn't reach the server.")).toBeVisible()
    expect(await composer()).toHaveValue('my question')
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
  })

  it('shows a connection lost mid-answer under the answer', async () => {
    agentPage({
      chat: {
        stream: (controller) => {
          controller.enqueue(enc.encode(line({ type: 'text', text: 'Half an answ' })))
          // the connection drops after the first bytes have arrived
          setTimeout(() => controller.error(new TypeError('network error')), 30)
        },
      },
    })
    await ask()
    expect(await screen.findByText('The connection was lost.')).toBeVisible()
    expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('Half an answ')
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled()
  })
})

describe('Agent page: safety and wiring', () => {
  it('shows model output as text, never as markup', async () => {
    agentPage({
      chat: {
        stream: [
          line({ type: 'conversation', id: CID, title: 't', finding_id: null }),
          line({ type: 'text', text: '<img src=x onerror=alert(1)> <script>alert(2)</script>' }),
          line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } }),
        ],
      },
    })
    await ask()
    const answer = await screen.findByRole('article', { name: 'Agent' })
    await vi.waitFor(() => expect(answer).toHaveTextContent('<img src=x onerror=alert(1)>'))
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('script')).toBeNull()
  })

  it('shows what the person typed as text too', async () => {
    agentPage()
    await ask('<b>bold</b>')
    expect((await screen.findByRole('article', { name: 'You' })).querySelector('b')).toBeNull()
  })

  it('ends the stream when the page is left', async () => {
    const { fetchMock, view } = agentPage({ chat: { stream: () => {} } })
    await ask()
    await screen.findByRole('button', { name: 'Stop' })
    const signal = chatCall(fetchMock)![1].signal!
    expect(signal.aborted).toBe(false)
    view.unmount()
    expect(signal.aborted).toBe(true)
  })

  it('adds Agent to the navigation', async () => {
    agentPage()
    const nav = await screen.findByRole('navigation', { name: 'Main' })
    const link = within(nav).getByRole('link', { name: 'Agent' })
    expect(link).toHaveAttribute('href', '/agent')
    expect(link).toHaveAttribute('aria-current', 'page')
  })
})

describe('Agent page: review fixes', () => {
  it('shows an empty thread when the Agent link is used while a conversation is open', async () => {
    const stored = {
      id: CID,
      title: 'Old',
      updated_at: '2026-01-01T12:00:00Z',
      available: true,
      messages: [{ role: 'user', text: 'old question', steps: [] }],
    }
    const { sent } = agentPage({ conversation: { body: stored } }, `/agent?c=${CID}`)
    expect(await screen.findByText('old question')).toBeVisible()
    const nav = await screen.findByRole('navigation', { name: 'Main' })
    await userEvent.click(within(nav).getByRole('link', { name: 'Agent' }))
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(screen.queryByText('old question')).not.toBeInTheDocument()
    await userEvent.type(await composer(), 'fresh{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toEqual({ message: 'fresh', conversation_id: null })
  })

  it('does not stop an answer when Send is double-clicked', async () => {
    const { fetchMock } = agentPage({ chat: { stream: () => {} } })
    const box = await composer()
    await userEvent.type(box, 'hello')
    await userEvent.dblClick(screen.getByRole('button', { name: 'Send' }))
    await screen.findByRole('button', { name: 'Stop' })
    expect(chatCall(fetchMock)![1].signal!.aborted).toBe(false)
  })
})

describe('Agent page: the agent switched off', () => {
  it('says the agent is switched off, and where to turn it on', async () => {
    agentPage({ settings: { ...CONFIGURED, active: false } })
    expect(await screen.findByText('The agent is switched off')).toBeVisible()
    expect(screen.getByText(/Turn on “Enabled” in Settings to chat with the agent\./)).toBeVisible()
    expect(screen.getByRole('link', { name: 'Open Settings' })).toHaveAttribute('href', '/settings')
    expect(screen.queryByLabelText('Message the agent')).not.toBeInTheDocument()
  })
})

describe('Agent page: about a host', () => {
  const HOST = { body: hostPayload({ name: 'Mac mini', hostname: 'docker-desktop', conversation_id: null }) }
  const QUESTION = 'How is this host doing, and is there anything I should look at?'

  it('suggests questions about the host, leaves the box empty, names the host and drops the param', async () => {
    const { sent } = agentPage({ extra: { 'GET /hosts/local': HOST } }, '/agent?host=local')
    expect(await suggestions()).toEqual([
      QUESTION,
      'What uses the most CPU and memory?',
      'How much disk space is left?',
      'Is it running hot?',
    ])
    expect(await composer()).toHaveValue('')
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/))
    const about = screen.getByTestId('agent-host')
    expect(about.closest('.agent-panel')).not.toBeNull() // in the chat details panel
    expect(about.closest('.agent-panel')).toHaveTextContent('Host')
    expect(within(about).getByRole('link', { name: 'Mac mini', hidden: true })).toHaveAttribute('href', '/hosts/local')
    expect(document.querySelector('.agent-finding')).toBeNull() // nothing above the chat
    expect(sent('POST /agent/chat')).toHaveLength(0)
  })

  it('opens the conversation the host already has instead', async () => {
    agentPage(
      {
        conversation: {
          body: {
            id: CID,
            title: 'About: Mac mini',
            updated_at: '2026-11-27T15:00:00Z',
            finding_id: null,
            finding_title: null,
            host_key: 'local',
            host_name: null,
            available: true,
            answering: false,
            messages: [{ role: 'user', text: 'Is the disk filling up?', steps: [] }],
          },
        },
        extra: { 'GET /hosts/local': { body: hostPayload({ conversation_id: CID }) } },
      },
      '/agent?host=local',
    )
    expect(await screen.findByText('Is the disk filling up?')).toBeVisible()
    expect(screen.getByTestId('agent-host')).toHaveTextContent('local')
  })

  it('starts the conversation with the host, then continues it like any other', async () => {
    const { sent } = agentPage(
      {
        chat: {
          stream: [
            line({
              type: 'conversation',
              id: CID,
              title: 'About: Mac mini',
              finding_id: null,
              host_key: 'local',
              host_name: 'Mac mini',
            }),
            line({ type: 'text', text: 'It is fine.' }),
            line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } }),
          ],
        },
        extra: {
          'GET /hosts/local': HOST,
          [`GET /agent/conversations/${CID}`]: { status: 404, body: { detail: 'gone' } },
        },
      },
      '/agent?host=local',
    )
    await userEvent.click(await suggestion(QUESTION))
    expect(await screen.findByText('It is fine.')).toBeVisible()
    expect(sent('POST /agent/chat')[0]).toEqual({ message: QUESTION, conversation_id: null, host: 'local' })
    expect(screen.getByTestId('agent-host')).toHaveTextContent('Mac mini')
    await ask('And its disks?')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(2))
    expect(sent('POST /agent/chat')[1]).toEqual({ message: 'And its disks?', conversation_id: CID })
  })

  it('does nothing for a host that does not exist', async () => {
    agentPage({ extra: { 'GET /hosts/nope': { status: 404, body: { detail: 'No such host.' } } } }, '/agent?host=nope')
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(await composer()).toHaveValue('')
    expect(screen.queryByTestId('agent-host')).not.toBeInTheDocument()
  })
})

describe('Agent page: about a container', () => {
  const WEB = { body: detailPayload({ name: 'web' }) }
  const QUESTION = "What's going on with this container, and what should I check first?"

  it('suggests questions about the container, leaves the box empty, sends nothing, and drops the param', async () => {
    const { sent } = agentPage({ extra: { 'GET /containers/web': WEB } }, '/agent?container=web')
    expect(await suggestions()).toEqual([
      QUESTION,
      'Why did it restart or stop?',
      'Are there errors in its recent logs?',
      'Is its CPU and memory use normal?',
    ])
    expect(await composer()).toHaveValue('')
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/))
    expect(sent('POST /agent/chat')).toHaveLength(0)
  })

  it('offers no suggestions while the container is looked up, then only its own', async () => {
    let answer: (reply: typeof WEB) => void = () => {}
    const slow = new Promise<typeof WEB>((resolve) => (answer = resolve))
    agentPage({ extra: { 'GET /containers/web': () => slow } }, '/agent?container=web')
    expect(await screen.findByRole('heading', { level: 1, name: 'Agent' })).toBeVisible()
    expect(screen.queryByRole('group', { name: 'Suggested' })).not.toBeInTheDocument()
    answer(WEB)
    expect(await suggestions()).not.toContain('Is anything wrong right now?')
    expect(await suggestions()).toContain(QUESTION)
  })

  it('shows which container the conversation is about, with a link to it', async () => {
    agentPage({ extra: { 'GET /containers/web': WEB } }, '/agent?container=web')
    const about = await screen.findByTestId('agent-container')
    expect(about.closest('.agent-panel')).not.toBeNull()
    expect(within(about).getByRole('link', { name: 'web', hidden: true })).toHaveAttribute('href', '/containers/web')
    expect(document.querySelector('.agent-finding')).toBeNull()
    expect(screen.queryByTestId('agent-finding')).not.toBeInTheDocument()
  })

  it('opens the conversation the container already has instead', async () => {
    agentPage(
      {
        conversation: {
          body: {
            id: CID,
            title: 'About: web',
            updated_at: '2026-11-27T15:00:00Z',
            finding_id: null,
            finding_title: null,
            container_name: 'web',
            available: true,
            answering: false,
            messages: [{ role: 'user', text: 'Why did it restart?', steps: [] }],
          },
        },
        extra: { 'GET /containers/web': { body: detailPayload({ name: 'web', conversation_id: CID }) } },
      },
      '/agent?container=web',
    )
    expect(await screen.findByText('Why did it restart?')).toBeVisible()
    expect(screen.getByTestId('agent-container')).toHaveTextContent('web')
    expect(await composer()).toHaveValue('')
  })

  it('starts the conversation with the container, then continues it like any other', async () => {
    const { sent } = agentPage(
      {
        chat: {
          stream: [
            line({ type: 'conversation', id: CID, title: 'About: web', finding_id: null, container_name: 'web' }),
            line({ type: 'text', text: 'It is fine.' }),
            line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } }),
          ],
        },
        extra: {
          'GET /containers/web': WEB,
          [`GET /agent/conversations/${CID}`]: { status: 404, body: { detail: 'gone' } },
        },
      },
      '/agent?container=web',
    )
    await userEvent.click(await suggestion(QUESTION))
    expect(await screen.findByText('It is fine.')).toBeVisible()
    expect(sent('POST /agent/chat')[0]).toEqual({ message: QUESTION, conversation_id: null, container: 'web' })
    expect(screen.getByTestId('agent-container')).toHaveTextContent('web')
    await ask('And its memory?')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(2))
    expect(sent('POST /agent/chat')[1]).toEqual({ message: 'And its memory?', conversation_id: CID })
  })

  it('does nothing for a container that does not exist', async () => {
    agentPage(
      { extra: { 'GET /containers/nope': { status: 404, body: { detail: 'No container named nope' } } } },
      '/agent?container=nope',
    )
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(await composer()).toHaveValue('')
    expect(screen.queryByTestId('agent-container')).not.toBeInTheDocument()
  })

  it('says when the container is gone, and keeps the message', async () => {
    agentPage(
      {
        chat: { status: 404, body: { detail: 'That container no longer exists.' } },
        extra: { 'GET /containers/web': WEB },
      },
      '/agent?container=web',
    )
    await userEvent.click(await suggestion(QUESTION))
    expect(await screen.findByRole('alert')).toHaveTextContent('That container no longer exists.')
  })
})

describe('Agent page: about a finding', () => {
  const FINDING = { body: findingDetail({ id: 'f1', title: 'web keeps restarting' }) }
  const QUESTION = "What's going on here, and what should I check first?"

  it('suggests questions about the finding, leaves the box empty, sends nothing, and drops the param', async () => {
    const { sent } = agentPage({ extra: { 'GET /findings/f1': FINDING } }, '/agent?about=f1')
    expect(await suggestions()).toEqual([QUESTION, 'What caused this?', 'Is it still happening?', 'How can I fix it?'])
    expect(await composer()).toHaveValue('')
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/))
    expect(sent('POST /agent/chat')).toHaveLength(0)
  })

  it('shows which finding the conversation is about, with a link to it', async () => {
    agentPage({ extra: { 'GET /findings/f1': FINDING } }, '/agent?about=f1')
    const about = await screen.findByTestId('agent-finding')
    expect(about.closest('.agent-panel')).not.toBeNull()
    expect(within(about).getByRole('link', { name: 'web keeps restarting', hidden: true })).toHaveAttribute(
      'href',
      '/findings/f1',
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('opens the conversation already started about the finding instead', async () => {
    const stored = {
      id: CID,
      title: 'About: web keeps restarting',
      updated_at: '2026-11-26T15:00:00Z',
      finding_id: 7,
      finding_title: 'web keeps restarting',
      available: true,
      messages: [{ role: 'user', text: 'What is wrong with web?', steps: [] }],
    }
    const { sent } = agentPage(
      {
        conversation: { body: stored },
        extra: { 'GET /findings/7': { body: findingDetail({ id: '7', conversation_id: CID }) } },
      },
      '/agent?about=7',
    )
    expect(await screen.findByRole('article', { name: 'You' })).toHaveTextContent('What is wrong with web?')
    expect(screen.getByTestId('location')).toHaveTextContent(`/agent?c=${CID}`)
    expect(await composer()).toHaveValue('')
    expect(screen.getByTestId('agent-finding')).toHaveTextContent('web keeps restarting')
    expect(sent('POST /agent/chat')).toHaveLength(0)
  })

  it('starts the conversation with the finding, then continues it like any other', async () => {
    const { sent } = agentPage(
      {
        chat: {
          stream: [
            line({ type: 'conversation', id: CID, title: 'About: web keeps restarting', finding_id: 7 }),
            line({ type: 'text', text: 'Look at its memory.' }),
            line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } }),
          ],
        },
        extra: { 'GET /findings/7': { body: findingDetail({ id: '7', title: 'web keeps restarting' }) } },
      },
      '/agent?about=7',
    )
    await userEvent.click(await suggestion(QUESTION))
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toEqual({ message: QUESTION, conversation_id: null, finding_id: 7 })
    expect(await screen.findByText('Look at its memory.')).toBeVisible()
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(`/agent?c=${CID}`))
    expect(screen.getByTestId('agent-finding')).toHaveTextContent('web keeps restarting')
    await userEvent.type(await composer(), 'And then?{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(2))
    expect(sent('POST /agent/chat')[1]).toEqual({ message: 'And then?', conversation_id: CID })
  })

  it('says when the finding is gone, and keeps the message', async () => {
    agentPage(
      {
        chat: { status: 404, body: { detail: 'That finding no longer exists.' } },
        extra: { 'GET /findings/7': { body: findingDetail({ id: '7' }) } },
      },
      '/agent?about=7',
    )
    await userEvent.click(await suggestion(QUESTION))
    expect(await screen.findByRole('alert')).toHaveTextContent('That finding no longer exists.')
    expect(await composer()).toHaveValue(QUESTION)
    expect(screen.queryByRole('article', { name: 'You' })).not.toBeInTheDocument()
  })

  it('shows the finding of a stored conversation', async () => {
    const stored = {
      id: CID,
      title: 't',
      updated_at: '2026-11-26T15:00:00Z',
      finding_id: 7,
      finding_title: '<b>web</b> keeps restarting',
      available: true,
      messages: [],
    }
    agentPage({ conversation: { body: stored } }, `/agent?c=${CID}`)
    const about = await screen.findByTestId('agent-finding')
    expect(within(about).getByRole('link', { name: '<b>web</b> keeps restarting', hidden: true })).toHaveAttribute(
      'href',
      '/findings/7',
    )
  })

  it('still links the finding of a stored conversation when its title is unknown', async () => {
    const stored = {
      id: CID,
      title: 't',
      updated_at: '2026-11-26T15:00:00Z',
      finding_id: 7,
      finding_title: null,
      available: true,
      messages: [],
    }
    agentPage({ conversation: { body: stored } }, `/agent?c=${CID}`)
    const about = await screen.findByTestId('agent-finding')
    expect(within(about).getByRole('link', { name: 'View finding', hidden: true })).toHaveAttribute(
      'href',
      '/findings/7',
    )
  })

  it('shows no finding for a conversation without one', async () => {
    const plain = {
      id: CID,
      title: 't',
      updated_at: '2026-11-26T15:00:00Z',
      finding_id: null,
      finding_title: null,
      available: true,
      messages: [],
    }
    agentPage({ conversation: { body: plain } }, `/agent?c=${CID}`)
    expect(await composer()).toBeEnabled()
    expect(screen.queryByTestId('agent-finding')).not.toBeInTheDocument()
  })

  it('drops the finding on New conversation', async () => {
    const { sent } = agentPage({ extra: { 'GET /findings/7': { body: findingDetail({ id: '7' }) } } }, '/agent?about=7')
    await screen.findByTestId('agent-finding')
    await userEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(screen.queryByTestId('agent-finding')).not.toBeInTheDocument()
    await userEvent.clear(await composer())
    await userEvent.type(await composer(), 'hello{Enter}')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toEqual({ message: 'hello', conversation_id: null })
  })

  it('leaves the box empty and shows no error for an unknown id', async () => {
    agentPage(
      { extra: { 'GET /findings/nope': { status: 404, body: { detail: 'No such finding.' } } } },
      '/agent?about=nope',
    )
    expect(await composer()).toHaveValue('')
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(await composer()).toHaveValue('')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('does not send while the finding in the address is still being looked up', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => (release = resolve))
    const { sent } = agentPage(
      {
        extra: {
          'GET /findings/f1': async () => {
            await gate
            return { body: findingDetail({ id: 'f1', title: 'web keeps restarting' }) }
          },
        },
      },
      '/agent?about=f1',
    )
    await userEvent.type(await composer(), 'hello{Enter}')
    expect(sent('POST /agent/chat')).toHaveLength(0)
    release()
    await screen.findByTestId('agent-finding')
  })

  it('sends a plain chat once an unknown finding in the address has failed to load', async () => {
    const { sent } = agentPage(
      { extra: { 'GET /findings/nope': { status: 404, body: { detail: 'No such finding.' } } } },
      '/agent?about=nope',
    )
    await vi.waitFor(async () => {
      await userEvent.type(await composer(), 'hello{Enter}')
      expect(sent('POST /agent/chat')).toHaveLength(1)
    })
  })

  it('does not overwrite a draft already typed', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => (release = resolve))
    agentPage(
      {
        extra: {
          'GET /findings/f1': async () => {
            await gate
            return FINDING
          },
        },
      },
      '/agent?about=f1',
    )
    await userEvent.type(await composer(), 'my own words')
    release()
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/))
    expect(await composer()).toHaveValue('my own words')
  })

  it('ignores about when a conversation is in the address', async () => {
    const stored = { id: CID, title: 't', updated_at: '2026-11-26T15:00:00Z', available: true, messages: [] }
    const { fetchMock } = agentPage({ conversation: { body: stored } }, `/agent?c=${CID}&about=f1`)
    expect(await composer()).toHaveValue('')
    await new Promise((resolve) => setTimeout(resolve, 50))
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith('/api/findings/f1'))).toBe(false)
    expect(await composer()).toHaveValue('')
  })
})

const STREAM = `GET /agent/conversations/${CID}/stream`
const STOP = `POST /agent/conversations/${CID}/stop`
const QUESTION_ONLY = {
  id: CID,
  title: 'Is anything wrong?',
  updated_at: '2026-01-01T12:00:00Z',
  finding_id: null,
  finding_title: null,
  available: true,
  answering: true,
  messages: [{ role: 'user', text: 'Is anything wrong?', steps: [] }],
}
const ANSWERED = {
  ...QUESTION_ONLY,
  answering: false,
  messages: [
    ...QUESTION_ONLY.messages,
    {
      role: 'assistant',
      text: '`db` is stopped.',
      steps: [{ label: 'Read the status of the containers', status: 'done' }],
    },
  ],
}
const STOPPED: ChatEvent = { type: 'error', code: 'stopped', message: 'Stopped.' }

function calls(fetchMock: ReturnType<typeof stubApi>['fetchMock'], key: string) {
  return (fetchMock.mock.calls as unknown as [string, RequestInit | undefined][]).filter(
    ([url, init]) => `${init?.method ?? 'GET'} ${url.replace(/^\/api/, '')}` === key,
  )
}

describe('Agent page: answers that keep running', () => {
  it('follows an answer in progress on arrival, rebuilding it from the replay, then shows the stored one', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    let finished = false
    const { fetchMock } = agentPage(
      {
        conversation: () => ({ body: finished ? ANSWERED : QUESTION_ONLY }),
        extra: { [STREAM]: { stream: (c) => void (stream = c) } },
      },
      `/agent?c=${CID}`,
    )
    expect(await screen.findByRole('article', { name: 'You' })).toHaveTextContent('Is anything wrong?')
    const answer = await screen.findByRole('article', { name: 'Agent' })
    expect(within(answer).getByText('Thinking…')).toBeVisible()
    expect(await screen.findByRole('button', { name: 'Stop' })).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Send' })).not.toBeInTheDocument()
    await vi.waitFor(() => expect(stream).toBeDefined())
    expect(calls(fetchMock, STREAM)[0][1]!.signal).toBeInstanceOf(AbortSignal)

    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
      stream.enqueue(
        enc.encode(line({ type: 'step', id: 's1', label: 'Read the status of the containers', status: 'running' })),
      )
      stream.enqueue(enc.encode(line({ type: 'text', text: 'Looking so far' })))
    })
    expect(answer).toHaveTextContent('Looking so far')
    expect(within(answer).getByText(/Running:/)).toBeVisible()

    finished = true
    await act(async () => {
      stream.enqueue(
        enc.encode(line({ type: 'step', id: 's1', label: 'Read the status of the containers', status: 'done' })),
      )
      stream.enqueue(enc.encode(line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } })))
      stream.close()
    })
    await vi.waitFor(() => expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('db is stopped.'))
    expect(screen.getAllByRole('article', { name: 'Agent' })).toHaveLength(1)
    expect(screen.getAllByRole('article', { name: 'You' })).toHaveLength(1)
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
    expect(calls(fetchMock, STOP)).toHaveLength(0)
  })

  it('shows the stored answer when it finished before it could be followed', async () => {
    let reads = 0
    const { fetchMock } = agentPage(
      {
        conversation: () => {
          reads += 1
          return { body: reads === 1 ? QUESTION_ONLY : ANSWERED }
        },
        extra: { [STREAM]: { status: 404, body: { detail: 'No answer is running.', code: 'idle' } } },
      },
      `/agent?c=${CID}`,
    )
    await vi.waitFor(() => expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('db is stopped.'))
    expect(screen.queryByText('Thinking…')).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
    expect(calls(fetchMock, `GET /agent/conversations/${CID}`)).toHaveLength(2)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows a stopped answer with a quiet note, not as an error', async () => {
    agentPage(
      {
        conversation: { body: QUESTION_ONLY },
        extra: { [STREAM]: { stream: [line({ type: 'text', text: 'Half of it' }), line(STOPPED)] } },
      },
      `/agent?c=${CID}`,
    )
    const note = await screen.findByText('Stopped.')
    expect(note).toBeVisible()
    expect(note.closest('.vp-alert')).toBeNull()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('Half of it')
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('shows a stopped event in a sent answer the same way', async () => {
    agentPage({
      chat: {
        stream: [
          line({ type: 'conversation', id: CID, title: 't', finding_id: null }),
          line({ type: 'text', text: 'Half of it' }),
          line(STOPPED),
        ],
      },
    })
    await ask()
    const note = await screen.findByText('Stopped.')
    expect(note.closest('.vp-alert')).toBeNull()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('Stop asks the server to stop the answer, with the app header, and ends the stream', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    const { fetchMock } = agentPage({ chat: { stream: (c) => void (stream = c) }, extra: { [STOP]: { status: 204 } } })
    const user = await ask()
    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
      stream.enqueue(enc.encode(line({ type: 'text', text: 'Part of an answer' })))
    })
    await screen.findByText('Part of an answer')
    await later()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await vi.waitFor(() => expect(calls(fetchMock, STOP)).toHaveLength(1))
    expect(new Headers(calls(fetchMock, STOP)[0][1]!.headers).get('X-Requested-With')).toBe('vegapunk')
    await vi.waitFor(() => expect(chatCall(fetchMock)![1].signal!.aborted).toBe(true))
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
    expect(screen.getByText('Part of an answer')).toBeVisible()
    expect(screen.getByText('Stopped.').closest('.vp-alert')).toBeNull()
  })

  it('Stop on a followed answer stops it on the server', async () => {
    const { fetchMock } = agentPage(
      { conversation: { body: QUESTION_ONLY }, extra: { [STREAM]: { stream: () => {} }, [STOP]: { status: 204 } } },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('button', { name: 'Stop' })
    await later()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await vi.waitFor(() => expect(calls(fetchMock, STOP)).toHaveLength(1))
    await vi.waitFor(() => expect(calls(fetchMock, STREAM)[0][1]!.signal!.aborted).toBe(true))
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('shows the stored answer when Stop finds it had already finished', async () => {
    let finished = false
    agentPage(
      {
        conversation: () => ({ body: finished ? ANSWERED : QUESTION_ONLY }),
        extra: {
          [STREAM]: { stream: () => {} },
          [STOP]: () => {
            finished = true
            return { status: 404, body: { detail: 'No answer is running.', code: 'idle' } }
          },
        },
      },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('button', { name: 'Stop' })
    await later()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await vi.waitFor(() => expect(screen.getByRole('article', { name: 'Agent' })).toHaveTextContent('db is stopped.'))
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it('leaving the page only drops the stream: the answer is not stopped', async () => {
    const { fetchMock, view } = agentPage({ chat: { stream: () => {} } })
    await ask()
    await screen.findByRole('button', { name: 'Stop' })
    const signal = chatCall(fetchMock)![1].signal!
    view.unmount()
    expect(signal.aborted).toBe(true)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/stop'))).toBe(false)
  })

  it('going to another page only drops the stream too', async () => {
    const { fetchMock } = agentPage({
      chat: {
        stream: (c) => c.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null }))),
      },
      extra: { 'GET /agent/conversations': { body: { items: [] } } },
    })
    await ask()
    await screen.findByRole('button', { name: 'Stop' })
    const signal = chatCall(fetchMock)![1].signal!
    await userEvent.click(screen.getByRole('link', { name: 'History' }))
    await screen.findByRole('heading', { level: 1, name: 'History' })
    expect(signal.aborted).toBe(true)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/stop'))).toBe(false)
  })

  it('a reattached stream is dropped, not stopped, when the page is left', async () => {
    const { fetchMock, view } = agentPage(
      { conversation: { body: QUESTION_ONLY }, extra: { [STREAM]: { stream: () => {} } } },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('button', { name: 'Stop' })
    await vi.waitFor(() => expect(calls(fetchMock, STREAM)).toHaveLength(1))
    view.unmount()
    expect(calls(fetchMock, STREAM)[0][1]!.signal!.aborted).toBe(true)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/stop'))).toBe(false)
  })

  it('New conversation while answering leaves the answer running', async () => {
    const { fetchMock } = agentPage({
      chat: {
        stream: (c) => c.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null }))),
      },
    })
    await ask()
    await screen.findByRole('button', { name: 'Stop' })
    await later()
    await userEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(await screen.findByText('Start a chat')).toBeVisible()
    expect(chatCall(fetchMock)![1].signal!.aborted).toBe(true)
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(fetchMock.mock.calls.some(([url]) => String(url).endsWith('/stop'))).toBe(false)
  })

  it('follows the answer instead of failing when Send finds this conversation still answering', async () => {
    let answering = false
    const STORED = { ...ANSWERED, messages: ANSWERED.messages }
    agentPage(
      {
        chat: () => {
          answering = true // started from another tab, say
          return { status: 409, body: { detail: 'The agent is already answering.', code: 'busy' } }
        },
        conversation: () => ({
          body: answering
            ? {
                ...STORED,
                answering: true,
                messages: [...STORED.messages, { role: 'user', text: 'From elsewhere', steps: [] }],
              }
            : STORED,
        }),
        extra: {
          [STREAM]: { stream: (c) => c.enqueue(enc.encode(line({ type: 'text', text: 'Answering elsewhere' }))) },
        },
      },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('article', { name: 'Agent' })
    await ask('mine')
    expect(await screen.findByText('Answering elsewhere')).toBeVisible()
    expect(screen.getByText('From elsewhere')).toBeVisible()
    expect(screen.queryByText('The agent is already answering. Wait for it to finish.')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stop' })).toBeVisible()
    expect(await composer()).toHaveValue('mine')
  })

  it('says the agent is busy when Send finds another conversation answering', async () => {
    agentPage(
      {
        chat: { status: 409, body: { detail: 'The agent is already answering.', code: 'busy' } },
        conversation: { body: ANSWERED },
      },
      `/agent?c=${CID}`,
    )
    await screen.findByRole('article', { name: 'Agent' })
    await ask('mine')
    expect(await screen.findByText('The agent is already answering. Wait for it to finish.')).toBeVisible()
    expect(screen.getAllByRole('article', { name: 'You' })).toHaveLength(1)
    expect(await composer()).toHaveValue('mine')
  })
})

describe('Agent page: second review fixes', () => {
  it('shows the earlier messages when asking about a finding resumes its conversation', async () => {
    agentPage(
      {
        chat: {
          stream: [
            line({ type: 'conversation', id: CID, title: 'About: web', finding_id: 7 }),
            line({ type: 'text', text: 'New answer.' }),
            line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } }),
          ],
        },
        conversation: {
          body: {
            ...QUESTION_ONLY,
            finding_id: 7,
            finding_title: 'web keeps restarting',
            messages: [
              { role: 'user', text: 'Earlier question', steps: [] },
              { role: 'assistant', text: 'Earlier answer.', steps: [] },
              { role: 'user', text: 'New question', steps: [] },
            ],
          },
        },
        extra: { 'GET /findings/7': { body: findingDetail({ id: '7', title: 'web keeps restarting' }) } },
      },
      '/agent?about=7',
    )
    await screen.findByTestId('agent-finding')
    await userEvent.clear(await composer())
    await ask('New question')
    expect(await screen.findByText('Earlier question')).toBeVisible()
    await vi.waitFor(() =>
      expect(screen.getAllByRole('article').map((a) => a.textContent)).toEqual([
        'Earlier question',
        expect.stringContaining('Earlier answer.'),
        'New question',
        expect.stringContaining('New answer.'),
      ]),
    )
  })

  it('drops an older finding when a later ?about= is unknown', async () => {
    function Go() {
      const navigate = useNavigate()
      return <button onClick={() => void navigate('/agent?about=nope')}>go</button>
    }
    const { sent } = stubApi({
      'GET /setup/status': { body: { admin_created: true } },
      'GET /me': { body: ADMIN },
      'GET /settings/ai': { body: CONFIGURED },
      'POST /agent/chat': { stream: ANSWER.map(line) },
      'GET /findings/7': { body: findingDetail({ id: '7', title: 'web keeps restarting' }) },
      'GET /findings/nope': { status: 404, body: { detail: 'No such finding.' } },
    })
    render(
      <MemoryRouter initialEntries={['/agent?about=7']}>
        <App />
        <LocationProbe />
        <Go />
      </MemoryRouter>,
    )
    await screen.findByTestId('agent-finding')
    await vi.waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent$/))
    await userEvent.click(screen.getByRole('button', { name: 'go' }))
    await vi.waitFor(() => expect(screen.queryByTestId('agent-finding')).not.toBeInTheDocument())
    await userEvent.clear(await composer())
    await ask('hello')
    await vi.waitFor(() => expect(sent('POST /agent/chat')).toHaveLength(1))
    expect(sent('POST /agent/chat')[0]).toEqual({ message: 'hello', conversation_id: null })
  })
})

describe('Agent page: Stop and reattach edge cases', () => {
  const CANT_STOP = "Couldn't stop the answer. It may still finish."

  it('Stop before the conversation is known stops it on the server once it is', async () => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    const { fetchMock } = agentPage({ chat: { stream: (c) => void (stream = c) }, extra: { [STOP]: { status: 204 } } })
    const user = await ask()
    await vi.waitFor(() => expect(stream).toBeDefined())
    await later()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(chatCall(fetchMock)![1].signal!.aborted).toBe(false) // still reading: the id is not known yet
    expect(screen.queryByText('Stopped.')).not.toBeInTheDocument()
    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
    })
    await vi.waitFor(() => expect(calls(fetchMock, STOP)).toHaveLength(1))
    await vi.waitFor(() => expect(chatCall(fetchMock)![1].signal!.aborted).toBe(true))
    expect(await screen.findByText('Stopped.')).toBeVisible()
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
  })

  it.each([
    ['a network error', { networkError: true }],
    ['a refusal', { status: 403, body: { detail: 'Forbidden.' } }],
    ['a server error', { status: 500, body: { detail: 'Internal error.' } }],
  ])('says the answer may still finish when Stop fails with %s', async (_, reply) => {
    let stream!: ReadableStreamDefaultController<Uint8Array>
    const { fetchMock } = agentPage({ chat: { stream: (c) => void (stream = c) }, extra: { [STOP]: reply } })
    const user = await ask()
    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'conversation', id: CID, title: 't', finding_id: null })))
      stream.enqueue(enc.encode(line({ type: 'text', text: 'Part of an answer' })))
    })
    await screen.findByText('Part of an answer')
    await later()
    await user.click(screen.getByRole('button', { name: 'Stop' }))
    await vi.waitFor(() => expect(calls(fetchMock, STOP)).toHaveLength(1))
    expect(await screen.findByText(CANT_STOP)).toBeVisible()
    expect(screen.queryByText('Stopped.')).not.toBeInTheDocument()
    // Still reading: the rest of the answer shows.
    await act(async () => {
      stream.enqueue(enc.encode(line({ type: 'text', text: ' and the rest' })))
      stream.enqueue(enc.encode(line({ type: 'done', usage: { input_tokens: 1, output_tokens: 1 } })))
      stream.close()
    })
    expect(await screen.findByText('Part of an answer and the rest')).toBeVisible()
    expect(screen.queryByText('Stopped.')).not.toBeInTheDocument()
  })

  it('stops following one conversation when the address switches to another', async () => {
    const OTHER = 'd'.repeat(32)
    function Go() {
      const navigate = useNavigate()
      return <button onClick={() => void navigate(`/agent?c=${OTHER}`)}>go</button>
    }
    let streamA!: ReadableStreamDefaultController<Uint8Array>
    let answering = false
    const { fetchMock } = stubApi({
      'GET /setup/status': { body: { admin_created: true } },
      'GET /me': { body: ADMIN },
      'GET /settings/ai': { body: CONFIGURED },
      // Send finds A answering (asked from another tab, say), so the page follows that answer.
      'POST /agent/chat': () => {
        answering = true
        return { status: 409, body: { detail: 'The agent is already answering.', code: 'busy' } }
      },
      [`GET /agent/conversations/${CID}`]: () => ({ body: answering ? QUESTION_ONLY : ANSWERED }),
      [STREAM]: { stream: (c) => void (streamA = c) },
      [`GET /agent/conversations/${OTHER}`]: {
        body: {
          ...ANSWERED,
          id: OTHER,
          messages: [
            { role: 'user', text: 'Other question', steps: [] },
            { role: 'assistant', text: 'Other answer', steps: [] },
          ],
        },
      },
    })
    render(
      <MemoryRouter initialEntries={[`/agent?c=${CID}`]}>
        <App />
        <Go />
      </MemoryRouter>,
    )
    await screen.findByRole('article', { name: 'Agent' })
    await ask('mine')
    await screen.findByRole('button', { name: 'Stop' })
    await vi.waitFor(() => expect(streamA).toBeDefined())
    await userEvent.click(screen.getByRole('button', { name: 'go' }))
    expect(await screen.findByText('Other answer')).toBeVisible()
    await vi.waitFor(() => expect(calls(fetchMock, STREAM)[0][1]!.signal!.aborted).toBe(true))
    // Anything A still sends is not applied to B.
    await act(async () => {
      try {
        streamA.enqueue(enc.encode(line({ type: 'text', text: 'From A' })))
      } catch {
        // already cancelled
      }
    })
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(screen.queryByText(/From A/)).not.toBeInTheDocument()
    expect(screen.queryByText('Stopped.')).not.toBeInTheDocument()
    expect(screen.getAllByRole('article', { name: 'Agent' })).toHaveLength(1)
    expect(await screen.findByRole('button', { name: 'Send' })).toBeEnabled()
  })
})

describe('Agent: first load', () => {
  it('lays out the thread, the message box and Chat details while the settings load', async () => {
    agentPage({ settings: undefined, extra: { 'GET /settings/ai': () => new Promise<never>(() => {}) } })
    expect(await screen.findByText('Loading the agent')).toHaveClass('vp-sr-only')
    const body = document.querySelector('.agent-body[aria-busy="true"]') as HTMLElement
    expect(body.querySelector('.agent-thread .vp-chat-composer .vp-composer .vp-bone')).not.toBeNull()
    expect(body.querySelector('.agent-side .vp-panel')).toHaveTextContent('Chat details')
    // A new chat has no messages to stand in for.
    expect(body.querySelector('.vp-chat-log .vp-msg')).toBeNull()
  })

  it('shows message shapes while a saved chat opens', async () => {
    agentPage({ conversation: () => new Promise<never>(() => {}) }, `/agent?c=${CID}`)
    expect(await screen.findByText('Loading the chat')).toHaveClass('vp-sr-only')
    expect(document.querySelector('.vp-chat-log .vp-msg-user .vp-bone')).not.toBeNull()
    expect(document.querySelector('.vp-chat-log .vp-msg-assistant .vp-bone')).not.toBeNull()
  })
})

describe('Agent page: Markdown the agent wrote', () => {
  it('sets the code in the finding title in Chat details in mono, with no backticks', async () => {
    agentPage(
      { extra: { 'GET /findings/7': { body: findingDetail({ id: '7', title: '`jobs` keeps restarting' }) } } },
      '/agent?about=7',
    )
    const about = await screen.findByTestId('agent-finding')
    expect(within(about).getByText('jobs', { selector: 'code' })).toBeInTheDocument()
    expect(about).toHaveTextContent(/^jobs keeps restarting$/)
  })
})
