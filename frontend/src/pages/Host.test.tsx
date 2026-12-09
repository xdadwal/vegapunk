import { screen, waitFor, within } from '@testing-library/react'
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
    ...one('cpu_core', {
      '0': [10, 12, 11, 12],
      '1': [80, 85, 90, 88],
      '2': [5, 5, 6, 5],
      '3': [1, 2, 1, 2],
      '4': [30, 30, 31, 30],
      '5': [7, 7, 7, 7],
    }),
    ...one('fs_pct', { '/': [40, 40, 40, 40], '/mnt/tank': [94, 94, 95, 95] }),
    ...one('disk_read', { sda: FLAT, sdb: [9, 9, 9, 9], sdc: [8, 8, 8, 8], sdd: [7, 7, 7, 7], sde: [0, 0, 0, 0] }),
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
  renderApp(path, { probe: true })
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
    hostPage({ 'GET /hosts/local/series?metric=temp&range=1h': () => new Promise<never>(() => {}) })
    expect(await screen.findByText(/^Loading Temperature/)).toHaveClass('vp-sr-only')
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
    expect(await screen.findByRole('link', { name: 'Hosts online' })).toHaveAttribute('href', '/hosts/local')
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
    expect(list.getByText('1.0 GiB of 4.0 GiB used')).toBeVisible() // swap
    expect(list.getByText(/up 41 days/)).toBeVisible()
    expect(statCard('Average CPU')).toHaveTextContent('23')
    expect(statCard('Memory used')).toHaveTextContent('4.0 GiB of 16.0 GiB')
    expect(statCard('Storage used')).toHaveTextContent('8.0 GiB of 20.0 GiB')
    expect(screen.queryByText('Swap used')).not.toBeInTheDocument()
  })

  it('gives the container count and the last sync under the title, as Overview does', async () => {
    hostPage()
    await screen.findByRole('heading', { level: 1, name: 'nas-01' })
    expect(screen.getByText('12 containers · last sync 4s ago')).toBeVisible()
    expect(screen.queryByText(/Last capture/)).not.toBeInTheDocument()
  })

  it('has the cards Overview has, compact, with last-hour trends', async () => {
    hostPage()
    await screen.findByRole('heading', { level: 1, name: 'nas-01' })
    const labels = [...document.querySelectorAll('.vp-stat-label')].map((el) => el.textContent)
    expect(labels).toEqual(['Containers running', 'Average CPU', 'Memory used', 'Storage used', 'Temperature'])
    for (const label of labels) expect(statCard(label as string)).toHaveClass('vp-stat-compact')
    expect(await screen.findByRole('img', { name: 'Average CPU, last hour' })).toBeVisible()
    expect(screen.getByRole('img', { name: 'Memory, last hour' })).toBeVisible()
    expect(screen.getByRole('img', { name: 'Storage, last hour' })).toBeVisible()
  })

  it('links the containers card to the containers list, with how many need attention', async () => {
    hostPage()
    const card = await screen.findByRole('link', { name: 'Containers running' })
    expect(card).toHaveAttribute('href', '/containers')
    expect(statCard('Containers running')).toHaveTextContent('11 of 12')
    expect(statCard('Containers running')).toHaveTextContent('1 needs attention')
  })

  it('sorts the filesystems table', async () => {
    hostPage()
    const used = await screen.findByRole('button', { name: /^Used/ })
    const table = used.closest('table') as HTMLElement
    await userEvent.click(used) // fullest first
    const rows = within(table)
      .getAllByRole('rowheader')
      .map((r) => r.textContent)
    expect(rows[0]).toBe('/mnt/tank')
  })

  it('groups the host facts into System and Hardware, side by side', async () => {
    hostPage()
    const facts = await screen.findByLabelText('Host facts')
    const system = within(facts).getByRole('heading', { level: 2, name: 'System' })
    const hardware = within(facts).getByRole('heading', { level: 2, name: 'Hardware' })
    expect(system).toBeVisible()
    expect(hardware).toBeVisible()
    const terms = (label: string) =>
      [...within(facts).getByLabelText(label).querySelectorAll('dt')].map((dt) => dt.textContent)
    expect(terms('System')).toEqual(['Host name', 'Operating system', 'Kernel', 'Docker', 'Started'])
    expect(terms('Hardware')).toEqual(['Processor', 'Cores', 'Memory', 'Swap'])
  })

  it('draws every core on the CPU chart with a legend, and memory on a chart of its own', async () => {
    hostPage()
    expect(await screen.findByRole('heading', { level: 2, name: 'CPU and memory' })).toBeVisible()
    expect(await screen.findByRole('heading', { level: 3, name: 'CPU per core' })).toBeVisible()
    const plot = await screen.findByRole('img', { name: 'CPU per core, last hour' })
    const cpu = plot.closest('.vp-card') as HTMLElement
    // Full width: not one of a pair of charts.
    expect(cpu.parentElement).not.toHaveClass('host-charts')
    const legend = within(cpu).getByRole('list', { name: 'Legend' })
    // Below the plot, not in the chart's header.
    expect(plot.compareDocumentPosition(legend) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(legend.closest('.vp-chart-head')).toBeNull()
    expect(
      within(legend)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Core 0', 'Core 1', 'Core 2', 'Core 3', 'Core 4', 'Core 5'])
    expect(screen.getByRole('heading', { level: 3, name: 'Memory used' })).toBeVisible()
    expect(screen.queryByRole('img', { name: /^CPU and memory/ })).not.toBeInTheDocument()
  })

  it('says the CPU chart shows only the busiest 16 cores on a host with more', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ cpu_count: 32 }) } })
    const plot = await screen.findByRole('img', { name: 'CPU per core, last hour' })
    expect(plot.closest('.vp-card')).toHaveTextContent('The 16 busiest of 32 cores. Times in UTC.')
  })

  it('says nothing of a limit when every core is drawn', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ cpu_count: 16 }) } })
    const plot = await screen.findByRole('img', { name: 'CPU per core, last hour' })
    expect(plot.closest('.vp-card')).not.toHaveTextContent(/busiest/)
  })

  it('leaves the range out of chart titles, where the range tabs already show it', async () => {
    hostPage()
    await screen.findByRole('img', { name: 'CPU per core, last hour' })
    const titles = screen.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)
    expect(titles).toContain('CPU per core')
    expect(titles.filter((t) => /last (hour|\d)/.test(t ?? ''))).toEqual([])
  })

  it('says what load means under its chart', async () => {
    hostPage()
    const load = (await screen.findByRole('heading', { level: 3, name: 'Load, 1 min' })).closest(
      '.vp-card',
    ) as HTMLElement
    expect(await within(load).findByText('Processes waiting for CPU or disk. Times in UTC.')).toBeVisible()
  })

  it('puts memory and load side by side, with no per-core meter or filesystem charts', async () => {
    hostPage()
    const memory = (await screen.findByRole('heading', { level: 3, name: 'Memory used' })).closest('.vp-card')
    const load = (await screen.findByRole('heading', { level: 3, name: 'Load, 1 min' })).closest('.vp-card')
    expect(memory?.parentElement).toHaveClass('host-charts')
    expect(load?.parentElement).toBe(memory?.parentElement)
    for (const name of ['Storage used']) {
      expect(screen.queryByRole('heading', { level: 3, name: name })).not.toBeInTheDocument()
    }
    expect(screen.queryByText('Each core, now')).not.toBeInTheDocument()
    expect(screen.queryByRole('meter', { name: /^Core / })).not.toBeInTheDocument()
  })

  it('puts filesystems and disk charts under Storage, and shows the network as charts only', async () => {
    hostPage()
    const storage = (await screen.findByRole('heading', { level: 2, name: 'Storage' })).closest(
      'section',
    ) as HTMLElement
    expect(within(storage).getByRole('columnheader', { name: 'Mounted at' })).toBeVisible()
    expect(within(storage).getByRole('heading', { level: 3, name: 'Disk reads' })).toBeVisible()
    expect(within(storage).getByRole('heading', { level: 3, name: 'Disk writes' })).toBeVisible()
    expect(screen.queryByRole('heading', { level: 2, name: 'Filesystems' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 2, name: 'Disks' })).not.toBeInTheDocument()
    expect(screen.queryByRole('rowheader', { name: 'sda' })).not.toBeInTheDocument()
    const network = screen.getByRole('heading', { level: 2, name: 'Network' }).closest('section') as HTMLElement
    expect(within(network).getByRole('heading', { level: 3, name: 'Received' })).toBeVisible()
    expect(within(network).getByRole('heading', { level: 3, name: 'Sent' })).toBeVisible()
    expect(within(network).queryByRole('table')).not.toBeInTheDocument()
  })

  it('shows the CPU sensor in the card, with no state while under its limits', async () => {
    hostPage()
    await screen.findByLabelText('Host facts')
    const card = statCard('Temperature')
    expect(card).toHaveTextContent('45.5')
    expect(card).toHaveTextContent('°C')
    expect(card).toHaveTextContent('coretemp Package id 0')
    expect(card).not.toHaveTextContent(/High|Critical/)
  })

  it.each([
    [85, 'High · coretemp Package id 0'],
    [101, 'Critical · coretemp Package id 0'],
  ])('says when the CPU sensor is past its own limit (%s °C)', async (temp, hint) => {
    hostPage({
      'GET /hosts/local/detail': {
        body: hostDetail({ temperatures: [{ name: 'coretemp Package id 0', temp, temp_high: 80, temp_crit: 100 }] }),
      },
    })
    await screen.findByLabelText('Host facts')
    expect(await screen.findByText(hint)).toBeVisible()
  })

  it.each([
    [
      'the whole-chip sensor over a hotter core and drive',
      [
        { name: 'coretemp Core 3', temp: 61, temp_high: 100, temp_crit: 105 },
        { name: 'coretemp Package id 0', temp: 58, temp_high: 100, temp_crit: 105 },
        { name: 'nvme Composite', temp: 70, temp_high: 81.9, temp_crit: 84.9 },
      ],
      '58.0',
      'coretemp Package id 0',
    ],
    [
      'the hottest CPU sensor when none is for the whole chip',
      [
        { name: 'cpu_thermal 1', temp: 52, temp_high: null, temp_crit: 90 },
        { name: 'nvme Composite', temp: 60, temp_high: null, temp_crit: null },
      ],
      '52.0',
      'cpu_thermal 1',
    ],
    [
      'the hottest sensor when none is the CPU',
      [
        { name: 'acpitz 1', temp: 40, temp_high: null, temp_crit: null },
        { name: 'nvme Composite', temp: 47, temp_high: null, temp_crit: null },
      ],
      '47.0',
      'nvme Composite',
    ],
  ])('picks %s', async (_case, temperatures, value, name) => {
    hostPage({ 'GET /hosts/local/detail': { body: hostDetail({ temperatures }) } })
    await screen.findByLabelText('Host facts')
    const card = statCard('Temperature')
    expect(card).toHaveTextContent(value)
    expect(card).toHaveTextContent(name)
  })

  it('says so in the temperature card on a host without sensors', async () => {
    hostPage({ 'GET /hosts/local/detail': { body: hostDetail({ temperatures: [] }) } })
    await screen.findByLabelText('Host facts')
    await screen.findByText('Intel(R) N100')
    expect(statCard('Temperature')).toHaveTextContent('—')
    expect(statCard('Temperature')).toHaveTextContent('No sensors on this host')
    expect(screen.queryByRole('heading', { level: 2, name: 'Temperature' })).not.toBeInTheDocument()
  })

  it('has no list of sensors, only the chart of the one on the card', async () => {
    hostPage()
    const section = (await screen.findByRole('heading', { level: 2, name: 'Temperature' })).closest('section')
    expect(screen.queryByLabelText('Temperatures now')).not.toBeInTheDocument()
    expect(within(section as HTMLElement).getByRole('heading', { level: 3, name: 'Temperature' })).toBeVisible()
  })

  it("draws only the card's sensor, though the host has more", async () => {
    hostPage({
      'GET /hosts/local/series?metric=temp&range=1h': {
        body: hostSeries(
          'temp',
          { 'coretemp Package id 0': [44, 45, 45, 45.5], 'nvme Composite': [50, 51, 52, 52] },
          '1h',
        ),
      },
    })
    const section = (await screen.findByRole('heading', { level: 2, name: 'Temperature' })).closest('section')
    const chart = within(section as HTMLElement)
    // One line: a chart with one series has no legend.
    await chart.findByRole('heading', { level: 3, name: 'Temperature' })
    await waitFor(() => expect(chart.queryByText(/^Loading Temperature/)).not.toBeInTheDocument())
    expect(chart.queryByRole('list', { name: 'Legend' })).not.toBeInTheDocument()
    expect(chart.queryByText('nvme Composite')).not.toBeInTheDocument()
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

  it('draws a chart per metric, with at most four lines', async () => {
    hostPage()
    expect(await screen.findByRole('heading', { level: 3, name: 'Disk reads' })).toBeVisible()
    for (const name of ['Disk writes', 'Temperature']) {
      expect(screen.getByRole('heading', { level: 3, name: name })).toBeVisible()
    }
    const reads = screen.getByRole('heading', { level: 3, name: 'Disk reads' }).closest('.vp-card')
    const card = within(reads as HTMLElement)
    await card.findByText('sdb')
    for (const name of ['sda', 'sdb', 'sdc', 'sdd']) expect(card.getAllByText(name).length).toBeGreaterThan(0)
    expect(card.queryByText('sde')).not.toBeInTheDocument() // the fifth, and the quietest
  })

  it('keeps the range in the URL', async () => {
    hostPage({ 'GET /hosts/local/metrics?range=7d': { body: metricsPayload() }, ...seriesRoutes('7d') })
    await userEvent.click(await screen.findByRole('tab', { name: '7 d' }))
    expect(screen.getByTestId('location')).toHaveTextContent('/hosts/local?range=7d')
  })

  it('opens on the range the URL names', async () => {
    hostPage(
      { 'GET /hosts/local/metrics?range=7d': { body: metricsPayload() }, ...seriesRoutes('7d') },
      '/hosts/local?range=7d',
    )
    expect(await screen.findByRole('img', { name: 'CPU per core, last 7 days' })).toBeVisible()
  })

  it('reloads the charts for another range', async () => {
    const { fetchMock } = hostPage({
      'GET /hosts/local/metrics?range=7d': { body: metricsPayload() },
      ...seriesRoutes('7d'),
    })
    await userEvent.click(await screen.findByRole('tab', { name: '7 d' }))
    expect(await screen.findByRole('img', { name: 'CPU per core, last 7 days' })).toBeVisible()
    expect(screen.getByRole('img', { name: 'Memory used, last 7 days' })).toBeVisible()
    expect(await screen.findByRole('img', { name: 'Disk reads, last 7 days' })).toBeVisible()
    const asked = fetchMock.mock.calls.map(([url]) => String(url))
    expect(asked).toContain('/api/hosts/local/series?metric=disk_read&range=7d')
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
    expect(statCard('Average CPU')).toHaveTextContent('23')
    expect(screen.queryByRole('heading', { name: 'Storage' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Network' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Temperature' })).not.toBeInTheDocument()
    expect(screen.queryByRole('meter')).not.toBeInTheDocument()
  })

  it('shows why the details cannot be read', async () => {
    hostPage({
      'GET /hosts/local/detail': { body: hostDetail({ available: false, error: "The host's /proc is not mounted." }) },
    })
    const alert = (await screen.findByText("Can't read the host's details")).closest('[role]') ?? document.body
    expect(alert).toHaveTextContent("The host's /proc is not mounted.")
  })

  it('says "None" for a host without swap', async () => {
    hostPage({ 'GET /hosts/local/detail': { body: hostDetail({ swap: { used: 0, total: 0 } }) } })
    expect(await within(await screen.findByLabelText('Host facts')).findByText('None')).toBeVisible()
  })

  it('says a chart could not be loaded without losing the rest', async () => {
    hostPage({ 'GET /hosts/local/series?metric=temp&range=1h': { status: 500, body: { detail: 'boom' } } })
    expect(await screen.findByRole('heading', { name: "Couldn't load the chart" })).toBeVisible()
    expect(screen.getByRole('rowheader', { name: '/mnt/tank' })).toBeVisible()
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

  it("shows no note about Docker Desktop's virtual machine", async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ hostname: 'docker-desktop', os: 'Docker Desktop' }) } })
    await screen.findByLabelText('Host facts')
    expect(screen.queryByText(/virtual machine, not your computer/)).not.toBeInTheDocument()
  })

  it('offers to ask the agent about the host, or to continue', async () => {
    hostPage()
    expect(await screen.findByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent?host=local')
  })

  it('offers to continue the conversation the host already has', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ conversation_id: 'c 1' }) } })
    expect(await screen.findByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent?c=c%201')
  })

  it('shows the name given to the host, with the name it reports beside it', async () => {
    hostPage({ 'GET /hosts/local': { body: hostPayload({ name: 'Mac mini', hostname: 'docker-desktop' }) } })
    expect(await screen.findByRole('heading', { level: 1, name: 'Mac mini' })).toBeVisible()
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
    await userEvent.click(await screen.findByRole('button', { name: 'Rename host' }))
    const input = screen.getByLabelText('Name for this host')
    expect(input).toHaveValue('')
    expect(input).toHaveAccessibleDescription('The host calls itself docker-desktop. Leave this empty to show that.')
    await userEvent.type(input, '  Mac mini ')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'Mac mini' })).toBeVisible()
    expect(sent('PUT /hosts/local')).toEqual([{ name: 'Mac mini' }])
    expect(screen.queryByLabelText('Name for this host')).not.toBeInTheDocument()
  })

  it('edits the name in place: the title becomes the field, Enter saves and Escape cancels', async () => {
    const { sent } = hostPage({
      'GET /hosts/local': { body: hostPayload({ name: 'Mac mini', hostname: 'docker-desktop' }) },
      'PUT /hosts/local': { body: hostPayload({ name: 'Studio', hostname: 'docker-desktop' }) },
    })
    const pencil = await screen.findByRole('button', { name: 'Rename host' })
    await userEvent.click(pencil)
    const input = screen.getByLabelText('Name for this host')
    expect(input).toHaveFocus()
    expect(input).toHaveAttribute('placeholder', 'docker-desktop')
    expect(screen.queryByRole('button', { name: 'Rename host' })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1, name: 'Mac mini' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByLabelText('Name for this host')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Rename host' })).toHaveFocus()
    await userEvent.click(screen.getByRole('button', { name: 'Rename host' }))
    await userEvent.clear(screen.getByLabelText('Name for this host'))
    await userEvent.type(screen.getByLabelText('Name for this host'), 'Studio{Enter}')
    await vi.waitFor(() => expect(sent('PUT /hosts/local')).toEqual([{ name: 'Studio' }]))
    expect(screen.queryByRole('button', { name: 'Rename' })).not.toBeInTheDocument()
  })

  it('clears the name when the box is emptied, and can be cancelled', async () => {
    const { sent } = hostPage({
      'GET /hosts/local': { body: hostPayload({ name: 'Mac mini' }) },
      'PUT /hosts/local': { body: hostPayload() },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Rename host' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('Name for this host')).not.toBeInTheDocument()
    expect(sent('PUT /hosts/local')).toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Rename host' }))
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
    await userEvent.click(await screen.findByRole('button', { name: 'Rename host' }))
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
    expect(statCard('Average CPU')).toHaveTextContent('—')
    expect(screen.queryByText(/Last capture/)).not.toBeInTheDocument()
  })
})
