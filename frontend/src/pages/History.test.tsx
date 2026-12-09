import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ADMIN, renderApp, stubApi, pickOption, openOptions, selectValue } from '../test-utils'
import type { Conversation } from '../types'

const id = (n: number) => String(n).repeat(32)
const ITEMS: Conversation[] = [
  {
    id: id(1),
    title: 'Why is pihole restarting?',
    updated_at: '2026-01-02T15:12:00Z',
    finding_id: null,
    finding_title: null,
  },
  {
    id: id(2),
    title: 'Free up space on tank',
    updated_at: '2026-01-01T09:05:00Z',
    finding_id: null,
    finding_title: null,
  },
  {
    id: id(3),
    title: 'Is anything wrong right now?',
    updated_at: '2025-12-30T00:30:00Z',
    finding_id: null,
    finding_title: null,
  },
]

function historyPage(
  items: Conversation[] | (() => Conversation[]) = ITEMS,
  extra: Parameters<typeof stubApi>[0] = {},
  path = '/agent/history',
) {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /agent/conversations':
      typeof items === 'function' ? () => ({ body: { items: items() } }) : { body: { items } },
    ...extra,
  })
  renderApp(path, { probe: true })
  return api
}

const conversations = () => screen.findByRole('table', { name: 'Chats' })
const items = () => screen.getAllByRole('rowheader').map((c) => c.closest('tr') as HTMLElement)
const rows = () => screen.queryAllByRole('rowheader').map((c) => c.textContent)

describe('History: conversations about a host', () => {
  it('says which host a conversation is about', async () => {
    historyPage([
      { ...ITEMS[0], host_key: 'local', host_name: 'Mac mini' },
      { ...ITEMS[1], host_key: 'local', host_name: null },
    ])
    expect(await screen.findByText('Mac mini')).toHaveClass('vp-mono')
    expect(screen.getByText('Mac mini').closest('td')).toHaveTextContent('Host Mac mini')
    expect(screen.getByRole('cell', { name: 'The host' })).toBeVisible()
  })
})

describe('History: conversations about a container', () => {
  it('says which container a conversation is about', async () => {
    historyPage([{ ...ITEMS[0], container_name: 'web' }, ITEMS[1]])
    const name = await screen.findByText('web', { selector: 'td .vp-mono' })
    expect(name.closest('td')).toHaveTextContent('Container web')
    expect(screen.getAllByRole('cell', { name: /^Container / })).toHaveLength(1)
  })
})

describe('History: conversations about a finding', () => {
  it('says which finding a conversation is about, as text, keeping the row link', async () => {
    historyPage([{ ...ITEMS[0], finding_id: 7, finding_title: 'web keeps <b>restarting</b>' }, ITEMS[1]])
    await conversations()
    const [linked, plain] = items()
    expect(within(linked).getByRole('cell', { name: 'Finding: web keeps <b>restarting</b>' })).toBeVisible()
    expect(within(linked).getAllByRole('link')).toHaveLength(1)
    expect(within(linked).getByRole('link')).toHaveAttribute('href', `/agent?c=${id(1)}`)
    expect(within(plain).queryByText(/Finding:/)).not.toBeInTheDocument()
  })

  it('names no title when the finding has none', async () => {
    historyPage([{ ...ITEMS[0], finding_id: 7, finding_title: null }])
    await conversations()
    expect(within(items()[0]).getByRole('cell', { name: 'A finding' })).toBeVisible()
  })
})

