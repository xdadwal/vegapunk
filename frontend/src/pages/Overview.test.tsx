import { act, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import {
  SOURCE_NEVER,
  SOURCE_OK,
  containerItem,
  findingItem,
  findingList,
  hostPayload,
  metricsPayload,
} from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const BASE = {
  'GET /setup/status': { body: { admin_created: true } },
  'GET /me': { body: ADMIN },
  'GET /host/metrics?range=1h': { body: metricsPayload() },
}

function withHost(host: unknown, extra: Parameters<typeof stubApi>[0] = {}) {
  return stubApi({ ...BASE, 'GET /host': typeof host === 'function' ? (host as never) : { body: host }, ...extra })
}

/** The stat card with this label. */
function statCard(label: string): HTMLElement {
  const card = screen
    .getAllByText(label)
    .map((el) => el.closest('.vp-stat'))
    .find(Boolean)
  if (!card) throw new Error(`No stat card labelled ${label}`)
  return card as HTMLElement
}

async function waitForStat(label: string): Promise<HTMLElement> {
  await screen.findAllByText(label)
  return statCard(label)
}

async function tick(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

describe('Overview', () => {
  it('makes the containers card a link to the Containers page, as a lifting card', async () => {
    withHost(hostPayload())
    renderApp('/')
    const link = await screen.findByRole('link', { name: 'Containers running' })
    expect(link).toHaveAttribute('href', '/containers')
    expect(link.closest('.vp-card')).toHaveClass('vp-card-linked')
  })

  it('shows a hosts card linked to the host page, naming the host while it reports', async () => {
    withHost(hostPayload())
    renderApp('/')
    const link = await screen.findByRole('link', { name: 'Hosts online' })
    expect(link).toHaveAttribute('href', '/hosts/local')
    expect(link.closest('.vp-card')).toHaveClass('vp-card-linked')
    const card = statCard('Hosts online')
    expect(within(card).getByText('1 of 1')).toBeVisible()
    expect(within(card).getByText('nas-01')).toBeVisible()
  })

  it('counts the host as not online when it has stopped reporting, and says when it last did', async () => {
    const quiet = {
      ...SOURCE_OK,
      ok: false,
      error: 'read failed',
      last_success_at: new Date(Date.now() - 3 * 60_000).toISOString(),
    }
    withHost(hostPayload({ capture: { interval_seconds: 15, sources: { host: quiet, docker: SOURCE_OK } } }))
    renderApp('/')
    const card = await waitForStat('Hosts online')
    expect(within(card).getByText('0 of 1')).toBeVisible()
    expect(within(card).getByText('nas-01 last reported 3 min ago')).toBeVisible()
  })

  it('sets every stat card compact so five fit one row', async () => {
    withHost(hostPayload())
    renderApp('/')
    await screen.findByRole('link', { name: 'Hosts online' })
    for (const label of ['Hosts online', 'Containers running', 'Average CPU', 'Memory used', 'Storage used'])
      expect(statCard(label)).toHaveClass('vp-stat-compact')
  })

  it('places Needs attention after the stat cards', async () => {
    withHost(hostPayload(), {
      'GET /findings?status=open': {
        body: findingList([findingItem({ id: 'f/1', title: 'Problem', subject: 'svc' })]),
      },
    })
    renderApp('/')
    const attention = await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    const stats = statCard('Storage used')
    expect(stats.compareDocumentPosition(attention) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('has no header link and no chart: the Hosts online card leads to the host', async () => {
    withHost(hostPayload())
    renderApp('/')
    await screen.findByRole('link', { name: 'Hosts online' })
    expect(await screen.findByRole('img', { name: 'Average CPU, last hour' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Host details' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'CPU and memory, last hour' })).not.toBeInTheDocument()
    expect(screen.queryByRole('img', { name: 'CPU and memory, last hour' })).not.toBeInTheDocument()
  })

  it('shows the host and the stats', async () => {
    withHost(hostPayload())
    renderApp('/')
    expect(await screen.findByText(/^1 host and 12 containers · last sync \d+s ago$/)).toBeVisible()
    expect(screen.queryByText(/Last capture/)).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Overview' })).toBeVisible()
    const stat = (label: string) => statCard(label)
    expect(within(stat('Containers running')).getByText('11 of 12')).toBeVisible()
    expect(within(stat('Average CPU')).getByText('23')).toBeVisible()
    expect(within(stat('Memory used')).getByText('25')).toBeVisible()
    expect(within(stat('Memory used')).getByText('4.0 GiB of 16.0 GiB')).toBeVisible()
    expect(within(stat('Storage used')).getByText('40')).toBeVisible()
    expect(within(stat('Storage used')).getByText('8.0 GiB of 20.0 GiB')).toBeVisible()
  })

  it('draws a trend on each stat from the last hour', async () => {
    withHost(hostPayload())
    renderApp('/')
    expect(await screen.findByRole('img', { name: 'Average CPU, last hour' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Memory, last hour' })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Storage, last hour' })).toBeInTheDocument()
  })

  it('shows a dash and no percentage when CPU is not known yet', async () => {
    const host = hostPayload()
    host.latest!.cpu_pct = null
    withHost(host)
    renderApp('/')
    await screen.findByText('Containers running')
    const cpu = statCard('Average CPU')
    expect(within(cpu).getByText('—')).toBeVisible()
    expect(within(cpu).queryByText('%')).not.toBeInTheDocument()
  })

  it.each([
    [0, null],
    [1, '1 needs attention'],
    [3, '3 need attention'],
  ])('says how many containers need attention (%i)', async (count, text) => {
    withHost(hostPayload({ containers: { total: 12, running: 12 - count, needs_attention: count } }))
    renderApp('/')
    await screen.findByText('Containers running')
    if (text) expect(screen.getByText(text)).toBeVisible()
    else expect(screen.queryByText(/need/)).not.toBeInTheDocument()
  })

  it('shows the Docker error', async () => {
    const host = hostPayload()
    host.capture.sources.docker = {
      ok: false,
      stale: false,
      last_success_at: null,
      error: "Can't reach Docker at unix:///x.",
    }
    withHost(host)
    renderApp('/')
    const alert = await screen.findByRole('alert')
    expect(within(alert).getByText("Can't reach Docker")).toBeVisible()
    expect(within(alert).getByText("Can't reach Docker at unix:///x.")).toBeVisible()
  })

  it('shows when host metrics cannot be read', async () => {
    const host = hostPayload()
    host.capture.sources.host = { ok: false, stale: false, last_success_at: null, error: 'Permission denied' }
    withHost(host)
    renderApp('/')
    expect(await screen.findByText("Can't read host metrics")).toBeVisible()
    expect(screen.getByText('Permission denied')).toBeVisible()
  })

  it('warns when a source has gone stale', async () => {
    const host = hostPayload()
    host.capture.sources.docker = { ok: true, stale: true, last_success_at: '2026-11-26T15:12:00Z', error: null }
    withHost(host)
    renderApp('/')
    expect(await screen.findByText('Data is out of date')).toBeVisible()
    expect(screen.getByText('Nothing has been captured since 3:12 PM UTC.')).toBeVisible()
  })

  it('does not call a failing source stale as well', async () => {
    const host = hostPayload()
    host.capture.sources.docker = { ok: false, stale: true, last_success_at: '2026-11-26T15:12:00Z', error: 'down' }
    withHost(host)
    renderApp('/')
    await screen.findByText("Can't reach Docker")
    expect(screen.queryByText('Data is out of date')).not.toBeInTheDocument()
  })

  it('shows the starting-up message before the first capture', async () => {
    withHost(
      hostPayload({
        latest: null,
        hostname: null,
        os: null,
        docker_version: null,
        boot_time: null,
        containers: { total: 0, running: 0, needs_attention: 0 },
        capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } },
      }),
    )
    renderApp('/')
    expect(await screen.findByText('Nothing to show yet')).toBeVisible()
    expect(screen.getByText('Vegapunk is starting its first capture.')).toBeVisible()
    expect(screen.queryByText('Containers running')).not.toBeInTheDocument()
  })

  it('shows dashes, not nothing, when only Docker has been read', async () => {
    const host = hostPayload({ latest: null })
    host.capture.sources.host = { ok: false, stale: false, last_success_at: null, error: 'Permission denied' }
    withHost(host)
    renderApp('/')
    expect(await screen.findByText('Containers running')).toBeVisible()
    expect(screen.queryByText('Nothing to show yet')).not.toBeInTheDocument()
  })

  it('shows a retryable error when the first load fails, then recovers', async () => {
    let attempts = 0
    withHost(() => {
      attempts += 1
      return attempts === 1 ? { networkError: true } : { body: hostPayload() }
    })
    renderApp('/')
    expect(await screen.findByText("Couldn't load the overview")).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Containers running')).toBeVisible()
  })

  it("shows the page's shape, five stat cards and Needs attention, rather than a blank page", async () => {
    withHost(() => new Promise<never>(() => {}))
    renderApp('/')
    expect(await screen.findByRole('heading', { name: 'Overview' })).toBeVisible()
    expect(screen.getByText('Loading the overview')).toHaveClass('vp-sr-only')
    const region = document.querySelector('[aria-busy="true"]') as HTMLElement
    expect(region.querySelectorAll('.overview-stats .vp-card .vp-stat')).toHaveLength(5)
    expect(region).toHaveTextContent('Needs attention')
  })
})

describe('Overview polling', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('polls again after five seconds and clears a Docker error when Docker returns', async () => {
    let call = 0
    const { fetchMock } = withHost(() => {
      call += 1
      const host = hostPayload()
      if (call === 1)
        host.capture.sources.docker = { ok: false, stale: false, last_success_at: null, error: "Can't reach Docker" }
      return { body: host }
    })
    renderApp('/')
    await tick(0)
    expect(screen.getByText("Can't reach Docker", { selector: '.vp-alert-title' })).toBeVisible()
    await tick(5000)
    expect(screen.queryByText("Can't reach Docker")).not.toBeInTheDocument()
    expect(fetchMock.mock.calls.filter(([url]) => url === '/api/host')).toHaveLength(2)
  })

  it('keeps the last data and warns when a later poll fails', async () => {
    let call = 0
    withHost(() => {
      call += 1
      return call === 1 ? { body: hostPayload() } : { networkError: true }
    })
    renderApp('/')
    await tick(0)
    expect(screen.getByText('11 of 12')).toBeVisible()
    await tick(5000)
    expect(screen.getByText('11 of 12')).toBeVisible()
    expect(screen.getByText('Showing the last data we had.')).toBeVisible()
  })

  it('removes the warning when the server comes back', async () => {
    let call = 0
    withHost(() => {
      call += 1
      return call === 2 ? { networkError: true } : { body: hostPayload() }
    })
    renderApp('/')
    await tick(0)
    await tick(5000)
    expect(screen.getByText(/Showing the last data we had/)).toBeVisible()
    await tick(5000)
    expect(screen.queryByText(/Showing the last data we had/)).not.toBeInTheDocument()
  })
})

describe('Overview needs attention', () => {
  const open = (n: number) =>
    findingList(
      Array.from({ length: n }, (_, i) => findingItem({ id: `f/${i}`, title: `Problem ${i}`, subject: `svc${i}` })),
    )
  const ctrs = (items: ReturnType<typeof containerItem>[]) => ({ body: { total: items.length, items } })
  const panel = () => screen.getByRole('tabpanel')

  it('keeps the section when nothing needs attention, and each tab says all is clear', async () => {
    withHost(hostPayload(), { 'GET /containers': ctrs([containerItem()]) })
    renderApp('/')
    const heading = await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    const section = heading.closest('section') as HTMLElement
    const tabs = within(section).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Findings0', 'Hosts0', 'Containers0'])
    expect(await within(section).findByRole('heading', { level: 3, name: 'All clear' })).toBeVisible()
    expect(within(section).getByText('No open findings.')).toBeVisible()
    expect(within(section).queryByText('0 open findings')).not.toBeInTheDocument() // no count line or pages
    expect(within(section).queryByRole('navigation')).not.toBeInTheDocument()
    await userEvent.click(tabs[1])
    expect(within(section).getByText('The host is reporting.')).toBeVisible()
    await userEvent.click(tabs[2])
    expect(within(section).getByText('Every container is online.')).toBeVisible()
  })

  it("says so in a tab whose list can't be read, and claims nothing there", async () => {
    withHost(hostPayload(), {
      'GET /findings?status=open': { status: 500, body: { detail: 'boom' } },
      'GET /containers': ctrs([containerItem()]),
    })
    renderApp('/')
    const heading = await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    const section = heading.closest('section') as HTMLElement
    const alert = await within(section).findByRole('alert')
    expect(within(alert).getByRole('heading', { level: 3, name: "Couldn't read the open findings" })).toBeVisible()
    expect(alert).toHaveTextContent("So this can't say whether any are open.")
    expect(within(section).getAllByRole('tab')[0]).toHaveTextContent('Findings—')
    expect(within(section).queryByText(/All clear/)).not.toBeInTheDocument()
    await userEvent.click(within(section).getAllByRole('tab')[2])
    expect(within(section).getByText('Every container is online.')).toBeVisible()
  })

  it('has Findings, Hosts and Containers tabs with counts, outside any card', async () => {
    withHost(hostPayload(), {
      'GET /findings?status=open': { body: open(2) },
      'GET /containers': ctrs([containerItem(), containerItem({ id: 'b', name: 'db', status: 'offline' })]),
    })
    renderApp('/')
    const heading = await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    expect(heading.closest('.vp-card')).toBeNull()
    const tabs = within(screen.getByRole('tablist', { name: 'Needs attention' })).getAllByRole('tab')
    expect(tabs.map((t) => t.textContent)).toEqual(['Findings2', 'Hosts0', 'Containers1'])
    expect(tabs[0]).toHaveAttribute('aria-selected', 'true')
  })

  it('shows findings as alerts, five a page, each opening its finding', async () => {
    withHost(hostPayload(), { 'GET /findings?status=open': { body: open(7) } })
    renderApp('/')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    expect(screen.getByText('7 open findings')).toBeVisible()
    let alerts = panel().querySelectorAll('.vp-alert')
    expect(alerts).toHaveLength(5)
    expect(alerts[0]).toHaveClass('vp-alert-info')
    expect(within(alerts[0] as HTMLElement).getByText('Problem 0')).toBeVisible()
    expect(within(alerts[0] as HTMLElement).getByText('svc0')).toHaveClass('vp-mono')
    // The whole row opens the finding (its title is the link); its one button asks the agent.
    expect(alerts[0]).toHaveClass('attention-finding')
    expect(within(alerts[0] as HTMLElement).getByRole('link', { name: 'Problem 0' })).toHaveAttribute(
      'href',
      '/findings/f%2F0',
    )
    expect(within(alerts[0] as HTMLElement).getByRole('link', { name: 'Ask agent' })).toHaveAttribute(
      'href',
      '/agent?about=f%2F0',
    )
    expect(within(alerts[0] as HTMLElement).queryByRole('link', { name: 'Open finding' })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /next/i }))
    alerts = panel().querySelectorAll('.vp-alert')
    expect(alerts).toHaveLength(2)
    expect(within(alerts[0] as HTMLElement).getByText('Problem 5')).toBeVisible()
  })

  it('puts the pages under the list, as the other tables do', async () => {
    withHost(hostPayload(), { 'GET /findings?status=open': { body: open(7) } })
    renderApp('/')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    const pages = screen.getByRole('navigation', { name: 'Findings pages' })
    expect(pages).toHaveClass('table-pages')
    expect(panel().compareDocumentPosition(pages) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(
      screen.getByText('7 open findings').compareDocumentPosition(panel()) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
  })

  it('lists containers that are not online, worst first, five a page, with Ask agent', async () => {
    const items = [
      containerItem({ id: 'a', name: 'ok' }),
      containerItem({ id: 'b', name: 'slow', status: 'degraded' }),
      containerItem({ id: 'c', name: 'down', status: 'offline' }),
      containerItem({ id: 'd', name: 'gone', status: 'offline', removed: true }),
      ...Array.from({ length: 5 }, (_, i) => containerItem({ id: `u${i}`, name: `odd${i}`, status: 'unknown' })),
    ]
    withHost(hostPayload(), { 'GET /containers': ctrs(items) })
    renderApp('/')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    await userEvent.click(screen.getByRole('tab', { name: /Containers/ }))
    expect(screen.getByText('7 of 12 containers need attention')).toBeVisible()
    const rows = within(panel()).getAllByRole('row')
    expect(rows).toHaveLength(5)
    const first = within(rows[0])
    expect(first.getByRole('link', { name: 'down' })).toHaveAttribute('href', '/containers/down')
    expect(first.getByText('Offline')).toBeVisible()
    expect(first.getByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent?container=down')
    expect(within(rows[1]).getByRole('link', { name: 'slow' })).toBeVisible()
    expect(screen.queryByRole('link', { name: 'ok' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'gone' })).not.toBeInTheDocument()
  })

  it('keeps the Needs attention tab and page in the URL', async () => {
    const items = Array.from({ length: 7 }, (_, i) =>
      containerItem({ id: `d${i}`, name: `down${i}`, status: 'offline' }),
    )
    withHost(hostPayload(), { 'GET /containers': ctrs(items) })
    renderApp('/', { probe: true })
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    expect(screen.getByTestId('location')).toHaveTextContent(/^\/$/)
    await userEvent.click(screen.getByRole('tab', { name: /Containers/ }))
    await userEvent.click(screen.getByRole('button', { name: /next/i }))
    expect(screen.getByTestId('location')).toHaveTextContent('/?tab=containers&page=2')
  })

  it('opens on the tab and page the URL names', async () => {
    const items = Array.from({ length: 7 }, (_, i) =>
      containerItem({ id: `d${i}`, name: `down${i}`, status: 'offline' }),
    )
    withHost(hostPayload(), { 'GET /containers': ctrs(items) })
    renderApp('/?tab=containers&page=2')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    expect(screen.getByRole('tab', { name: /Containers/ })).toHaveAttribute('aria-selected', 'true')
    expect(within(panel()).getAllByRole('row')).toHaveLength(2)
  })

  it('opens on Findings for a tab it does not know', async () => {
    withHost(hostPayload())
    renderApp('/?tab=nope')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    expect(screen.getByRole('tab', { name: /Findings/ })).toHaveAttribute('aria-selected', 'true')
  })

  it('shows the host as a card when it is not reporting, linked to its page', async () => {
    const quiet = {
      ...SOURCE_OK,
      ok: false,
      error: 'read failed',
      last_success_at: new Date(Date.now() - 5 * 60_000).toISOString(),
    }
    withHost(hostPayload({ capture: { interval_seconds: 15, sources: { host: quiet, docker: SOURCE_OK } } }))
    renderApp('/')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    await userEvent.click(screen.getByRole('tab', { name: /Hosts/ }))
    expect(screen.getByText('1 of 1 hosts need attention')).toBeVisible()
    const card = panel().querySelector('.vp-host') as HTMLElement
    expect(within(card).getByRole('link', { name: 'nas-01' })).toHaveAttribute('href', '/hosts/local')
    expect(within(card).getByText('Offline')).toBeVisible()
    expect(within(card).getByText('12 containers')).toBeVisible()
    expect(within(card).getByText('Seen 5 min ago')).toBeVisible()
  })

  it('says so on a tab with nothing in it', async () => {
    withHost(hostPayload(), { 'GET /findings?status=open': { body: open(1) } })
    renderApp('/')
    await screen.findByRole('heading', { level: 2, name: 'Needs attention' })
    await userEvent.click(screen.getByRole('tab', { name: /Hosts/ }))
    expect(within(panel()).getByText('The host is reporting.')).toBeVisible()
  })
})

describe('Needs attention: Markdown the agent wrote', () => {
  it('sets the code in a finding title in mono, with no backticks', async () => {
    withHost(hostPayload(), {
      'GET /findings?status=open': {
        body: findingList([findingItem({ id: 'f/1', title: '`jobs` keeps restarting', subject: 'jobs' })]),
      },
    })
    renderApp('/')
    const code = await screen.findByText('jobs', { selector: '.vp-alert-title code' })
    expect(code.closest('.vp-alert-title')).toHaveTextContent(/^jobs keeps restarting$/)
  })
})
