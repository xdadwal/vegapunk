import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, hostPayload, metricsPayload } from '../test-fixtures'
import { ADMIN, pickOption, renderApp, selectValue, stubApi } from '../test-utils'
import type { AccessState } from '../types'

const TOKEN = 'vp_abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG'

function laptop(over: object = {}) {
  return {
    id: 1,
    name: 'laptop',
    scopes: ['read'],
    created_at: '2026-12-01T10:00:00Z',
    expires_at: '2027-03-01T10:00:00Z',
    expired: false,
    last_used_at: null,
    ...over,
  }
}

function accessPage(state: AccessState | (() => AccessState), extra: Parameters<typeof stubApi>[0] = {}) {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': { body: CONFIGURED },
    'GET /agent-runs/usage': () => new Promise(() => {}) as never,
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    'GET /access': typeof state === 'function' ? () => ({ body: state() }) : { body: state },
    ...extra,
  })
  renderApp('/settings?tab=access')
  return api
}

const panel = () => screen.getByRole('tabpanel', { name: /^Access/ })

describe('Settings > Access', () => {
  it('says what agents can read, at which address, and that there are no tokens yet', async () => {
    accessPage({ tokens: [], uses: [], max_tokens: 10 })
    expect(await screen.findByText('No access tokens')).toBeVisible()
    expect(within(panel()).getByText(`${window.location.origin}/mcp`)).toBeVisible()
    expect(within(panel()).getByText(/They can.t change anything/)).toBeVisible()
    const command = within(panel()).getByLabelText('Command') as HTMLInputElement
    expect(command.value).toBe(
      `claude mcp add --transport http vegapunk ${window.location.origin}/mcp --header "Authorization: Bearer vp_…"`,
    )
    expect(command).toHaveAccessibleDescription(/with your token in place of vp_…/)
    expect(within(panel()).getByText('No agent has read anything yet.')).toBeVisible()
  })

  it('never offers Save: the tab has nothing for it', async () => {
    accessPage({ tokens: [laptop()], uses: [], max_tokens: 10 })
    await screen.findByText('laptop')
    expect(screen.getByRole('tab', { name: /^Access/ })).not.toHaveTextContent('edited')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it('lists tokens with when they were made, expire and were last used, and recent use', async () => {
    accessPage({
      tokens: [
        laptop({ last_used_at: '2026-12-09T08:00:00Z' }),
        laptop({ id: 2, name: 'ci', expires_at: null }),
        laptop({ id: 3, name: 'old', expired: true, expires_at: '2026-11-01T00:00:00Z' }),
      ],
      uses: [{ tool: 'list_findings', at: '2026-12-09T08:00:00Z', token_id: 1, token_name: 'laptop' }],
      max_tokens: 10,
    })
    const list = await screen.findByRole('list', { name: 'Access tokens' })
    const rows = within(list).getAllByRole('listitem')
    expect(rows[0]).toHaveTextContent(/Read only · Created .* · Expires .* · Last used/)
    expect(rows[1]).toHaveTextContent('Never expires · Never used')
    expect(rows[2]).toHaveTextContent('Expired')
    const uses = screen.getByRole('list', { name: 'Recent use' })
    expect(within(uses).getByText('list_findings')).toHaveClass('vp-mono')
    expect(uses).toHaveTextContent('laptop')
  })

  it('creates a token in a dialog, then shows it once with its command', async () => {
    let state: AccessState = { tokens: [], uses: [], max_tokens: 10 }
    const api = accessPage(() => state, {
      'POST /access/tokens': () => {
        state = { tokens: [laptop()], uses: [], max_tokens: 10 }
        return { status: 201, body: { ...state, token: TOKEN, id: 1 } }
      },
    })
    await userEvent.click(
      await within(await screen.findByRole('tabpanel', { name: /^Access/ })).findByRole('button', {
        name: 'Create token',
      }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Create an access token' })
    const name = within(dialog).getByLabelText('Name')
    expect(name).toHaveFocus()
    expect(name).toHaveAccessibleDescription(/To tell your tokens apart/)
    const expiry = within(dialog).getByRole('combobox', { name: 'Expires after' })
    expect(selectValue(expiry)).toBe('90d')
    expect(expiry).toHaveAccessibleDescription(/No expiry: it works until you revoke it/)

    // A name is needed.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create token' }))
    expect(within(dialog).getByText('Give the token a name.')).toBeVisible()
    expect(api.sent('POST /access/tokens')).toEqual([])

    await userEvent.type(name, ' laptop ')
    await pickOption(expiry, '30 days')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Create token' }))
    expect(api.sent('POST /access/tokens')).toEqual([{ name: 'laptop', expires: '30d' }])

    const shown = await screen.findByRole('dialog', { name: 'Copy your token' })
    expect(within(shown).getByText("It won't be shown again")).toBeVisible()
    expect((within(shown).getByLabelText('Token') as HTMLInputElement).value).toBe(TOKEN)
    expect((within(shown).getByLabelText('Claude Code command') as HTMLInputElement).value).toContain(`Bearer ${TOKEN}`)
    // Neither Escape nor a click outside loses the token: only Done closes.
    await userEvent.keyboard('{Escape}')
    expect(screen.getByRole('dialog', { name: 'Copy your token' })).toBeVisible()
    fireEvent.mouseDown(shown.parentElement!)
    expect(screen.getByRole('dialog', { name: 'Copy your token' })).toBeVisible()
    const guide = within(shown).getByRole('link', { name: 'The MCP guide' })
    expect(guide).toHaveAttribute('href', 'https://github.com/xdadwal/vegapunk/blob/main/docs/mcp.md')
    await userEvent.click(within(shown).getByRole('button', { name: 'Done' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(within(panel()).getByText('laptop')).toBeVisible()
    expect(document.body).not.toHaveTextContent(TOKEN)
  })

  it('says why a token could not be made', async () => {
    accessPage(
      { tokens: [], uses: [], max_tokens: 10 },
      {
        'POST /access/tokens': { status: 409, body: { detail: 'You have 10 working tokens.' } },
      },
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Create token' }))
    const dialog = screen.getByRole('dialog', { name: 'Create an access token' })
    await userEvent.type(within(dialog).getByLabelText('Name'), 'x{Enter}')
    expect(await within(dialog).findByText('You have 10 working tokens.')).toBeVisible()
  })

  it('cancels the dialog with Escape or a click outside before a token is made', async () => {
    accessPage({ tokens: [], uses: [], max_tokens: 10 })
    await userEvent.click(await screen.findByRole('button', { name: 'Create token' }))
    const create = within(screen.getByRole('dialog')).getByRole('button', { name: 'Create token' })
    expect(create).toHaveAccessibleDescription(/never the API key/)
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Create token' }))
    fireEvent.mouseDown(screen.getByRole('dialog').parentElement!)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('says so when a revoke fails, and keeps the token listed', async () => {
    accessPage(
      { tokens: [laptop()], uses: [], max_tokens: 10 },
      { 'POST /access/tokens/1/revoke': { status: 404, body: { detail: 'No such token.' } } },
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke laptop' }))
    await userEvent.click(
      within(screen.getByRole('alertdialog', { name: 'Revoke laptop?' })).getByRole('button', {
        name: 'Revoke laptop',
      }),
    )
    expect(await within(panel()).findByText('No such token.')).toBeVisible()
    expect(within(panel()).getByText('laptop')).toBeVisible()
  })

  it('copies by selecting the text when the clipboard API is missing', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined })
    const execCommand = vi.fn(() => true)
    Object.defineProperty(document, 'execCommand', { value: execCommand, configurable: true })
    accessPage({ tokens: [], uses: [], max_tokens: 10 })
    await userEvent.click(await screen.findByRole('button', { name: 'Copy the command' }))
    expect(execCommand).toHaveBeenCalledWith('copy')
    expect((await screen.findAllByText('Copied the command'))[0]).toBeVisible()
    const field = within(panel()).getByLabelText('Command') as HTMLInputElement
    expect(field.selectionEnd! - field.selectionStart!).toBe(field.value.length)

    execCommand.mockReturnValue(false)
    await userEvent.click(screen.getByRole('button', { name: 'Copy the command' }))
    expect((await screen.findAllByText('Press ⌘C or Ctrl+C'))[0]).toBeVisible()
    Reflect.deleteProperty(document, 'execCommand')
  })

  it('reads the tokens again each time the tab is shown, and on Refresh', async () => {
    let uses = 0
    const api = accessPage(() => ({
      tokens: [laptop()],
      uses: Array.from({ length: uses++ }, () => ({
        tool: 'list_findings',
        at: '2026-12-09T08:00:00Z',
        token_id: 1,
        token_name: 'laptop',
      })),
      max_tokens: 10,
    }))
    expect(await screen.findByText('No agent has read anything yet.')).toBeVisible()
    expect(api.sent('GET /access')).toHaveLength(1)
    await userEvent.click(screen.getByRole('tab', { name: /^Limits/ }))
    await userEvent.click(screen.getByRole('tab', { name: /^Access/ }))
    expect(await within(panel()).findByRole('list', { name: 'Recent use' })).toBeVisible()
    expect(api.sent('GET /access')).toHaveLength(2)
    await userEvent.click(within(panel()).getByRole('button', { name: 'Refresh' }))
    await vi.waitFor(() => expect(api.sent('GET /access')).toHaveLength(3))
    expect(within(screen.getByRole('list', { name: 'Recent use' })).getAllByRole('listitem')).toHaveLength(2)
  })

  it('turns Create off at the limit, and says so', async () => {
    const tokens = Array.from({ length: 10 }, (_, i) => laptop({ id: i + 1, name: `t${i}` }))
    accessPage({ tokens, uses: [], max_tokens: 10 })
    expect(await screen.findByRole('button', { name: 'Create token' })).toBeDisabled()
    expect(screen.getByText(/Revoke one to create another/)).toBeVisible()
  })

  it('revokes a token after a confirmation naming it', async () => {
    let state: AccessState = { tokens: [laptop()], uses: [], max_tokens: 10 }
    const api = accessPage(() => state, {
      'POST /access/tokens/1/revoke': () => {
        state = { tokens: [], uses: [], max_tokens: 10 }
        return { status: 204 }
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Revoke laptop' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Revoke laptop?' })
    expect(dialog).toHaveTextContent(/can no longer read Vegapunk/)
    await userEvent.click(within(dialog).getByRole('button', { name: 'Revoke laptop' }))
    expect(await screen.findByText('No access tokens')).toBeVisible()
    expect(api.sent('POST /access/tokens/1/revoke')).toHaveLength(1)
  })

  it('offers to try again when the tokens fail to load', async () => {
    accessPage({ tokens: [], uses: [], max_tokens: 10 }, { 'GET /access': { networkError: true } })
    expect(await screen.findByText("Couldn't load the access tokens")).toBeVisible()
  })
})