describe('History', () => {
  it('shows placeholder rows before the first list arrives', async () => {
    historyPage(ITEMS, { 'GET /agent/conversations': () => new Promise<never>(() => {}) })
    expect(await screen.findByText('Loading chats')).toHaveClass('vp-sr-only')
    expect(document.querySelectorAll('table[aria-busy="true"] .vp-tr-skel')).toHaveLength(5)
    // The search and the container filter are already in place; the filter waits for its choices.
    expect(screen.getByRole('textbox', { name: 'Search chats' })).toBeVisible()
    expect(screen.getByRole('combobox', { name: 'Container' })).toBeDisabled()
  })

  it('pages through conversations ten at a time, with long titles cut to fit', async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      ...ITEMS[0],
      id: String(i).padStart(32, 'a'),
      title: `Chat ${String(i).padStart(2, '0')}`,
      updated_at: `2026-11-${String(10 + i).padStart(2, '0')}T10:00:00Z`,
    }))
    historyPage(many)
    await conversations()
    expect(rows()).toHaveLength(10)
    expect(screen.getByRole('rowheader', { name: 'Chat 11' })).toHaveClass('table-truncate')
    expect(screen.getByRole('rowheader', { name: 'Chat 11' })).toHaveAttribute('title', 'Chat 11')
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(rows()).toEqual(['Chat 01', 'Chat 00'])
  })

  it('filters by the container a conversation is about, and resets', async () => {
    historyPage([
      { ...ITEMS[0], container_name: 'web' },
      { ...ITEMS[1], container_name: 'db' },
      { ...ITEMS[2], container_name: 'web' },
    ])
    await conversations()
    const user = userEvent.setup()
    const select = screen.getByLabelText('Container')
    expect((await openOptions(select)).map((o) => o.textContent)).toEqual(['Any container', 'db', 'web'])
    await pickOption(select, 'web')
    expect(rows()).toEqual(['Why is pihole restarting?', 'Is anything wrong right now?'])
    expect(screen.getByText('Showing 2 of 3')).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Reset search and filters' }))
    expect(rows()).toHaveLength(3)
    expect(selectValue(select)).toBe('')
  })

  it('offers no container filter when no conversation is about a container', async () => {
    historyPage()
    await conversations()
    expect(screen.queryByLabelText('Container')).not.toBeInTheDocument()
  })

  it('keeps the container filter and sort in the URL', async () => {
    historyPage([
      { ...ITEMS[0], container_name: 'web' },
      { ...ITEMS[1], container_name: 'db' },
    ])
    await conversations()
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/agent\/history$/)
    await pickOption(screen.getByLabelText('Container'), 'web')
    await userEvent.click(screen.getByRole('button', { name: 'Title' }))
    expect(screen.getByTestId('location')).toHaveTextContent('/agent/history?container=web&sort=title&dir=asc')
  })

  it('opens filtered and sorted from the URL', async () => {
    historyPage(
      [
        { ...ITEMS[0], container_name: 'web' },
        { ...ITEMS[1], container_name: 'db' },
        { ...ITEMS[2], container_name: 'web' },
      ],
      {},
      '/agent/history?container=web&sort=title&dir=desc',
    )
    await conversations()
    expect(selectValue(screen.getByLabelText('Container'))).toBe('web')
    expect(rows()).toEqual(['Why is pihole restarting?', 'Is anything wrong right now?'])
  })

  it('sorts by title when asked', async () => {
    historyPage()
    await conversations()
    await userEvent.click(screen.getByRole('button', { name: 'Title' }))
    expect(rows()).toEqual(['Free up space on tank', 'Is anything wrong right now?', 'Why is pihole restarting?'])
  })

  it('lists conversations newest first, as links to the agent page, with their time', async () => {
    historyPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'History' })).toBeVisible()
    expect(screen.getByText('List of old chats with agent.')).toBeVisible()
    await conversations()
    expect(screen.getByLabelText('Search chats')).toHaveAttribute('placeholder', 'Search by chat title')
    expect(items()).toHaveLength(3)
    expect(rows()).toEqual(['Why is pihole restarting?', 'Free up space on tank', 'Is anything wrong right now?'])
    expect(screen.getByRole('link', { name: 'Free up space on tank' })).toHaveAttribute('href', `/agent?c=${id(2)}`)
    // the day as well as the time: a conversation from last week must not read as today
    expect(screen.getByText('Jan 2, 3:12 PM UTC')).toBeVisible()
    // Left-aligned like the other text columns, title and cells alike.
    expect(screen.getByRole('columnheader', { name: /Last message/ })).not.toHaveClass('vp-td-right')
    expect(screen.getByText('Jan 2, 3:12 PM UTC').closest('td')).not.toHaveClass('vp-td-right')
    expect(screen.getByText('Dec 30, 12:30 AM UTC')).toBeVisible()
  })

  it('says when the agent is still answering in a conversation', async () => {
    historyPage([{ ...ITEMS[0], answering: true }, ITEMS[1]])
    await conversations()
    const [busy, idle] = items()
    expect(within(busy).getByText(/Answering…/)).toBeVisible()
    expect(within(busy).getByText(/Jan 2, 3:12 PM UTC/)).toBeVisible()
    expect(within(idle).queryByText('Answering…')).not.toBeInTheDocument()
  })

  it('has a bordered link back to the Agent page with a back arrow, and no breadcrumb', async () => {
    historyPage()
    const back = await screen.findByRole('link', { name: 'Back to the agent' })
    expect(back).toHaveAttribute('href', '/agent')
    expect(back).toHaveClass('vp-btn', 'vp-btn-quiet')
    expect(back.querySelector('svg')).toHaveClass('lucide-arrow-left')
    expect(screen.queryByRole('navigation', { name: 'Breadcrumb' })).not.toBeInTheDocument()
  })

  it('filters by title and shows a no-match state with Reset', async () => {
    historyPage()
    const user = userEvent.setup()
    await conversations()
    await user.type(screen.getByLabelText('Search chats'), 'TANK')
    expect(rows()).toEqual(['Free up space on tank'])
    await user.clear(screen.getByLabelText('Search chats'))
    await user.type(screen.getByLabelText('Search chats'), 'zzz')
    expect(screen.getByText('No chats match “zzz”')).toBeVisible()
    const resets = screen.getAllByRole('button', { name: 'Reset search and filters' })
    expect(resets).toHaveLength(2) // the FilterBar's, and the no-match state's own
    await user.click(resets[1])
    expect(rows()).toHaveLength(3)
    expect(screen.getByLabelText('Search chats')).toHaveValue('')
  })

  it('treats the search text literally', async () => {
    historyPage([
      { id: id(1), title: 'a.b', updated_at: '2026-01-01T00:00:00Z', finding_id: null, finding_title: null },
      { id: id(2), title: 'axb', updated_at: '2026-01-01T00:00:00Z', finding_id: null, finding_title: null },
    ])
    await userEvent.type(await screen.findByLabelText('Search chats'), 'a.b')
    expect(rows()).toEqual(['a.b'])
  })

  it('shows titles as plain text', async () => {
    historyPage([
      {
        id: id(1),
        title: '<b>bold</b> <img src=x onerror=alert(1)>',
        updated_at: '2026-01-01T00:00:00Z',
        finding_id: null,
        finding_title: null,
      },
    ])
    const link = await screen.findByRole('link', { name: /bold/ })
    expect(link.textContent).toBe('<b>bold</b> <img src=x onerror=alert(1)>')
    expect(document.querySelector('img')).toBeNull()
    expect(document.querySelector('b')).toBeNull()
  })

  it('deletes only after a dialog that names the conversation, and removes the row', async () => {
    let items = [...ITEMS]
    const { sent } = historyPage(() => items, {
      [`DELETE /agent/conversations/${id(2)}`]: () => {
        items = items.filter((c) => c.id !== id(2))
        return { status: 204 }
      },
    })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Free up space on tank' })
    const del = screen.getByRole('button', { name: 'Delete “Free up space on tank”' })
    // An icon in the danger colour, with no visible word; the name stays for screen readers.
    expect(del).toHaveClass('row-delete')
    expect(del.querySelector('svg')?.getAttribute('class')).toMatch(/lucide-trash-?2/)
    expect(del).toHaveTextContent(/^$/)
    expect(del).toHaveAttribute('title', 'Delete chat')
    await user.click(del)
    const dialog = screen.getByRole('alertdialog', { name: 'Delete “Free up space on tank”?' })
    expect(sent(`DELETE /agent/conversations/${id(2)}`)).toHaveLength(0)
    await user.click(within(dialog).getByRole('button', { name: 'Delete chat' }))
    await vi.waitFor(() => expect(rows()).toEqual(['Why is pihole restarting?', 'Is anything wrong right now?']))
    expect(sent(`DELETE /agent/conversations/${id(2)}`)).toHaveLength(1)
  })

  it('deletes nothing when the dialog is cancelled', async () => {
    const { sent } = historyPage()
    const user = userEvent.setup()
    await conversations()
    await user.click(screen.getByRole('button', { name: 'Delete “Free up space on tank”' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(sent(`DELETE /agent/conversations/${id(2)}`)).toHaveLength(0)
  })

  it('keeps the row and says why when a delete fails', async () => {
    historyPage(ITEMS, {
      [`DELETE /agent/conversations/${id(1)}`]: { status: 500, body: { detail: 'Request failed (500)' } },
    })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: /^Delete “/ }))[0])
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete chat' }))
    expect(await screen.findByText('Request failed (500)')).toBeVisible()
    expect(rows()).toHaveLength(3)
  })

  it('says the agent is busy when delete returns 409', async () => {
    historyPage(ITEMS, {
      [`DELETE /agent/conversations/${id(1)}`]: {
        status: 409,
        body: { detail: 'The agent is answering. Try again when it has finished.', code: 'busy' },
      },
    })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: /^Delete “/ }))[0])
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete chat' }))
    expect(await screen.findByText('The agent is answering. Try again when it has finished.')).toBeVisible()
    expect(rows()).toHaveLength(3)
  })

  it('treats a conversation that is already gone as deleted', async () => {
    let items = [...ITEMS]
    historyPage(() => items, {
      [`DELETE /agent/conversations/${id(1)}`]: () => {
        items = items.slice(1) // deleted in another tab
        return { status: 404, body: { detail: 'That chat no longer exists.' } }
      },
    })
    const user = userEvent.setup()
    await user.click((await screen.findAllByRole('button', { name: /^Delete “/ }))[0])
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete chat' }))
    await vi.waitFor(() => expect(rows()).toHaveLength(2))
  })

  it('shows the empty state with a way to start', async () => {
    historyPage([])
    expect(await screen.findByText('No chats yet')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent')
    expect(screen.queryByLabelText('Search chats')).not.toBeInTheDocument()
  })

  it('shows a retryable error when the list cannot be loaded', async () => {
    let attempts = 0
    historyPage(() => ITEMS, {
      'GET /agent/conversations': () => {
        attempts += 1
        return attempts === 1 ? { networkError: true } : { body: { items: ITEMS } }
      },
    })
    expect(await screen.findByText("Couldn't load chats")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await conversations()
    expect(items()).toHaveLength(3)
  })

  it('keeps Agent marked in the navigation', async () => {
    historyPage()
    const nav = await screen.findByRole('navigation', { name: 'Main' })
    expect(within(nav).getByRole('link', { name: 'Agent' })).toHaveAttribute('aria-current', 'page')
  })
})

