import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { agentRun, findingItem, findingList } from '../test-fixtures'
import { ADMIN, pickOption, renderApp, selectValue, stubApi } from '../test-utils'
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

  it('keeps the tab, search and sort in the URL, leaving the first tab at the plain address', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings', { probe: true })
    await screen.findByRole('table', { name: 'Findings' })
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/findings$/)
    await userEvent.click(screen.getByRole('tab', { name: /Resolved/ }))
    await userEvent.type(screen.getByRole('textbox', { name: 'Search findings' }), 'disk')
    expect(screen.getByTestId('location')).toHaveTextContent('/findings?status=resolved&q=disk')
    expect(titles()).toEqual(['Disk was filling'])
  })

  it('opens on the tab the URL names, and on Needs you for one it does not know', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings?status=reviewed')
    await screen.findByRole('table', { name: 'Findings' })
    expect(screen.getByRole('tab', { name: /Reviewed/ })).toHaveAttribute('aria-selected', 'true')
    expect(titles()).toEqual(['db was killed'])
  })

  it('treats a status or sort it does not know as the defaults', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings?status=nonsense&sort=nope')
    await screen.findByRole('table', { name: 'Findings' })
    expect(screen.getByRole('tab', { name: /Needs you/ })).toHaveAttribute('aria-selected', 'true')
    expect(titles()).toEqual(['web keeps restarting'])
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

  it('has no Agent column, and names the time column Found at', async () => {
    show(findingList([OPEN, RESOLVED]))
    renderApp('/findings')
    await screen.findByRole('table', { name: 'Findings' })
    const headers = screen.getAllByRole('columnheader').map((h) => h.textContent)
    expect(headers).toEqual(['Finding', 'Status', 'Subject', 'Found at'])
  })

  it('has a tab per status, in order, each counting its findings', async () => {
    show(findingList([RESOLVED, OPEN, REVIEWED, findingItem({ ...OPEN, id: 'f9', title: 'cache keeps restarting' })]))
    renderApp('/findings')
    await screen.findByRole('table', { name: 'Findings' })
    const tabs = screen.getAllByRole('tab').map((t) => t.textContent)
    expect(tabs).toEqual(['Needs you2', 'Reviewed1', 'Resolved1'])
    expect(screen.getByRole('tab', { name: /Needs you/ })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('combobox', { name: 'Status' })).not.toBeInTheDocument()
    // Newest first, as the server sends them.
    expect(titles()).toEqual(['web keeps restarting', 'cache keeps restarting'])
  })

  it('shows each status in its tab, with the subject and time found', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings')
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Findings' })
    expect(within(rowOf('web keeps restarting')).getByText('Needs you')).toBeVisible()
    expect(within(rowOf('web keeps restarting')).getByRole('cell', { name: '3:00 PM UTC' })).toBeVisible()
    await user.click(screen.getByRole('tab', { name: /Resolved/ }))
    expect(within(rowOf('Disk was filling')).getByText('Resolved')).toBeVisible()
    expect(within(rowOf('Disk was filling')).getByRole('cell', { name: 'host' })).toHaveClass('vp-mono')
    await user.click(screen.getByRole('tab', { name: /Reviewed/ }))
    expect(within(rowOf('db was killed')).getByText('Reviewed')).toBeVisible()
  })

  it("links a subject to its page when it has one, apart from the row's own link", async () => {
    const LIVE = findingItem({
      id: 'l',
      title: 'web keeps restarting',
      subject: 'web',
      subject_link: '/containers/web',
    })
    const HOST = findingItem({ id: 'h', title: 'Disk is filling', subject: 'host', subject_link: '/hosts/local' })
    const GONE = findingItem({ id: 'g', title: 'old keeps restarting', subject: 'old', subject_link: null })
    show(findingList([LIVE, HOST, GONE]))
    renderApp('/findings', { probe: true })
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Findings' })
    expect(within(rowOf('web keeps restarting')).getByRole('link', { name: 'web' })).toHaveAttribute(
      'href',
      '/containers/web',
    )
    expect(within(rowOf('Disk is filling')).getByRole('link', { name: 'Host' })).toHaveAttribute('href', '/hosts/local')
    // A removed container has no page: plain text, and the row's link is the only one.
    const gone = rowOf('old keeps restarting')
    expect(within(gone).getByRole('cell', { name: 'old' })).toHaveClass('vp-mono')
    expect(
      within(gone)
        .getAllByRole('link')
        .map((l) => l.textContent),
    ).toEqual(['old keeps restarting'])
    // Clicking the subject goes to its page, not to the finding.
    await user.click(within(rowOf('web keeps restarting')).getByRole('link', { name: 'web' }))
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/containers\/web$/)
  })

  it('says so on a tab with nothing in it', async () => {
    show(findingList([RESOLVED]))
    renderApp('/findings')
    // As Overview's Needs attention says it.
    expect(await screen.findByRole('heading', { level: 3, name: 'All clear' })).toBeVisible()
    expect(screen.getByText('No open findings.')).toBeVisible()
    expect(screen.queryByRole('table', { name: 'Findings' })).not.toBeInTheDocument()
  })

  it('searches within the tab, counts matches on every tab, and resets', async () => {
    show(findingList([OPEN, RESOLVED, REVIEWED]))
    renderApp('/findings')
    const user = userEvent.setup()
    await screen.findByRole('table', { name: 'Findings' })
    await user.type(screen.getByLabelText('Search findings'), 'DISK')
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Needs you0', 'Reviewed0', 'Resolved1'])
    expect(screen.getByText('No findings match “DISK”')).toBeVisible()
    await user.click(screen.getByRole('tab', { name: /Resolved/ }))
    expect(titles()).toEqual(['Disk was filling'])
    await user.click(screen.getByRole('tab', { name: /Needs you/ }))
    const resets = screen.getAllByRole('button', { name: 'Reset search and filters' })
    expect(resets).toHaveLength(2) // the FilterBar's, and the no-match state's own
    await user.click(resets[1])
    expect(titles()).toEqual(['web keeps restarting'])
  })

  it('filters to one subject from the URL, counts it on every tab, and resets', async () => {
    const OTHER = findingItem({ id: 'd', title: 'web-2 is slow', subject: 'web-2' })
    show(findingList([OPEN, OTHER, RESOLVED, REVIEWED]))
    renderApp('/findings?subject=web', { probe: true })
    await screen.findByRole('table', { name: 'Findings' })
    // Exactly that subject: web, not web-2.
    expect(titles()).toEqual(['web keeps restarting'])
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['Needs you1', 'Reviewed0', 'Resolved0'])
    const field = screen.getByRole('combobox', { name: 'Subject' })
    expect(selectValue(field)).toBe('web')
    await pickOption(field, 'Host')
    expect(screen.getByTestId('location')).toHaveTextContent('/findings?subject=host')
    expect(screen.getByText('No findings about Host here')).toBeVisible()
    await userEvent.click(screen.getAllByRole('button', { name: 'Reset search and filters' })[0])
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/findings$/)
    expect(titles()).toEqual(['web keeps restarting', 'web-2 is slow'])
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
    // Search fields say what they search, as History's does ("Search by chat title").
    expect(screen.getByRole('textbox', { name: 'Search findings' })).toHaveAttribute(
      'placeholder',
      'Search by title or container',
    )
    expect(container.querySelectorAll('table[aria-busy="true"] .vp-tr-skel')).toHaveLength(5)
  })

  it('keeps the list, not the placeholders, while it refreshes', async () => {
    show(findingList([OPEN]))
    renderApp('/findings')
    expect(await screen.findByRole('link', { name: 'web keeps restarting' })).toBeVisible()
    expect(screen.queryByText('Loading findings')).not.toBeInTheDocument()
  })

  it('shows the button busy, Checking…, while a check is running', async () => {
    show(findingList([OPEN], { running: true }))
    renderApp('/findings')
    const button = await screen.findByRole('button', { name: 'Checking…' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-busy', 'true')
    expect(button.querySelector('.vp-spinner')).not.toBeNull()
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

  it('lists recent system checks with what each reported and used, and opens one', async () => {
    show(findingList([OPEN]), {
      'GET /agent-runs?kind=check&limit=30': {
        body: {
          runs: [
            agentRun({ id: 9, kind: 'check', findings_raised: 1, cost: 0.5 }),
            agentRun({ id: 8, kind: 'check', findings_raised: null, on_demand: true }),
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
    const heading = await screen.findByRole('heading', { level: 2, name: 'Recent system checks' })
    const list = await within(heading.closest('section') as HTMLElement).findByRole('list', { name: 'system checks' })
    const [first, second] = within(list).getAllByRole('listitem')
    // The schedule's and "Run check now"'s are named apart.
    expect(within(first).getByText('Daily check')).toBeVisible()
    expect(within(second).getByText('On-demand check')).toBeVisible()
    expect(first).toHaveTextContent('Findings reported 1')
    expect(first).toHaveTextContent('12,345 in · 678 out')
    expect(first).toHaveTextContent('$0.50')
    expect(second).toHaveTextContent('Findings reported —')
    await userEvent.click(within(first).getByRole('button'))
    expect(await screen.findByText('All quiet')).toBeVisible()
  })

  it('shows system checks even before there is a finding', async () => {
    show(findingList([]))
    renderApp('/findings')
    expect(await screen.findByText('No system checks recorded yet.')).toBeVisible()
  })
})

describe('Findings: Markdown the agent wrote', () => {
  it('shows a title with its code set in mono, a plain tooltip, and finds it by its plain words', async () => {
    show(findingList([findingItem({ id: 'm', title: '`jobs` keeps **restarting**', subject: 'jobs' })]))
    renderApp('/findings')
    const cell = await screen.findByRole('rowheader', { name: 'jobs keeps restarting' })
    expect(within(cell).getByText('jobs').tagName).toBe('CODE')
    expect(within(cell).getByText('restarting').tagName).toBe('STRONG')
    expect(cell).toHaveAttribute('title', 'jobs keeps restarting')
    await userEvent.type(screen.getByRole('textbox', { name: 'Search findings' }), 'jobs keeps')
    expect(titles()).toEqual(['jobs keeps restarting'])
  })
})
