import { screen, within } from '@testing-library/react'

import { findingItem, findingList, hostDetail, hostPayload, metricsPayload } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

const OPEN = [
  findingItem({ id: 'f1', subject: 'host', title: 'Storage is filling up' }),
  findingItem({ id: 'f2', subject: 'web', title: 'web keeps restarting' }),
  findingItem({ id: 'f3', subject: 'host', title: 'Old', status: 'resolved' }),
]

function hostPage(items = OPEN) {
  stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /hosts/local': { body: hostPayload() },
    'GET /hosts/local/detail': { body: hostDetail() },
    'GET /hosts/local/metrics?range=1h': { body: metricsPayload() },
    'GET /findings?status=open': { body: findingList(items) },
  })
  renderApp('/hosts/local')
}

describe('Open findings on the Host page', () => {
  it("shows the host's open findings as warnings that link to them, and no others", async () => {
    hostPage()
    const group = await screen.findByRole('group', { name: 'Open findings' })
    const alerts = within(group).getAllByRole('alert')
    expect(alerts).toHaveLength(1)
    expect(alerts[0]).toHaveTextContent('Storage is filling up')
    expect(alerts[0]).toHaveTextContent('Open since 3:00 PM UTC.')
    expect(within(alerts[0]).getByRole('link', { name: 'Review' })).toHaveAttribute('href', '/findings/f1')
    // A small secondary button, as the Alert's action is: without a variant it took the browser's link colour.
    expect(within(alerts[0]).getByRole('link', { name: 'Review' })).toHaveClass(
      'vp-btn',
      'vp-btn-secondary',
      'vp-btn-sm',
    )
  })

  it('shows three and links to the rest', async () => {
    hostPage(['a', 'b', 'c', 'd'].map((id) => findingItem({ id, subject: 'host', title: `Finding ${id}` })))
    const group = await screen.findByRole('group', { name: 'Open findings' })
    expect(within(group).getAllByRole('alert')).toHaveLength(3)
    expect(within(group).getByRole('link', { name: 'See all 4 open findings' })).toHaveAttribute(
      'href',
      '/findings?subject=host',
    )
  })

  it('shows nothing when there are none', async () => {
    hostPage([])
    await screen.findByRole('heading', { level: 1 })
    expect(screen.queryByRole('group', { name: 'Open findings' })).not.toBeInTheDocument()
  })
})

describe('Open findings: Markdown the agent wrote', () => {
  it('sets the code in a title in mono, with no backticks', async () => {
    hostPage([findingItem({ id: 'f1', subject: 'host', title: '`/var` is filling up' })])
    const group = await screen.findByRole('group', { name: 'Open findings' })
    expect(within(group).getByText('/var').tagName).toBe('CODE')
    expect(group).not.toHaveTextContent('`')
  })
})