describe('History: Markdown the agent wrote', () => {
  it('sets code in chat and finding titles in mono, and keeps labels and dialogs plain', async () => {
    historyPage([
      {
        id: id(4),
        title: 'About: `jobs` keeps restarting',
        updated_at: '2026-01-02T15:12:00Z',
        finding_id: 4,
        finding_title: '`jobs` keeps restarting',
      },
    ])
    await conversations()
    const row = items()[0]
    expect(within(row).getAllByText('jobs', { selector: 'code' })).toHaveLength(2)
    expect(row).not.toHaveTextContent('`')
    expect(within(row).getByRole('rowheader')).toHaveAttribute('title', 'About: jobs keeps restarting')
    const remove = within(row).getByRole('button', { name: 'Delete “About: jobs keeps restarting”' })
    await userEvent.click(remove)
    expect(screen.getByRole('alertdialog', { name: 'Delete “About: jobs keeps restarting”?' })).toBeVisible()
  })
})

describe('History: bulk delete', () => {
  const url = (n: number) => `DELETE /agent/conversations/${id(n)}`
  const box = (title: string) => screen.getByRole('checkbox', { name: `Select ${title}` })

  it('lists the chosen chats, deletes each with the app header, and clears the selection', async () => {
    let items = [...ITEMS]
    const { sent, fetchMock } = historyPage(() => items, {
      [url(1)]: () => {
        items = items.filter((c) => c.id !== id(1))
        return { status: 204 }
      },
      [url(3)]: { status: 404, body: { detail: 'Not found' } },
    })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Free up space on tank' })
    await user.click(box('Why is pihole restarting?'))
    await user.click(box('Is anything wrong right now?'))
    expect(screen.getByText('2 selected')).toHaveAttribute('aria-live', 'polite')
    await user.click(screen.getByRole('button', { name: 'Delete 2 chats' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Delete 2 chats?' })
    expect(within(dialog).getByText('Why is pihole restarting?')).toBeVisible()
    expect(within(dialog).getByText('Is anything wrong right now?')).toBeVisible()
    expect(within(dialog).queryByText('Free up space on tank')).not.toBeInTheDocument()
    expect(sent(url(1))).toHaveLength(0)
    await user.click(within(dialog).getByRole('button', { name: 'Delete 2 chats' }))
    await vi.waitFor(() => expect(rows()).toEqual(['Free up space on tank']))
    expect(sent(url(1))).toHaveLength(1)
    expect(sent(url(3))).toHaveLength(1) // a 404 counts as deleted
    const call = fetchMock.mock.calls.find(([u, init]) => init?.method === 'DELETE' && u.endsWith(id(1)))!
    expect(new Headers(call[1]!.headers).get('X-Requested-With')).toBe('vegapunk')
    // The toast's text is also in a hidden announcement for screen readers: look in the visible one.
    const toasts = await screen.findByRole('region', { name: 'Notifications' })
    expect(within(toasts).getByText('Deleted 2 chats')).toBeVisible()
    expect(screen.queryByText(/couldn't delete/i)).not.toBeInTheDocument()
    expect(box('Free up space on tank')).not.toBeChecked()
  })

  it('keeps the chats that failed selected and says how many', async () => {
    historyPage(ITEMS, {
      [url(1)]: { status: 204 },
      [url(2)]: { status: 500, body: { detail: 'Request failed (500)' } },
    })
    const user = userEvent.setup()
    await screen.findByRole('link', { name: 'Free up space on tank' })
    await user.click(box('Why is pihole restarting?'))
    await user.click(box('Free up space on tank'))
    await user.click(screen.getByRole('button', { name: 'Delete 2 chats' }))
    await user.click(within(screen.getByRole('alertdialog')).getByRole('button', { name: 'Delete 2 chats' }))
    expect(await screen.findByText(/Couldn't delete 1 chat\./)).toBeVisible()
    expect(box('Free up space on tank')).toBeChecked()
    expect(screen.getByRole('button', { name: 'Delete 1 chat' })).toBeVisible()
  })

  it('cuts a long list at ten titles', async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      ...ITEMS[0],
      id: String(i).padStart(32, 'a'),
      title: `Chat ${String(i).padStart(2, '0')}`,
      updated_at: `2026-11-${String(10 + i).padStart(2, '0')}T10:00:00Z`,
    }))
    historyPage(many)
    const user = userEvent.setup()
    await conversations()
    await user.click(screen.getByRole('checkbox', { name: 'Select all' }))
    await user.click(screen.getByRole('button', { name: 'Delete 10 chats' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Delete 10 chats?' })
    expect(within(dialog).getAllByRole('listitem')).toHaveLength(10)
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    await user.click(screen.getByRole('button', { name: 'Next' }))
    expect(screen.getByRole('checkbox', { name: 'Select all' })).not.toBeChecked()
    expect(screen.queryByRole('button', { name: /^Delete \d+ chats?$/ })).not.toBeInTheDocument()
  })

  it('clears the selection when the search changes', async () => {
    historyPage()
    const user = userEvent.setup()
    await conversations()
    await user.click(box('Why is pihole restarting?'))
    expect(screen.getByRole('button', { name: 'Delete 1 chat' })).toBeVisible()
    await user.type(screen.getByRole('textbox', { name: 'Search chats' }), 'tank')
    expect(screen.queryByRole('button', { name: /^Delete \d+ chats?$/ })).not.toBeInTheDocument()
    await user.clear(screen.getByRole('textbox', { name: 'Search chats' }))
    expect(box('Why is pihole restarting?')).not.toBeChecked()
  })
})
