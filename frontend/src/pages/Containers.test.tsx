import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { containerItem, hostPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi, pickOption, selectValue } from '../test-utils'

const MIB = 1024 ** 2

const WEB = containerItem({
  id: '1',
  name: 'web',
  image: 'nginx:1',
  cpu_pct: 5,
  mem_used: 512 * MIB,
  mem_limit: 1024 * MIB,
})
const DB = containerItem({
  id: '2',
  name: 'db',
  image: 'postgres:16',
  state: 'exited',
  status: 'offline',
  cpu_pct: null,
  mem_used: null,
  mem_limit: null,
})
const CACHE = containerItem({
  id: '3',
  name: 'cache',
  image: 'redis:7',
  state: 'restarting',
  status: 'degraded',
  restart_count: 2,
  cpu_pct: null,
  mem_used: null,
  mem_limit: null,
})

function list(items = [DB, CACHE, WEB], extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /host': { body: hostPayload() },
    'GET /host/metrics?range=1h': {
      body: { range: '1h', resolution_seconds: 15, points: [] },
    },
    'GET /containers': { body: { total: items.length, items } },
    ...extra,
  })
}

const names = () => screen.queryAllByRole('rowheader').map((c) => c.textContent)
const rowOf = (name: string) => screen.getByRole('rowheader', { name }).closest('tr') as HTMLElement

