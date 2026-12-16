import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { CONFIGURED, SOURCE_NEVER, hostPayload, metricsPayload } from '../test-fixtures'
import { ADMIN, pickOption, renderApp, selectValue, stubApi } from '../test-utils'
import type { TraceSettings } from '../types'

const SAVED: TraceSettings = {
  enabled: true,
  destination: 'langfuse',
  langfuse_region: 'eu',
  langfuse_url: null,
  public_key: 'pk-lf-1234',
  secret_set: true,
  secret_hint: 'sk-…cdef',
  secret_moved: false,
  headers_moved: false,
  otlp_url: null,
  otlp_headers: [],
  capture_content: true,
  interval_minutes: 5,
  configured: true,
  last_pass: { at: '2026-12-16T10:42:00Z', sent: 12, dropped: 0, caught_up: true, error: null },
}

function page(extra: Parameters<typeof stubApi>[0] = {}, saved: TraceSettings = SAVED) {
  const api = stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    'GET /settings/ai': { body: CONFIGURED },
    'GET /host': {
      body: hostPayload({ capture: { interval_seconds: 15, sources: { host: SOURCE_NEVER, docker: SOURCE_NEVER } } }),
    },
    'GET /host/metrics?range=1h': { body: metricsPayload() },
    'GET /settings/tracing': { body: saved },
    ...extra,
  })
  renderApp('/settings?tab=tracing')
  return api
}

async function panel(): Promise<HTMLElement> {
  await screen.findByRole('tab', { name: /^Tracing/ })
  const box = screen.getByRole('tabpanel', { name: /^Tracing/ })
  await within(box).findByLabelText('Public key')
  return box
}

