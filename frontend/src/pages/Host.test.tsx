import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { hostDetail, hostPayload, hostSeries, metricsPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const FLAT = [1, 2, 3, 4]

function seriesRoutes(range = '1h') {
  const one = (metric: string, instances: Record<string, (number | null)[]>) => ({
    [`GET /hosts/local/series?metric=${metric}&range=${range}`]: { body: hostSeries(metric, instances, range) },
  })
  return {
    ...one('load1', { '': [0.2, 0.3, 0.4, 0.47] }),
    ...one('fs_pct', { '/': [40, 40, 40, 40], '/mnt/tank': [94, 94, 95, 95] }),
    ...one('disk_read', { sda: FLAT }),
    ...one('disk_write', { sda: FLAT }),
    ...one('net_rx', { eth0: FLAT, br0: [9, 9, 9, 9], wg0: [8, 8, 8, 8], tun0: [7, 7, 7, 7], docker0: [0, 0, 0, 0] }),
    ...one('net_tx', { eth0: FLAT }),
    ...one('temp', { 'coretemp Package id 0': [44, 45, 45, 45.5] }),
  }
}

function hostPage(over: Parameters<typeof stubApi>[0] = {}, path = '/hosts/local') {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /hosts/local': { body: hostPayload() },
    'GET /hosts/local/detail': { body: hostDetail() },
    'GET /hosts/local/metrics?range=1h': { body: metricsPayload() },
    ...seriesRoutes(),
    ...over,
  })
  renderApp(path)
  return api
}

function statCard(label: string): HTMLElement {
  const card = screen
    .getAllByText(label)
    .map((el) => el.closest('.vp-stat'))
    .find(Boolean)
  if (!card) throw new Error(`No stat card labelled ${label}`)
  return card as HTMLElement
}

