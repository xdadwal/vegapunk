import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { GIB, detailPayload, gitHubState, repo } from '../test-fixtures'
import { ADMIN, renderApp, stubApi, pickOption, selectValue, openOptions } from '../test-utils'

const MIB = 1024 ** 2

function detail(routes: Parameters<typeof stubApi>[0]) {
  return stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    ...routes,
  })
}

describe('Container detail: repository', () => {
  const linked = (over = {}) => ({ ...repo(), running: '2.0.0', update: 'available' as const, ...over })
  const page = (repo_link: object, extra: Parameters<typeof stubApi>[0] = {}) => {
    const api = detail({
      'GET /containers/web?range=1h': { body: detailPayload({ name: 'web', repo_link } as never) },
      'GET /github': { body: gitHubState() },
      ...extra,
    })
    renderApp('/containers/web')
    return api
  }
  const section = async () =>
    (await screen.findByRole('heading', { level: 2, name: 'Repository' })).closest('section') as HTMLElement

  it('shows the matched repository, its latest release and the running tag', async () => {
    page({ mode: 'auto', repo: linked() })
    const box = await section()
    expect(within(box).getByRole('link', { name: 'Acme/Web' })).toHaveAttribute('href', 'https://github.com/Acme/Web')
    expect(box).toHaveTextContent('matched automatically')
    expect(box).toHaveTextContent('Latest release v2.1.0, Nov 20 · running 2.0.0')
    expect(within(box).getByRole('link', { name: 'v2.1.0' })).toHaveAttribute(
      'href',
      'https://github.com/Acme/Web/releases/tag/v2.1.0',
    )
    expect(within(box).getByText('A newer release is available')).toBeVisible()
    expect(box).toHaveTextContent('A newer release never updates a container by itself; only a fix you approve can.')
    expect(selectValue(await within(box).findByLabelText('Repository'))).toBe('auto')
  })

  it('does not flag a release when the running tag is current or not a version', async () => {
    page({ mode: 'manual', repo: linked({ running: 'latest', update: 'unknown' }) })
    const box = await section()
    expect(box).toHaveTextContent('chosen by you')
    expect(within(box).queryByText('A newer release is available')).not.toBeInTheDocument()
    expect(selectValue(await within(box).findByLabelText('Repository'))).toBe('1')
  })

  it('says so when nothing matches, and when you chose none', async () => {
    page({ mode: 'auto', repo: null })
    expect(await within(await section()).findByText('No linked repository matches this container.')).toBeVisible()
  })

  it('lets you choose another repository, none, or automatic, saving at once', async () => {
    let link: object = { mode: 'auto', repo: linked() }
    const { sent } = page(link, {
      'GET /containers/web?range=1h': () => ({ body: detailPayload({ name: 'web', repo_link: link } as never) }),
      'PUT /containers/web/repo': ({ body }) => {
        link =
          (body as { mode: string }).mode === 'none' ? { mode: 'none', repo: null } : { mode: 'manual', repo: linked() }
        return { body: link }
      },
    })
    const box = await section()
    const select = await within(box).findByLabelText('Repository')
    expect(select).toHaveAccessibleDescription(/^Automatic matches this container's image or name/)
    expect((await openOptions(select)).map((o) => o.textContent)).toEqual(['Automatic', 'None', 'Acme/Web'])
    await pickOption(select, 'None')
    expect(await within(box).findByText('No repository, by your choice.')).toBeVisible()
    await pickOption(within(box).getByLabelText('Repository'), 'Acme/Web')
    expect(await within(box).findByText('chosen by you')).toBeVisible()
    expect(sent('PUT /containers/web/repo')).toEqual([{ mode: 'none' }, { mode: 'manual', repo_id: 1 }])
  })

  it('shows why a choice could not be saved', async () => {
    page(
      { mode: 'auto', repo: linked() },
      {
        'PUT /containers/web/repo': { status: 422, body: { detail: "That repository isn't linked." } },
      },
    )
    const box = await section()
    await pickOption(await within(box).findByLabelText('Repository'), 'None')
    expect(await within(box).findByText("That repository isn't linked.")).toBeVisible()
  })

  it('points to Settings when no repositories are linked at all', async () => {
    page({ mode: 'auto', repo: null }, { 'GET /github': { body: gitHubState({ repos: [] }) } })
    const box = await section()
    expect(await within(box).findByRole('link', { name: 'Link one in Settings' })).toHaveAttribute(
      'href',
      '/settings?tab=github',
    )
    expect(within(box).queryByLabelText('Repository')).not.toBeInTheDocument()
  })

  it('has no repository section when the server sends no link', async () => {
    detail({ 'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) } })
    renderApp('/containers/web')
    await screen.findByRole('heading', { level: 2, name: 'CPU and memory' })
    expect(screen.queryByRole('heading', { name: 'Repository' })).not.toBeInTheDocument()
  })
})

describe('Container detail', () => {
  it('offers to ask the agent about the container', async () => {
    detail({ 'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) } })
    renderApp('/containers/web')
    expect(await screen.findByRole('link', { name: 'Chat with agent' })).toHaveAttribute('href', '/agent?container=web')
  })

  it('offers to continue the conversation the container already has', async () => {
    detail({ 'GET /containers/web?range=1h': { body: detailPayload({ name: 'web', conversation_id: 'c 1' }) } })
    renderApp('/containers/web')
    expect(await screen.findByRole('link', { name: 'Chat with agent' })).toHaveAttribute('href', '/agent?c=c%201')
  })

  it('offers no agent link for a container that does not exist', async () => {
    detail({ 'GET /containers/nope?range=1h': { status: 404, body: { detail: 'No container named nope' } } })
    renderApp('/containers/nope')
    expect(await screen.findByText('No container named “nope”')).toBeVisible()
    expect(screen.queryByRole('link', { name: /about this container|with the agent/i })).not.toBeInTheDocument()
  })

  it('shows the container, its stats and both charts', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({
          name: 'web',
          image: 'nginx:1',
          restart_count: 3,
          restarts_24h: 2,
          cpu_pct: 4,
          mem_used: 512 * MIB,
          mem_limit: GIB,
        }),
      },
    })
    renderApp('/containers/web')
    expect(await screen.findByText('Running')).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: 'web' })).toBeVisible()
    // The image and the last sync under the name, as Host gives its count and last sync.
    expect(screen.getByText('nginx:1 · last sync 4s ago')).toBeVisible()
    // What the facts list held is in the header and the cards now.
    expect(screen.queryByLabelText('Container facts')).not.toBeInTheDocument()
    const stat = (label: string) =>
      [...document.querySelectorAll<HTMLElement>('.vp-stat')].find(
        (el) => el.querySelector('.vp-stat-label')?.textContent === label,
      ) as HTMLElement
    expect(stat('CPU')).toHaveClass('vp-stat-compact')
    expect(within(stat('CPU')).getByText('4.0')).toBeVisible()
    expect(within(stat('CPU')).getByRole('img', { name: 'CPU trend, last hour' })).toBeInTheDocument()
    expect(within(stat('Memory used')).getByText('512.0 MiB')).toBeVisible()
    expect(within(stat('Memory used')).getByText('of 1.0 GiB')).toBeVisible()
    expect(within(stat('Memory used')).getByRole('img', { name: 'Memory trend, last hour' })).toBeInTheDocument()
    expect(within(stat('Restarts')).getByText('3')).toBeVisible()
    expect(within(stat('Restarts')).getByText('2 in the last 24 h')).toBeVisible()
    expect(within(stat('Uptime')).getByText('3 hours')).toBeVisible()
    expect(within(stat('Uptime')).getByText(/^since .* UTC$/)).toBeVisible()
    // One section for both charts, titled without the range; the range tabs sit just above it.
    const section = screen.getByRole('heading', { level: 2, name: 'CPU and memory' }).closest('section') as HTMLElement
    expect(within(section).getByRole('heading', { level: 3, name: 'CPU' })).toBeVisible()
    expect(within(section).getByRole('heading', { level: 3, name: 'Memory used' })).toBeVisible()
    expect(within(section).getByRole('img', { name: 'CPU, last hour' })).toBeInTheDocument()
    expect(within(section).getByRole('img', { name: 'Memory used, last hour' })).toBeInTheDocument()
    const tabs = screen.getByRole('tablist', { name: 'Time range' })
    expect(stat('CPU').compareDocumentPosition(tabs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(tabs.compareDocumentPosition(section) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(crumbs).getByRole('link', { name: 'Containers' })).toHaveAttribute('href', '/containers')
  })

  it('draws CPU and memory full width, then disk and network charts in pairs', async () => {
    detail({ 'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) } })
    renderApp('/containers/web')
    const usage = (await screen.findByRole('heading', { level: 2, name: 'CPU and memory' })).closest(
      'section',
    ) as HTMLElement
    for (const name of ['CPU', 'Memory used']) {
      const card = within(usage).getByRole('heading', { level: 3, name }).closest('.vp-card') as HTMLElement
      expect(card.parentElement).not.toHaveClass('host-charts') // full width, like Host's CPU
    }
    const disk = screen.getByRole('heading', { level: 2, name: 'Disk' }).closest('section') as HTMLElement
    // The fixture never reads from disk: that chart says so instead of drawing a flat line.
    const reads = within(disk).getByRole('heading', { level: 3, name: 'Disk reads' }).closest('.vp-card') as HTMLElement
    expect(within(reads).getByRole('status')).toHaveTextContent('No activity in this range')
    expect(within(disk).getByRole('img', { name: 'Disk writes, last hour' })).toBeInTheDocument()
    const net = screen.getByRole('heading', { level: 2, name: 'Network' }).closest('section') as HTMLElement
    expect(within(net).getByRole('img', { name: 'Received, last hour' })).toBeInTheDocument()
    expect(within(net).getByRole('img', { name: 'Sent, last hour' })).toBeInTheDocument()
    expect(within(net).getByRole('heading', { level: 3, name: 'Received' }).closest('.host-charts')).not.toBeNull()
  })

  it('hides disk and network for a container Docker gives no counters for', async () => {
    const payload = detailPayload({ name: 'web' })
    payload.metrics.points = payload.metrics.points.map((p) => ({
      ...p,
      net_rx: null,
      net_tx: null,
      disk_read: null,
      disk_write: null,
    }))
    detail({ 'GET /containers/web?range=1h': { body: payload } })
    renderApp('/containers/web')
    await screen.findByRole('heading', { level: 2, name: 'CPU and memory' })
    expect(screen.queryByRole('heading', { level: 2, name: 'Disk' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 2, name: 'Network' })).not.toBeInTheDocument()
  })

  it('says "no limit" for unlimited memory', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({ name: 'web', mem_limit: null }),
      },
    })
    renderApp('/containers/web')
    expect(await screen.findByText('no limit')).toBeVisible()
  })

  it('switches the range, reloads, and renames the charts', async () => {
    detail({
      'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) },
      'GET /containers/web?range=6h': {
        body: detailPayload({ name: 'web' }, '6h'),
      },
    })
    renderApp('/containers/web')
    const tabs = await screen.findByRole('tablist', { name: 'Time range' })
    expect(within(tabs).getByRole('tab', { name: '1 h' })).toHaveAttribute('aria-selected', 'true')
    await userEvent.click(within(tabs).getByRole('tab', { name: '6 h' }))
    expect(await screen.findByRole('img', { name: 'CPU, last 6 hours' })).toBeVisible()
    expect(within(tabs).getByRole('tab', { name: '6 h' })).toHaveAttribute('aria-selected', 'true')
  })

  it('keeps the range in the URL', async () => {
    detail({
      'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) },
      'GET /containers/web?range=6h': { body: detailPayload({ name: 'web' }, '6h') },
    })
    renderApp('/containers/web', { probe: true })
    const tabs = await screen.findByRole('tablist', { name: 'Time range' })
    await userEvent.click(within(tabs).getByRole('tab', { name: '6 h' }))
    expect(screen.getByTestId('location')).toHaveTextContent('/containers/web?range=6h')
  })

  it('opens on the range the URL names', async () => {
    detail({
      'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) },
      'GET /containers/web?range=6h': { body: detailPayload({ name: 'web' }, '6h') },
    })
    renderApp('/containers/web?range=6h')
    expect(await screen.findByRole('img', { name: 'CPU, last 6 hours' })).toBeVisible()
  })

  it('opens on 1 h for a range it does not know', async () => {
    detail({ 'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) } })
    renderApp('/containers/web?range=2y')
    const tabs = await screen.findByRole('tablist', { name: 'Time range' })
    expect(within(tabs).getByRole('tab', { name: '1 h' })).toHaveAttribute('aria-selected', 'true')
  })

  it('moves between range tabs with the arrow keys', async () => {
    detail({
      'GET /containers/web?range=1h': { body: detailPayload({ name: 'web' }) },
      'GET /containers/web?range=6h': {
        body: detailPayload({ name: 'web' }, '6h'),
      },
    })
    renderApp('/containers/web')
    const first = await screen.findByRole('tab', { name: '1 h' })
    first.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(await screen.findByRole('img', { name: 'CPU, last 6 hours' })).toBeVisible()
    expect(screen.getByRole('tab', { name: '6 h' })).toHaveFocus()
  })

  it('handles names with dots, dashes and underscores', async () => {
    const { fetchMock } = detail({
      'GET /containers/my-app_1.web?range=1h': {
        body: detailPayload({ name: 'my-app_1.web' }),
      },
    })
    renderApp('/containers/my-app_1.web')
    expect(await screen.findByRole('heading', { level: 1, name: 'my-app_1.web' })).toBeVisible()
    // The heading comes from the address, so it can be on screen before the request is made.
    await vi.waitFor(() =>
      expect(fetchMock).toHaveBeenCalledWith('/api/containers/my-app_1.web?range=1h', expect.anything()),
    )
  })

  it('shows a not-found state for an unknown name', async () => {
    detail({
      'GET /containers/ghost?range=1h': {
        status: 404,
        body: { detail: 'No container named ghost' },
      },
    })
    renderApp('/containers/ghost')
    expect(await screen.findByText('No container named “ghost”')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Back to containers' })).toHaveAttribute('href', '/containers')
  })

  it('says when a stopped container stopped and its exit code, in place of uptime', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({
          name: 'web',
          state: 'exited',
          status: 'offline',
          cpu_pct: null,
          mem_used: null,
          mem_limit: null,
          stopped_at: new Date(Date.now() - 3 * 3600_000).toISOString(),
          exit_code: 1,
        }),
      },
    })
    renderApp('/containers/web')
    const card = (await screen.findByText('Stopped')).closest('.vp-stat') as HTMLElement
    expect(within(card).getByText('3 h ago')).toBeVisible()
    expect(within(card).getByText('code 1')).toBeVisible()
    expect(screen.queryByText('Uptime')).not.toBeInTheDocument()
    // The badge and this card say it; no alert repeats it.
    expect(screen.queryByText("This container isn't running.")).not.toBeInTheDocument()
  })

  it('leaves out a clean exit code', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({
          name: 'web',
          state: 'exited',
          status: 'offline',
          stopped_at: new Date(Date.now() - 3 * 3600_000).toISOString(),
          exit_code: 0,
        }),
      },
    })
    renderApp('/containers/web')
    const card = (await screen.findByText('Stopped')).closest('.vp-stat') as HTMLElement
    expect(within(card).queryByText(/code/)).not.toBeInTheDocument()
  })

  it('says when the container was removed, and still shows its history', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({
          name: 'web',
          removed: true,
          status: 'offline',
          cpu_pct: null,
          mem_used: null,
          mem_limit: null,
        }),
      },
    })
    renderApp('/containers/web')
    expect(await screen.findByText('This container was removed from the host.')).toBeVisible()
    expect(screen.getByRole('img', { name: 'CPU, last hour' })).toBeInTheDocument()
  })

  it('shows empty charts, not an error, when there are no samples yet', async () => {
    const payload = detailPayload({ name: 'web' })
    payload.metrics.points = []
    detail({ 'GET /containers/web?range=1h': { body: payload } })
    renderApp('/containers/web')
    expect(await screen.findAllByText('No data yet')).toHaveLength(2) // CPU and Memory used
  })

  it('shows a retryable error when the page cannot be loaded', async () => {
    let attempts = 0
    detail({
      'GET /containers/web?range=1h': () => {
        attempts += 1
        return attempts === 1 ? { networkError: true } : { body: detailPayload({ name: 'web' }) }
      },
    })
    renderApp('/containers/web')
    expect(await screen.findByText("Couldn't load this container")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'web' })).toBeVisible()
  })

  it('does not call a removed container running', async () => {
    detail({
      'GET /containers/web?range=1h': {
        body: detailPayload({
          name: 'web',
          state: 'running',
          removed: true,
          status: 'offline',
          cpu_pct: null,
          mem_used: null,
          mem_limit: null,
        }),
      },
    })
    renderApp('/containers/web')
    expect(await screen.findByText('This container was removed from the host.')).toBeVisible()
    expect(screen.queryByText(/running/)).not.toBeInTheDocument()
    expect(within(screen.getByText('Uptime').closest('.vp-stat') as HTMLElement).getByText('—')).toBeVisible()
  })
})

describe('Container detail: first load', () => {
  it('shows the page in grey: cards, then CPU and memory, Disk and Network chart cards', async () => {
    detail({ 'GET /containers/web?range=1h': () => new Promise<never>(() => {}) })
    renderApp('/containers/web')
    expect(await screen.findByText('Loading the container')).toHaveClass('vp-sr-only')
    const region = document.querySelector('[aria-busy="true"]') as HTMLElement
    expect(region.querySelectorAll('.overview-stats .vp-stat')).toHaveLength(4)
    const headings = [...region.querySelectorAll('h2')].map((h) => h.textContent)
    expect(headings).toEqual(['CPU and memory', 'Disk', 'Network'])
    const charts = [...region.querySelectorAll('.host-chart-title')].map((h) => h.textContent)
    expect(charts).toEqual(['CPU', 'Memory used', 'Disk reads', 'Disk writes', 'Received', 'Sent'])
  })
})