describe('Containers', () => {
  it('shows placeholder rows before the first list arrives, then the list', async () => {
    // Every request waits until the test answers; the test answers only once one was made.
    const pending: ((reply: { body: unknown }) => void)[] = []
    list(undefined, { 'GET /containers': () => new Promise((resolve) => pending.push(resolve)) })
    const { container } = renderApp('/containers')
    expect(await screen.findByText('Loading containers')).toHaveClass('vp-sr-only')
    expect(container.querySelectorAll('table[aria-busy="true"] .vp-tr-skel')).toHaveLength(5)
    // The filters are already in place, so nothing moves when the list arrives.
    expect(screen.getByRole('textbox', { name: 'Search containers' })).toBeVisible()
    // Search fields say what they search, as History's does ("Search by chat title").
    expect(screen.getByRole('textbox', { name: 'Search containers' })).toHaveAttribute(
      'placeholder',
      'Search by name or image',
    )
    await waitFor(() => expect(pending.length).toBeGreaterThan(0))
    for (const answer of pending) answer({ body: { total: 1, items: [WEB] } })
    expect(await screen.findByRole('table', { name: 'Containers' })).toBeVisible()
    expect(screen.queryByText('Loading containers')).not.toBeInTheDocument()
  })

  it("names a container's linked repository and flags a newer release", async () => {
    const repo = { owner: 'Acme', name: 'Web', url: 'https://github.com/Acme/Web' }
    list([{ ...WEB, repo: { ...repo, update: 'available' } }, { ...DB, repo: { ...repo, update: 'current' } }, CACHE])
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(rowOf('web')).toHaveTextContent('Acme/Web · newer release')
    expect(rowOf('db')).toHaveTextContent('Acme/Web')
    expect(rowOf('db')).not.toHaveTextContent('newer release')
  })

  it('makes each whole row a link target, through the name', async () => {
    list()
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(rowOf('web')).toHaveClass('vp-tr-link')
    expect(within(rowOf('web')).getByRole('link', { name: 'web' })).toHaveClass('vp-row-link')
  })

  it('lists containers worst first, with counts above', async () => {
    list([WEB, CACHE, DB])
    renderApp('/containers')
    expect(await screen.findByText('3 Docker containers · 1 running')).toBeVisible()
    expect(names()).toEqual(['db', 'cache', 'web'])
    expect(within(rowOf('db')).getByText('Exited')).toBeVisible()
    expect(within(rowOf('cache')).getByText('Restarting')).toBeVisible()
    expect(within(rowOf('web')).getByText('Running')).toBeVisible()
    expect(screen.getByRole('columnheader', { name: 'Status' })).toHaveAttribute('aria-sort', 'ascending')
  })

  it('sorts by a column, busiest first for CPU', async () => {
    list([WEB, CACHE, DB, containerItem({ id: '4', name: 'busy', cpu_pct: 80 })])
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    await userEvent.click(screen.getByRole('button', { name: 'CPU' }))
    expect(names()).toEqual(['busy', 'web', 'cache', 'db'])
  })

  it("says under a stopped container's status when it stopped, and its exit code unless 0", async () => {
    const ago = (h: number) => new Date(Date.now() - h * 3600_000).toISOString()
    list([
      WEB,
      { ...DB, stopped_at: ago(3), exit_code: 1 },
      containerItem({ id: '9', name: 'job', state: 'exited', status: 'offline', stopped_at: ago(50), exit_code: 0 }),
    ])
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(within(rowOf('db')).getByText('stopped 3 h ago · code 1')).toHaveClass('container-stop')
    expect(within(rowOf('job')).getByText('stopped 2 days ago')).toBeVisible()
    expect(rowOf('web').querySelector('.container-stop')).toBeNull()
  })

  it('offers Ask agent on every container, running or not', async () => {
    list()
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(within(rowOf('db')).getByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent?container=db')
    expect(within(rowOf('web')).getByRole('link', { name: 'Ask agent' })).toHaveAttribute(
      'href',
      '/agent?container=web',
    )
  })

  it('shows the pager even when everything fits on one page', async () => {
    list()
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(screen.getByText('1–3 of 3')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
  })

  it('pages through containers ten at a time', async () => {
    const many = Array.from({ length: 25 }, (_, i) =>
      containerItem({ id: `c${i}`, name: `app${String(i).padStart(2, '0')}` }),
    )
    list(many)
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(names()).toHaveLength(10)
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(names()).toHaveLength(10)
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(names()).toHaveLength(5)
  })

  it('uses the singular for one container', async () => {
    list([WEB])
    renderApp('/containers')
    expect(await screen.findByText('1 Docker container · 1 running')).toBeVisible()
  })

  it('shows CPU, memory and restarts on each row', async () => {
    list([
      containerItem({ ...WEB, restart_count: 2 }),
      containerItem({
        id: '9',
        name: 'one',
        restart_count: 1,
        cpu_pct: 2,
        mem_used: 100 * MIB,
        mem_limit: null,
      }),
    ])
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    const cells = (name: string) =>
      within(rowOf(name))
        .getAllByRole('cell')
        .map((c) => c.textContent)
    expect(cells('web').slice(2, 5)).toEqual(['5.0%', '512.0 MiB', '2'])
    expect(cells('one').slice(2, 5)).toEqual(['2.0%', '100.0 MiB', '1'])
  })

  it('shows dashes for a container with no sample', async () => {
    list([DB])
    renderApp('/containers')
    await screen.findByRole('table', { name: 'Containers' })
    expect(
      within(rowOf('db'))
        .getAllByRole('cell')
        .slice(2, 4)
        .map((c) => c.textContent),
    ).toEqual(['—', '—'])
  })

  it('shows the image', async () => {
    list([WEB])
    renderApp('/containers')
    expect(await screen.findByText('nginx:1')).toBeVisible()
  })

  it('filters by text on name or image, and by status, and resets', async () => {
    list()
    renderApp('/containers')
    const user = userEvent.setup()
    await screen.findByText('3 Docker containers · 1 running')
    const barReset = screen.getByRole('button', { name: 'Reset search and filters' })
    expect(barReset).toBeDisabled()
    // Every search box uses the body font, like the other filters.
    expect(screen.getByLabelText('Search containers')).not.toHaveClass('vp-input-mono')

    await user.type(screen.getByLabelText('Search containers'), 'REDIS')
    expect(names()).toEqual(['cache'])
    expect(barReset).toBeEnabled()
    expect(screen.getByText('Showing 1 of 3')).toHaveAttribute('aria-live', 'polite')
    await user.clear(screen.getByLabelText('Search containers'))
    await user.type(screen.getByLabelText('Search containers'), 'we')
    expect(names()).toEqual(['web'])

    await user.clear(screen.getByLabelText('Search containers'))
    await pickOption(screen.getByLabelText('Status'), 'Exited or dead')
    expect(names()).toEqual(['db'])

    await user.type(screen.getByLabelText('Search containers'), 'zzz')
    expect(screen.getByText('No containers match “zzz”')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Reset' })).not.toBeInTheDocument()
    await user.click(barReset)
    expect(names()).toEqual(['db', 'cache', 'web'])
    expect(selectValue(screen.getByLabelText('Status'))).toBe('any')
    expect(barReset).toBeDisabled()
  })

  it('treats the search text literally', async () => {
    list([containerItem({ name: 'a.b' }), containerItem({ id: '2', name: 'axb' })])
    renderApp('/containers')
    await userEvent.type(await screen.findByLabelText('Search containers'), 'a.b')
    expect(names()).toEqual(['a.b'])
  })

  it('keeps the header counts unfiltered while filtering', async () => {
    list()
    renderApp('/containers')
    await userEvent.type(await screen.findByLabelText('Search containers'), 'web')
    expect(screen.getByText('3 Docker containers · 1 running')).toBeVisible()
  })

  it('shows the empty message when Docker reports nothing', async () => {
    list([])
    renderApp('/containers')
    expect(await screen.findByText('No containers')).toBeVisible()
    expect(screen.getByText('Docker reports no containers on this host.')).toBeVisible()
  })

  it('shows the Docker error above the list and keeps the stored list', async () => {
    const host = hostPayload()
    host.capture.sources.docker = {
      ok: false,
      stale: false,
      last_success_at: null,
      error: "Can't reach Docker at unix:///x.",
    }
    list([WEB], { 'GET /host': { body: host } })
    renderApp('/containers')
    expect(await screen.findByText("Can't reach Docker")).toBeVisible()
    expect(screen.getByRole('link', { name: 'web' })).toBeVisible()
  })

  it('keeps search, filter and sort in the URL, and leaves an untouched list at its plain address', async () => {
    list([WEB, CACHE, DB, containerItem({ id: '4', name: 'busy', cpu_pct: 80 })])
    renderApp('/containers', { probe: true })
    await screen.findByRole('table', { name: 'Containers' })
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/containers$/)
    await userEvent.click(screen.getByRole('button', { name: 'CPU' }))
    await pickOption(screen.getByRole('combobox', { name: 'Status' }), 'Running')
    expect(screen.getByTestId('location')).toHaveTextContent('/containers?sort=cpu_pct&dir=desc&status=online')
  })

  it('opens filtered, sorted and paged from the URL, ignoring values it does not know', async () => {
    const many = Array.from({ length: 12 }, (_, i) => containerItem({ id: `w${i}`, name: `web-${i + 10}` }))
    list([...many, DB])
    renderApp('/containers?status=online&sort=name&dir=desc&page=2')
    await screen.findByRole('table', { name: 'Containers' })
    expect(selectValue(screen.getByRole('combobox', { name: 'Status' }))).toBe('online')
    expect(names()).toEqual(['web-11', 'web-10'])
  })

  it('treats values it does not know as the defaults', async () => {
    list()
    renderApp('/containers?status=nonsense&sort=nope&dir=up&page=x')
    await screen.findByRole('table', { name: 'Containers' })
    expect(selectValue(screen.getByRole('combobox', { name: 'Status' }))).toBe('any')
    expect(names()).toEqual(['db', 'cache', 'web'])
  })

  it('links each row to its detail page', async () => {
    list([containerItem({ name: 'my-app_1.web' })])
    renderApp('/containers')
    expect(await screen.findByRole('link', { name: 'my-app_1.web' })).toHaveAttribute(
      'href',
      '/containers/my-app_1.web',
    )
  })

  it('adds Containers to the navigation and keeps it marked on a detail page', async () => {
    list()
    renderApp('/containers')
    const nav = await screen.findByRole('navigation', { name: 'Main' })
    expect(within(nav).getByRole('link', { name: 'Containers' })).toHaveAttribute('aria-current', 'page')
  })

  it('shows a retryable error when the list cannot be loaded', async () => {
    let attempts = 0
    list([WEB], {
      'GET /containers': () => {
        attempts += 1
        return attempts === 1 ? { networkError: true } : { body: { total: 1, items: [WEB] } }
      },
    })
    renderApp('/containers')
    expect(await screen.findByText("Couldn't load containers")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('link', { name: 'web' })).toBeVisible()
  })

  it('does not say Docker is empty when Docker has never been read', async () => {
    const host = hostPayload({ latest: null })
    host.capture.sources.docker = {
      ok: false,
      stale: false,
      last_success_at: null,
      error: "Can't reach Docker at unix:///x.",
    }
    list([], { 'GET /host': { body: host } })
    renderApp('/containers')
    expect(await screen.findByText('No containers recorded yet')).toBeVisible()
    expect(screen.getByText("Vegapunk hasn't read Docker successfully yet.")).toBeVisible()
    expect(screen.queryByText('Docker reports no containers on this host.')).not.toBeInTheDocument()
    expect(screen.getByText("Can't reach Docker")).toBeVisible()
  })
})