describe('Host page', () => {
  it.each([
    [{ ok: true, stale: false }, 'Online'],
    [{ ok: true, stale: true }, 'Stale'],
    [{ ok: false, stale: true }, 'Not reporting'],
    [{ ok: false, stale: false, error: 'permission denied' }, 'Not reporting'],
    [{ ok: false, stale: false, error: null, last_success_at: null }, 'Starting'],
  ])('says in the header whether the host is being read (%o: %s)', async (state, word) => {
    const host = hostPayload()
    host.capture.sources.host = { ...host.capture.sources.host, ...state }
    hostPage({ 'GET /hosts/local': { body: host } })
    expect((await screen.findByText(word)).closest('.vp-pagehead')).not.toBeNull()
  })

  it('shows placeholder blocks before the host arrives', async () => {
    hostPage({ 'GET /hosts/local': () => new Promise<never>(() => {}) })
    expect(await screen.findByText('Loading the host')).toHaveClass('vp-sr-only')
    expect(document.querySelector('[aria-busy="true"] .vp-bone-block')).not.toBeNull()
  })

  it('shows a placeholder for a chart until its series arrives', async () => {
    hostPage({ 'GET /hosts/local/series?metric=load1&range=1h': () => new Promise<never>(() => {}) })
    expect(await screen.findByText(/^Loading Load, 1 min/)).toHaveClass('vp-sr-only')
    expect(document.querySelector('[aria-busy="true"] .vp-bone-block')).not.toBeNull()
  })

  it('is in the side navigation and linked from the overview', async () => {
    hostPage(
      {
        'GET /host': { body: hostPayload() },
        'GET /host/metrics?range=1h': { body: metricsPayload() },
        'GET /findings?status=open': { body: { items: [], open_count: 0 } },
      },
      '/',
    )
    expect(await screen.findByRole('link', { name: 'Host details' })).toHaveAttribute('href', '/hosts/local')
    await userEvent.click(within(screen.getByRole('navigation', { name: 'Main' })).getByRole('link', { name: 'Host' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'nas-01' })).toBeVisible()
  })

  it('shows the host, its facts and its totals', async () => {
    hostPage()
    expect(await screen.findByRole('heading', { level: 1, name: 'nas-01' })).toBeVisible()
    const list = within(screen.getByLabelText('Host facts'))
    expect(await list.findByText('Intel(R) N100')).toBeVisible()
    expect(list.getByText('TrueNAS SCALE')).toBeVisible()
    expect(list.getByText('16.0 GiB')).toBeVisible()
    expect(list.getByText('4.0 GiB')).toBeVisible() // swap
    expect(list.getByText(/up 41 days/)).toBeVisible()
    expect(statCard('CPU')).toHaveTextContent('23')
    expect(statCard('Memory used')).toHaveTextContent('4.0 GiB of 16.0 GiB')
    expect(statCard('Load, 1 min')).toHaveTextContent('0.47')
    expect(statCard('Load, 1 min')).toHaveTextContent('0.40 over 5 min, 0.29 over 15')
    expect(statCard('Swap used')).toHaveTextContent('1.0 GiB of 4.0 GiB')
  })

  it('shows each core as a meter', async () => {
    hostPage()
    const busy = await screen.findByRole('meter', { name: 'Core 1' })
    expect(busy).toHaveAttribute('aria-valuenow', '88')
    expect(screen.getByRole('meter', { name: 'Core 0' })).toHaveAttribute('aria-valuenow', '12')
  })

  it('lists every filesystem with how full it is, and marks a nearly full one', async () => {
    hostPage()
    const table = (await screen.findByRole('columnheader', { name: 'Mounted at' })).closest('table') as HTMLElement
    const tank = within(table).getByRole('rowheader', { name: '/mnt/tank' }).closest('tr') as HTMLElement
    expect(tank).toHaveTextContent('tank')
    expect(tank).toHaveTextContent('zfs')
    expect(tank).toHaveTextContent('95%, 950.0 GiB of 1000.0 GiB')
    expect(within(tank).getByRole('meter', { name: '/mnt/tank used' }).firstElementChild).toHaveClass('vp-meter-danger')
    const root = within(table).getByRole('rowheader', { name: '/' }).closest('tr') as HTMLElement
    expect(within(root).getByRole('meter', { name: '/ used' }).firstElementChild).not.toHaveClass('vp-meter-danger')
  })

  it('shows disk and network rates, and temperatures', async () => {
    hostPage()
    const disk = (await screen.findByRole('rowheader', { name: 'sda' })).closest('tr') as HTMLElement
    expect(disk).toHaveTextContent('2.0 KiB/s')
    expect(disk).toHaveTextContent('3.0 MiB/s')
    const link = screen.getByRole('rowheader', { name: 'eth0' }).closest('tr') as HTMLElement
    expect(link).toHaveTextContent('5.0 KiB/s')
    expect(within(screen.getByLabelText('Temperatures now')).getByText('45.5 °C')).toBeVisible()
  })

  it('draws a chart per metric, with at most four lines', async () => {
    hostPage()
    expect(await screen.findByRole('heading', { level: 3, name: 'Received, last hour' })).toBeVisible()
    for (const name of ['Load, 1 min', 'Storage used', 'Disk reads', 'Disk writes', 'Sent', 'Temperatures']) {
      expect(screen.getByRole('heading', { level: 3, name: `${name}, last hour` })).toBeVisible()
    }
    const received = screen.getByRole('heading', { level: 3, name: 'Received, last hour' }).closest('.vp-card')
    const card = within(received as HTMLElement)
    await card.findByText('br0')
    for (const name of ['br0', 'wg0', 'tun0', 'eth0']) expect(card.getAllByText(name).length).toBeGreaterThan(0)
    expect(card.queryByText('docker0')).not.toBeInTheDocument() // the fifth, and the quietest
  })

  it('reloads the charts for another range', async () => {
    const { fetchMock } = hostPage({
      'GET /hosts/local/metrics?range=7d': { body: metricsPayload() },
      ...seriesRoutes('7d'),
    })
    await userEvent.click(await screen.findByRole('tab', { name: '7 d' }))
    expect(await screen.findByRole('heading', { level: 2, name: 'CPU and memory, last 7 days' })).toBeVisible()
    expect(await screen.findByRole('heading', { level: 3, name: 'Received, last 7 days' })).toBeVisible()
    const asked = fetchMock.mock.calls.map(([url]) => String(url))
    expect(asked).toContain('/api/hosts/local/series?metric=net_rx&range=7d')
    expect(asked).toContain('/api/hosts/local/metrics?range=7d')
  })

  it('says what is missing when the host is not mounted, and still shows the totals', async () => {
    hostPage({
      'GET /hosts/local/detail': {
        body: hostDetail({
          configured: false,
          available: false,
          cpu_model: null,
          load: null,
          swap: null,
          cores: [],
          filesystems: [],
          disks: [],
          interfaces: [],
          temperatures: [],
        }),
      },
    })
    expect(await screen.findByText('Only the totals are captured')).toBeVisible()
    expect(statCard('CPU')).toHaveTextContent('23')
    expect(screen.queryByRole('heading', { name: 'Filesystems' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Network' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Temperatures' })).not.toBeInTheDocument()
    expect(screen.queryByRole('meter')).not.toBeInTheDocument()
  })

  it('shows why the details cannot be read', async () => {
    hostPage({
      'GET /hosts/local/detail': { body: hostDetail({ available: false, error: "The host's /proc is not mounted." }) },
    })
    const alert = (await screen.findByText("Can't read the host's details")).closest('[role]') ?? document.body
    expect(alert).toHaveTextContent("The host's /proc is not mounted.")
  })

  it('shows a dash for a rate that is not known yet, and "None" for a host without swap', async () => {
    hostPage({
      'GET /hosts/local/detail': {
        body: hostDetail({
          swap: { used: 0, total: 0 },
          disks: [{ name: 'sda', disk_read: null, disk_write: null }],
        }),
      },
    })
    const disk = (await screen.findByRole('rowheader', { name: 'sda' })).closest('tr') as HTMLElement
    expect(within(disk).getAllByText('—')).toHaveLength(2)
    expect(within(screen.getByLabelText('Host facts')).getByText('None')).toBeVisible()
    expect(statCard('Swap used')).toHaveTextContent('no swap')
  })

  it('says a chart could not be loaded without losing the rest', async () => {
    hostPage({ 'GET /hosts/local/series?metric=temp&range=1h': { status: 500, body: { detail: 'boom' } } })
    expect(await screen.findByRole('heading', { name: "Couldn't load the chart" })).toBeVisible()
    expect(screen.getByRole('rowheader', { name: 'eth0' })).toBeVisible()
  })

  it('says so when there is no such host', async () => {
    hostPage({ 'GET /hosts/nope': { status: 404, body: { detail: 'No such host.' } } }, '/hosts/nope')
    expect(await screen.findByText('No host named “nope”')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Back to the overview' })).toHaveAttribute('href', '/')
  })

  it('offers a retry when the host cannot be loaded', async () => {
    let fail = true
    hostPage({
      'GET /hosts/local': () => (fail ? { status: 500, body: { detail: 'It broke.' } } : { body: hostPayload() }),
    })
    expect(await screen.findByText("Couldn't load the host")).toBeVisible()
    expect(screen.getByText(/^It broke\. Capture keeps running/)).toBeVisible()
    fail = false
    await userEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'nas-01' })).toBeVisible()
  })

  it("says so when the host is Docker Desktop's virtual machine, and only then", async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ hostname: 'docker-desktop', os: 'Docker Desktop' }) } })
    const note = await screen.findByText("This is Docker Desktop's virtual machine, not your computer")
    expect(note.closest('.vp-alert')).toHaveTextContent('What each container uses is real.')
  })

  it('shows no such note for an ordinary host', async () => {
    hostPage()
    await screen.findByLabelText('Host facts')
    expect(screen.queryByText(/virtual machine, not your computer/)).not.toBeInTheDocument()
  })

  it('offers to ask the agent about the host, or to continue', async () => {
    hostPage()
    expect(await screen.findByRole('link', { name: 'Ask agent about this host' })).toHaveAttribute(
      'href',
      '/agent?host=local',
    )
  })

  it('offers to continue the conversation the host already has', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ conversation_id: 'c 1' }) } })
    expect(await screen.findByRole('link', { name: 'Continue with the agent' })).toHaveAttribute(
      'href',
      '/agent?c=c%201',
    )
    expect(screen.queryByRole('link', { name: 'Ask agent about this host' })).not.toBeInTheDocument()
  })

  it('shows the name given to the host, with the name it reports beside it', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ name: 'Mac mini', hostname: 'docker-desktop' }) } })
    expect(await screen.findByRole('heading', { level: 1, name: 'Mac mini' })).toBeVisible()
    expect(screen.getByText('docker-desktop · TrueNAS SCALE')).toBeVisible()
    const facts = within(screen.getByLabelText('Host facts'))
    expect(facts.getByText('Mac mini')).toBeVisible()
    expect(facts.getByText('docker-desktop')).toBeVisible()
  })

  it('renames the host', async () => {
    let name: string | null = null
    const { sent } = hostPage({
      'GET /hosts/local': () => ({ body: hostPayload({ name, hostname: 'docker-desktop' }) }),
      'PUT /hosts/local': () => {
        name = 'Mac mini'
        return { body: hostPayload({ name, hostname: 'docker-desktop' }) }
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Rename' }))
    const input = screen.getByLabelText('Name for this host')
    expect(input).toHaveValue('')
    expect(input).toHaveAccessibleDescription('The host calls itself docker-desktop. Leave this empty to show that.')
    await userEvent.type(input, '  Mac mini ')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Mac mini' })).toBeVisible()
    expect(sent('PUT /hosts/local')).toEqual([{ name: 'Mac mini' }])
    expect(screen.queryByLabelText('Name for this host')).not.toBeInTheDocument()
  })

  it('clears the name when the box is emptied, and can be cancelled', async () => {
    const { sent } = hostPage({
      'GET /hosts/local': { body: hostPayload({ name: 'Mac mini' }) },
      'PUT /hosts/local': { body: hostPayload() },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Rename' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('Name for this host')).not.toBeInTheDocument()
    expect(sent('PUT /hosts/local')).toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Rename' }))
    const input = screen.getByLabelText('Name for this host')
    expect(input).toHaveValue('Mac mini')
    await userEvent.clear(input)
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await vi.waitFor(() => expect(sent('PUT /hosts/local')).toEqual([{ name: null }]))
  })

  it('shows why a name was refused and keeps what was typed', async () => {
    hostPage({
      'PUT /hosts/local': { status: 422, body: { detail: "A host's name can be up to 60 characters." } },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Rename' }))
    await userEvent.type(screen.getByLabelText('Name for this host'), 'x')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText("A host's name can be up to 60 characters.")).toBeVisible()
    expect(screen.getByLabelText('Name for this host')).toHaveValue('x')
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
  })

  it('names the page "Host" before the host name is known', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ hostname: null, os: null, latest: null }) } })
    expect(await screen.findByLabelText('Host facts')).toBeVisible()
    expect(screen.getByRole('heading', { level: 1, name: 'Host' })).toBeVisible()
    expect(statCard('CPU')).toHaveTextContent('—')
    expect(screen.queryByText(/Last capture/)).not.toBeInTheDocument()
  })
})
