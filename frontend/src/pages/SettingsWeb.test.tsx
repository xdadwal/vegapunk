import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, hostPayload, metricsPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const SAVED = { enabled: true, searxng_url: 'http://searxng:8080', trusted_sites: ['docs.docker.com'] }

function page(extra: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': { body: CONFIGURED },
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    'GET /settings/web': { body: SAVED },
    ...extra,
  })
  renderApp('/settings?tab=web')
  return api
}

async function panel(): Promise<HTMLElement> {
  await screen.findByRole('tab', { name: /^Web search/ })
  const box = screen.getByRole('tabpanel', { name: /^Web search/ })
  await within(box).findByLabelText('SearXNG address')
  return box
}

describe('Settings Web search', () => {
  it('loads its values', async () => {
    page()
    const box = await panel()
    expect(within(box).getByLabelText('SearXNG address')).toHaveValue('http://searxng:8080')
    expect(within(box).getByLabelText('Sites checks can open directly')).toHaveValue('docs.docker.com')
    expect(within(box).getByLabelText('Enabled')).toBeChecked()
    expect(within(box).getByRole('link', { name: 'Settings › Limits › Web search' })).toHaveAttribute(
      'href',
      '/settings?tab=limits&open=web',
    )
  })

  it('disables the fields under Enabled while it is off', async () => {
    page({ 'GET /settings/web': { body: { ...SAVED, enabled: false } } })
    const box = await panel()
    expect(within(box).getByLabelText('SearXNG address')).toBeDisabled()
    expect(within(box).getByLabelText('Sites checks can open directly')).toBeDisabled()
    expect(within(box).getByRole('button', { name: 'Test' })).toBeDisabled()
    await userEvent.click(within(box).getByLabelText('Enabled'))
    expect(within(box).getByLabelText('SearXNG address')).toBeEnabled()
  })

  it('marks the tab edited and sends the page Save, one domain per line', async () => {
    const api = page({ 'PUT /settings/web': (r) => ({ body: r.body }) })
    const box = await panel()
    expect(screen.getByRole('tab', { name: /^Web search/ })).not.toHaveTextContent('edited')
    const sites = within(box).getByLabelText('Sites checks can open directly')
    await userEvent.clear(sites)
    await userEvent.type(sites, 'docs.docker.com{enter} github.com {enter}{enter}')
    expect(screen.getByRole('tab', { name: /^Web search/ })).toHaveTextContent('edited')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    expect(api.sent('PUT /settings/web')).toEqual([
      { enabled: true, searxng_url: 'http://searxng:8080', trusted_sites: ['docs.docker.com', 'github.com'] },
    ])
    expect(screen.getByRole('tab', { name: /^Web search/ })).not.toHaveTextContent('edited')
  })

  it('reports Works or the reason from Test', async () => {
    let ok = true
    const api = page({
      'POST /settings/web/test': () => ({
        body: ok ? { ok: true, message: 'Found 12 results.' } : { ok: false, message: 'JSON format is off.' },
      }),
    })
    const box = await panel()
    await userEvent.click(within(box).getByRole('button', { name: 'Test' }))
    expect(await within(box).findByText(/Works\. Found 12 results\./)).toBeVisible()
    expect(api.sent('POST /settings/web/test')).toEqual([{ searxng_url: 'http://searxng:8080' }])
    ok = false
    await userEvent.click(within(box).getByRole('button', { name: 'Test' }))
    expect(await within(box).findByText('JSON format is off.')).toBeVisible()
  })

  it('opens the tab with the message when the save is refused', async () => {
    page({
      'PUT /settings/web': {
        status: 422,
        body: { detail: 'Enter the SearXNG address to turn web search on.' },
      },
      'GET /settings/web': { body: { enabled: false, searxng_url: null, trusted_sites: [] } },
    })
    const box = await panel()
    await userEvent.click(within(box).getByLabelText('Enabled'))
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await within(box).findByText('Enter the SearXNG address to turn web search on.')).toBeVisible()
    expect(screen.getByRole('tab', { name: /^Web search/ })).toHaveAttribute('aria-selected', 'true')
  })

  it('renders with no address saved (null from the server)', async () => {
    page({ 'GET /settings/web': { body: { enabled: false, searxng_url: null, trusted_sites: [] } } })
    const box = await panel()
    expect(within(box).getByLabelText('SearXNG address')).toHaveValue('')
    expect(screen.getByRole('tab', { name: /^Web search/ })).not.toHaveTextContent('edited')
  })

  it('clears the Test result when the address is edited', async () => {
    page({ 'POST /settings/web/test': { body: { ok: true, message: 'Found 1.' } } })
    const box = await panel()
    await userEvent.click(within(box).getByRole('button', { name: 'Test' }))
    expect(await within(box).findByText(/Works\./)).toBeVisible()
    await userEvent.type(within(box).getByLabelText('SearXNG address'), 'x')
    expect(within(box).queryByText(/Works\./)).not.toBeInTheDocument()
  })
})