describe('Settings Tracing', () => {
  it('loads its values, the secret only as a hint, and the last send', async () => {
    page()
    const box = await panel()
    expect(within(box).getByLabelText('Enabled')).toBeChecked()
    expect(selectValue(within(box).getByLabelText('Destination'))).toBe('langfuse')
    expect(within(box).getByLabelText('Public key')).toHaveValue('pk-lf-1234')
    const secret = within(box).getByLabelText('Secret key')
    expect(secret).toHaveValue('')
    expect(secret).toHaveAttribute('placeholder', 'sk-…cdef')
    expect(within(box).getByLabelText('Include prompts and answers')).toBeChecked()
    expect(within(box).getByText(/Last sent .*: 12 traces\./)).toBeVisible()
  })

  it('disables the fields under Enabled while it is off', async () => {
    page({}, { ...SAVED, enabled: false })
    const box = await panel()
    expect(within(box).getByLabelText('Public key')).toBeDisabled()
    expect(within(box).getByRole('button', { name: 'Send now' })).toBeDisabled()
    // A saved secret can still be removed, and a destination tested, while it is off.
    expect(within(box).getByRole('button', { name: 'Test' })).toBeEnabled()
    expect(within(box).getByRole('button', { name: 'Remove secret key' })).toBeEnabled()
  })

  it('saves with the page Save, leaving the saved secret out', async () => {
    const api = page({ 'PUT /settings/tracing': () => ({ body: { ...SAVED, interval_minutes: 15 } }) })
    const box = await panel()
    await pickOption(within(box).getByLabelText('Send every'), 'Every 15 minutes')
    expect(screen.getByRole('tab', { name: /^Tracing/ })).toHaveTextContent('edited')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect((await screen.findAllByText('Settings saved'))[0]).toBeVisible()
    const [sent] = api.sent('PUT /settings/tracing') as Record<string, unknown>[]
    expect(sent.interval_minutes).toBe(15)
    expect(sent).not.toHaveProperty('secret_key')
    expect(screen.getByRole('tab', { name: /^Tracing/ })).not.toHaveTextContent('edited')
  })

  it('sends OTLP headers, null for a saved value left alone', async () => {
    const saved: TraceSettings = {
      ...SAVED,
      destination: 'otlp',
      otlp_url: 'https://otel.example.org/v1/traces',
      otlp_headers: [{ name: 'Authorization', hint: 'Bea…mnop' }],
    }
    const api = page({ 'PUT /settings/tracing': (r) => ({ body: { ...saved, ...(r.body as object) } }) }, saved)
    await screen.findByRole('tab', { name: /^Tracing/ })
    const box = screen.getByRole('tabpanel', { name: /^Tracing/ })
    expect(await within(box).findByLabelText('Traces URL')).toHaveValue('https://otel.example.org/v1/traces')
    expect(within(box).getByLabelText('Header 1 value')).toHaveValue('')
    await userEvent.click(within(box).getByRole('button', { name: 'Add header' }))
    await userEvent.type(within(box).getByLabelText('Header 2 name'), 'X-Scope')
    await userEvent.type(within(box).getByLabelText('Header 2 value'), 'team-a')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    const [sent] = api.sent('PUT /settings/tracing') as { otlp_headers: unknown }[]
    expect(sent.otlp_headers).toEqual([
      { name: 'Authorization', value: null },
      { name: 'X-Scope', value: 'team-a' },
    ])
  })

  it('sends only the chosen destination and region', async () => {
    const otlp: TraceSettings = {
      ...SAVED,
      destination: 'otlp',
      otlp_url: 'https://otel.example.org/v1/traces',
      otlp_headers: [{ name: 'Authorization', hint: 'Bea…mnop' }],
    }
    const api = page({ 'PUT /settings/tracing': (r) => ({ body: { ...otlp, ...(r.body as object) } }) }, otlp)
    await screen.findByRole('tab', { name: /^Tracing/ })
    const box = screen.getByRole('tabpanel', { name: /^Tracing/ })
    await within(box).findByLabelText('Traces URL')
    await pickOption(within(box).getByLabelText('Send every'), 'Every 15 minutes')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    const [sent] = api.sent('PUT /settings/tracing') as Record<string, unknown>[]
    expect(sent.otlp_url).toBe('https://otel.example.org/v1/traces')
    for (const field of ['langfuse_region', 'langfuse_url', 'public_key', 'secret_key']) {
      expect(sent).not.toHaveProperty(field)
    }
  })

  it('leaves out a self-hosted address typed and then hidden', async () => {
    const api = page({ 'PUT /settings/tracing': (r) => ({ body: { ...SAVED, ...(r.body as object) } }) })
    const box = await panel()
    await pickOption(within(box).getByLabelText('Region'), 'Self-hosted')
    await userEvent.type(within(box).getByLabelText('Langfuse address'), 'langfuse:3000')
    await pickOption(within(box).getByLabelText('Region'), 'EU (cloud.langfuse.com)')
    // back on EU with nothing else changed, there is nothing to save
    expect(screen.getByRole('tab', { name: /^Tracing/ })).not.toHaveTextContent('edited')
    await pickOption(within(box).getByLabelText('Send every'), 'Every 15 minutes')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    await screen.findAllByText('Settings saved')
    const [sent] = api.sent('PUT /settings/tracing') as Record<string, unknown>[]
    expect(sent.langfuse_region).toBe('eu')
    expect(sent).not.toHaveProperty('langfuse_url')
    expect(sent).not.toHaveProperty('otlp_url')
    expect(sent).not.toHaveProperty('otlp_headers')
  })

  it('keeps focus in the headers after removing one', async () => {
    const saved: TraceSettings = {
      ...SAVED,
      destination: 'otlp',
      otlp_url: 'https://otel.example.org/v1/traces',
      otlp_headers: [
        { name: 'Authorization', hint: 'Bea…mnop' },
        { name: 'X-Scope', hint: 'tea…am-a' },
      ],
    }
    page({}, saved)
    await screen.findByRole('tab', { name: /^Tracing/ })
    const box = screen.getByRole('tabpanel', { name: /^Tracing/ })
    await within(box).findByLabelText('Traces URL')
    await userEvent.click(within(box).getByRole('button', { name: 'Remove header X-Scope' }))
    expect(within(box).getByLabelText('Header 1 name')).toHaveFocus()
    await userEvent.click(within(box).getByRole('button', { name: 'Remove header Authorization' }))
    expect(within(box).getByRole('button', { name: 'Add header' })).toHaveFocus()
  })

  it('reports what Test found', async () => {
    const api = page({
      'POST /settings/tracing/test': {
        body: { ok: false, message: 'cloud.langfuse.com refused the key or headers (HTTP 401).' },
      },
    })
    const box = await panel()
    await userEvent.click(within(box).getByRole('button', { name: 'Test' }))
    expect(await within(box).findByText(/refused the key or headers/)).toBeVisible()
    expect(api.sent('POST /settings/tracing/test')).toHaveLength(1)
  })

  it('shows an error from the last send', async () => {
    page({}, { ...SAVED, last_pass: { ...SAVED.last_pass!, sent: 0, caught_up: false, error: 'HTTP 401' } })
    const box = await panel()
    expect(within(box).getByText(/stopped: HTTP 401/)).toBeVisible()
  })

  it('removes only the secret key after asking, keeping other edits', async () => {
    const api = page({
      'DELETE /settings/tracing/secret': { body: { ...SAVED, enabled: false, secret_set: false, secret_hint: null } },
    })
    const box = await panel()
    const pk = within(box).getByLabelText('Public key')
    await userEvent.clear(pk)
    await userEvent.type(pk, 'pk-lf-edited')
    await userEvent.click(within(box).getByRole('button', { name: 'Remove secret key' }))
    const dialog = await screen.findByRole('alertdialog', { name: 'Remove the Langfuse secret key?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove secret key' }))
    await screen.findByText('Kept encrypted, and never shown again once saved.')
    expect(api.sent('DELETE /settings/tracing/secret')).toHaveLength(1)
    expect(api.sent('PUT /settings/tracing')).toHaveLength(0)
    expect(within(box).getByLabelText('Public key')).toHaveValue('pk-lf-edited')
    expect(within(box).getByLabelText('Enabled')).not.toBeChecked()
  })

  it('asks for the secret key again when the address changes', async () => {
    page()
    const box = await panel()
    expect(within(box).queryByText('Enter the secret key again for the new address.')).not.toBeInTheDocument()
    await pickOption(within(box).getByLabelText('Region'), 'US (us.cloud.langfuse.com)')
    expect(within(box).getByText('Enter the secret key again for the new address.')).toBeVisible()
    await userEvent.type(within(box).getByLabelText('Secret key'), 'sk-lf-new')
    expect(within(box).queryByText('Enter the secret key again for the new address.')).not.toBeInTheDocument()
  })

  it('asks for saved header values again when the traces URL changes', async () => {
    page(
      {},
      {
        ...SAVED,
        destination: 'otlp',
        otlp_url: 'https://otel.example.org/v1/traces',
        otlp_headers: [{ name: 'Authorization', hint: 'Bea…mnop' }],
      },
    )
    await screen.findByRole('tab', { name: /^Tracing/ })
    const box = screen.getByRole('tabpanel', { name: /^Tracing/ })
    const url = await within(box).findByLabelText('Traces URL')
    await userEvent.type(url, '/x')
    expect(within(box).getByText('Enter the value again for the new URL.')).toBeVisible()
  })

  it('sends now and shows the new send when it is done', async () => {
    let sent = false
    const api = page({
      'GET /settings/tracing': () => ({
        body: sent
          ? { ...SAVED, last_pass: { at: '2026-12-16T11:00:00Z', sent: 3, dropped: 0, caught_up: true, error: null } }
          : SAVED,
      }),
      'POST /settings/tracing/send': () => {
        sent = true
        return { status: 202, body: { asked: true } }
      },
    })
    const box = await panel()
    await userEvent.click(within(box).getByRole('button', { name: 'Send now' }))
    expect(await within(box).findByText(/: 3 traces\./, undefined, { timeout: 3000 })).toBeVisible()
    expect(api.sent('POST /settings/tracing/send')).toHaveLength(1)
  })
})
