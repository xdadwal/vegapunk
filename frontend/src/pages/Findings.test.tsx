import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, agentRun, findingItem, findingList } from '../test-fixtures'
import { ADMIN, renderApp, stubApi, pickOption, selectValue } from '../test-utils'
import type { FindingList } from '../types'

const OPEN = findingItem({ id: 'a', title: 'web keeps restarting', subject: 'web' })
const RESOLVED = findingItem({ id: 'b', title: 'Disk was filling', subject: 'host', status: 'resolved' })
const REVIEWED = findingItem({ id: 'c', title: 'db was killed', subject: 'db', status: 'reviewed' })

function show(list: FindingList, extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /findings': { body: list },
    'GET /findings?status=open': { body: { ...list, items: list.items.filter((f) => f.status === 'open') } },
    ...extra,
  })
}

const titles = () => screen.queryAllByRole('rowheader').map((c) => c.textContent)
const rowOf = (title: string) => screen.getByRole('rowheader', { name: title }).closest('tr') as HTMLElement

describe('Findings', () => {
  it.each([
    ['waiting', 'Agent: looking into it'],
    ['off', 'Agent: not run'],
    ['failed', "Agent: couldn't look"],
    ['none', 'Agent: found no cause'],
  ] as const)('says %s in the row', async (agent_state, label) => {
    show(findingList([findingItem({ agent_state })]))
    renderApp('/findings')
    expect(await screen.findByText(label)).toBeInTheDocument()
  })

  it('keeps search, filter and sort in the URL', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings', { probe: true })
    await screen.findByRole('table', { name: 'Findings' })
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/findings$/)
    await pickOption(screen.getByRole('combobox', { name: 'Status' }), 'Resolved')
    await userEvent.type(screen.getByRole('textbox', { name: 'Search findings' }), 'disk')
    expect(screen.getByTestId('location')).toHaveTextContent('/findings?status=resolved&q=disk')
    expect(titles()).toEqual(['Disk was filling'])
  })

  it('opens filtered from the URL, ignoring a status it does not know', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings?status=reviewed')
    await screen.findByRole('table', { name: 'Findings' })
    expect(selectValue(screen.getByRole('combobox', { name: 'Status' }))).toBe('reviewed')
    expect(titles()).toEqual(['db was killed'])
  })

  it('shows everything for a status it does not know', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings?status=nonsense&sort=nope')
    await screen.findByRole('table', { name: 'Findings' })
    expect(titles()).toHaveLength(3)
  })

  it('says nothing about the agent once it has a diagnosis', async () => {
    show(findingList([findingItem({ agent_state: 'done' })]))
    renderApp('/findings')
    await screen.findByText('web keeps restarting')
    expect(screen.queryByText(/^Agent: /)).not.toBeInTheDocument()
  })

  it('links each row through its title', async () => {
    show(findingList([OPEN]))
    renderApp('/findings')
    const link = await screen.findByRole('link', { name: 'web keeps restarting' })
    expect(link).toHaveClass('vp-row-link')
    expect(link).toHaveAttribute('href', '/findings/a')
    expect(rowOf('web keeps restarting')).toHaveClass('vp-tr-link')
  })

  it('links a finding to its agent conversation, apart from the row link', async () => {
    const cid = 'c'.repeat(32)
    show(findingList([findingItem({ ...OPEN, conversation_id: cid }), RESOLVED]), {
      'GET /settings/ai': { body: CONFIGURED },
      [`GET /agent/conversations/${cid}`]: {
        body: { id: cid, title: 't', updated_at: OPEN.last_seen_at, available: true, messages: [] },
      },
    })
    renderApp('/findings', { probe: true })
    await screen.findByRole('table', { name: 'Findings' })
    const chat = within(rowOf('web keeps restarting')).getByRole('link', { name: 'Agent chat' })
    expect(chat).toHaveAttribute('href', `/agent?c=${cid}`)
    expect(chat.closest('td')).not.toBeNull()
    expect(chat.closest('.vp-row-link')).toBeNull()
    expect(within(rowOf('Disk was filling')).queryByRole('link', { name: 'Agent chat' })).not.toBeInTheDocument()
    const user = userEvent.setup()
    for (let i = 0; i < 50 && document.activeElement !== chat; i++) await user.tab()
    expect(chat).toHaveFocus()
    await user.click(chat)
    expect(screen.getByTestId('location')).toHaveTextContent(`/agent?c=${cid}`)
  })

  it('names each status and shows the subject and time found', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings')
    await screen.findByRole('table', { name: 'Findings' })
    expect(within(rowOf('web keeps restarting')).getByText('Needs you')).toBeVisible()
    expect(within(rowOf('Disk was filling')).getByText('Resolved')).toBeVisible()
    expect(within(rowOf('db was killed')).getByText('Reviewed')).toBeVisible()
    expect(within(rowOf('Disk was filling')).getByRole('cell', { name: 'host' })).toHaveClass('vp-mono')
    expect(within(rowOf('web keeps restarting')).getByRole('cell', { name: '3:00 PM UTC' })).toBeVisible()
  })

  it('sorts by status, open first', async () => {
    show(findingList([RESOLVED, REVIEWED, OPEN]))
    renderApp('/findings')
    await screen.findByRole('table', { name: 'Findings' })
    await userEvent.click(screen.getByRole('button', { name: 'Status' }))
    expect(titles()).toEqual(['web keeps restarting', 'Disk was filling', 'db was killed'])
  })

  it('keeps the order the server sends', async () => {
    show(findingList([OPEN, REVIEWED, RESOLVED]))
    renderApp('/findings')
    await screen.findByRole('table', { name: 'Findings' })
    expect(titles()).toEqual(['web keeps restarting', 'db was killed', 'Disk was filling'])
  })

  it('filters by text and status, and resets', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings')
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Findings' })
    await user.type(screen.getByLabelText('Search findings'), 'DISK')
    expect(titles()).toEqual(['Disk was filling'])
    await user.clear(screen.getByLabelText('Search findings'))
    await pickOption(screen.getByLabelText('Status'), 'Reviewed')
    expect(titles()).toEqual(['db was killed'])
    await user.type(screen.getByLabelText('Search findings'), 'zzz')
    expect(screen.getByText('No findings match')).toBeVisible()
    const resets = screen.getAllByRole('button', { name: 'Reset search and filters' })
    expect(resets).toHaveLength(2) // the FilterBar's, and the no-match state's own
    await user.click(resets[1])
    expect(titles()).toHaveLength(3)
    expect(selectValue(screen.getByLabelText('Status'))).toBe('any')
  })

  it('pages ten at a time', async () => {
    const many = Array.from({ length: 12 }, (_, i) => findingItem({ id: `x${i}`, title: `Finding ${i}` }))
    show(findingList(many))
    renderApp('/findings')
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Findings' })
    expect(titles()).toHaveLength(10)
    const pages = screen.getByRole('navigation', { name: 'Pages' })
    expect(pages).toHaveTextContent('1–10 of 12 findings')
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(titles()).toEqual(['Finding 10', 'Finding 11'])
    expect(pages).toHaveTextContent('11–12 of 12 findings')
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Previous' })).toHaveFocus()
    await user.click(screen.getByRole('button', { name: 'Previous' }))
    expect(titles()).toHaveLength(10)
  })

  it('says there are none yet, and when the next check is due', async () => {
    show(findingList([]))
    renderApp('/findings')
    expect(await screen.findByText('No findings yet')).toBeVisible()
    expect(
      screen.getByText(
        'The agent checks once a day at 2:00 AM UTC and investigates restarts, memory kills, high use and filling storage as they happen.',
      ),
    ).toBeVisible()
  })

  it('says daily checks are off when they are', async () => {
    show(findingList([], { enabled: false }))
    renderApp('/findings')
    expect(await screen.findByText('Daily checks are off. Turn them on in Settings.')).toBeVisible()
  })

  it('says investigation is off when it is', async () => {
    show(findingList([], { watch_enabled: false }))
    renderApp('/findings')
    expect(
      await screen.findByText(
        'The agent checks once a day at 2:00 AM UTC. Investigation is off. Turn it on in Settings.',
      ),
    ).toBeVisible()
  })

  it('says both are off when daily checks and the watch are off', async () => {
    show(findingList([], { enabled: false, watch_enabled: false }))
    renderApp('/findings')
    expect(await screen.findByText('Daily checks and investigation are off. Turn them on in Settings.')).toBeVisible()
  })

  it('names the last scheduled check in the header', async () => {
    show(findingList([OPEN], { last_run_at: '2026-11-26T02:00:00Z' }))
    renderApp('/findings')
    expect(
      await screen.findByText(
        'What the agent noticed in container logs, metrics and storage · last scheduled check 2:00 AM UTC',
      ),
    ).toBeVisible()
  })

  it('names no scheduled check before one has run', async () => {
    show(findingList([OPEN], { last_run_at: null }))
    renderApp('/findings')
    expect(await screen.findByText('What the agent noticed in container logs, metrics and storage')).toBeVisible()
    expect(screen.queryByText(/last scheduled check/)).toBeNull()
  })

  it('shows alerts for an agent that is off, a rejected key, and unsupported models', async () => {
    show(findingList([OPEN], { skipped: 'off' }))
    const { unmount } = renderApp('/findings')
    expect(await screen.findByText('The agent is off')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('href', '/settings')
    unmount()

    show(findingList([OPEN], { skipped: 'key_rejected' }))
    const second = renderApp('/findings')
    expect(await screen.findByText('Your AI provider rejected the API key')).toBeVisible()
    second.unmount()

    show(findingList([OPEN], { skipped: 'unsupported' }))
    renderApp('/findings')
    expect(await screen.findByText("Your AI provider can't give structured answers")).toBeVisible()
    expect(screen.getByText(/Checks can't run with this model/)).toBeVisible()
  })

  it('shows the last check failure', async () => {
    show(findingList([OPEN], { last_error: 'boom' }))
    renderApp('/findings')
    expect(await screen.findByText('boom')).toBeVisible()
  })

  it('starts a check and shows the refusal when the server says no', async () => {
    show(findingList([OPEN]), {
      'POST /findings/check': { status: 409, body: { detail: 'Connect an AI provider first.' } },
    })
    renderApp('/findings')
    await userEvent.click(await screen.findByRole('button', { name: 'Run check now' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Connect an AI provider first.')
  })

  it('posts the check and refetches', async () => {
    const { sent } = show(findingList([OPEN]), { 'POST /findings/check': { status: 202, body: { started: true } } })
    renderApp('/findings')
    await userEvent.click(await screen.findByRole('button', { name: 'Run check now' }))
    expect(sent('POST /findings/check')).toHaveLength(1)
    const region = await screen.findByRole('region', { name: 'Notifications' })
    expect(within(region).getByText('Check started')).toBeVisible()
  })

  it('raises no toast when the check is refused', async () => {
    show(findingList([OPEN]), { 'POST /findings/check': { status: 409, body: { detail: 'Busy.' } } })
    renderApp('/findings')
    await userEvent.click(await screen.findByRole('button', { name: 'Run check now' }))
    expect(await screen.findByText('Busy.')).toBeVisible()
    expect(screen.queryByText('Check started')).not.toBeInTheDocument()
  })

  it('shows placeholder rows, not a spinner, before the first list arrives', async () => {
    show(findingList([OPEN]), { 'GET /findings': () => new Promise<never>(() => {}) })
    const { container } = renderApp('/findings')
    expect(await screen.findByRole('heading', { name: 'Findings' })).toBeVisible()
    expect(screen.getByText('Loading findings')).toHaveClass('vp-sr-only')
    expect(container.querySelectorAll('table[aria-busy="true"] .vp-tr-skel')).toHaveLength(5)
  })

  it('keeps the list, not the placeholders, while it refreshes', async () => {
    show(findingList([OPEN]))
    renderApp('/findings')
    expect(await screen.findByRole('link', { name: 'web keeps restarting' })).toBeVisible()
    expect(screen.queryByText('Loading findings')).not.toBeInTheDocument()
  })

  it('disables Run check now while a check is running', async () => {
    show(findingList([OPEN], { running: true }))
    renderApp('/findings')
    expect(await screen.findByRole('button', { name: 'Run check now' })).toBeDisabled()
  })

  it('renders titles as text', async () => {
    const title = '<img src=x onerror=alert(1)>'
    show(findingList([findingItem({ title })]))
    const { container } = renderApp('/findings')
    expect(await screen.findByRole('link', { name: title })).toBeVisible()
    expect(container.querySelector('img')).toBeNull()
  })

  it('shows a retryable error when the list cannot be loaded', async () => {
    let attempts = 0
    show(findingList([OPEN]), {
      'GET /findings': () => {
        attempts += 1
        return attempts === 1 ? { networkError: true } : { body: findingList([OPEN]) }
      },
    })
    renderApp('/findings')
    expect(await screen.findByText("Couldn't load findings")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('link', { name: 'web keeps restarting' })).toBeVisible()
  })

  it('shows a malformed timestamp as it came instead of crashing', async () => {
    show(findingList([findingItem({ first_seen_at: 'not a date' })], { last_run_at: 'also bad' }))
    renderApp('/findings')
    expect(await screen.findByRole('cell', { name: 'not a date' })).toBeVisible()
    expect(screen.getByText(/last scheduled check also bad/)).toBeVisible()
  })

  it('lists the last daily checks with what each reported and used, and opens one', async () => {
    show(findingList([OPEN]), {
      'GET /agent-runs?kind=check&limit=30': {
        body: {
          runs: [
            agentRun({ id: 9, kind: 'check', findings_raised: 1, cost: 0.5 }),
            agentRun({ id: 8, kind: 'check', findings_raised: null }),
          ],
        },
      },
      'GET /agent-runs/9': {
        body: {
          ...agentRun({ id: 9, kind: 'check' }),
          events: [{ position: 0, at: '2026-11-26T15:01:03Z', kind: 'answer', name: null, text: 'All quiet' }],
        },
      },
    })
    renderApp('/findings')
    const heading = await screen.findByRole('heading', { level: 2, name: 'Daily checks' })
    const list = await within(heading.closest('section') as HTMLElement).findByRole('list', { name: 'daily checks' })
    const [first, second] = within(list).getAllByRole('listitem')
    expect(first).toHaveTextContent('Findings reported 1')
    expect(first).toHaveTextContent('12,345 in · 678 out')
    expect(first).toHaveTextContent('$0.5000')
    expect(second).toHaveTextContent('Findings reported —')
    await userEvent.click(within(first).getByRole('button'))
    expect(await screen.findByText('All quiet')).toBeVisible()
  })

  it('shows daily checks even before there is a finding', async () => {
    show(findingList([]))
    renderApp('/findings')
    expect(await screen.findByText('No daily checks recorded yet.')).toBeVisible()
  })
})
