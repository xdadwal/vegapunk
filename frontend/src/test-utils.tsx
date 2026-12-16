import { render, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'

import App from './App'
import { findingList } from './test-fixtures'
import { LocationProbe } from './test-probe'

type Reply = {
  status?: number
  body?: unknown
  networkError?: boolean
  /** Answer with a streamed body: lines to send then close, or a function handed the stream's
   * controller so a test can send more later and decide when (or whether) it ends. */
  stream?: string[] | ((controller: ReadableStreamDefaultController<Uint8Array>) => void)
}
type Handler = Reply | ((request: { body: unknown }) => Reply | Promise<Reply>)

const IDLE_CHECK = { state: 'idle', model: '', request: 0, max_requests: 5, error: null, capabilities: null }

export const ADMIN = {
  username: 'admin',
  display_name: 'admin',
  created_at: '2026-01-01T00:00:00Z',
}

/** Stub fetch with replies keyed by "METHOD /path" (no /api prefix). Unmocked calls fail loudly. */
const TRACE_OFF = {
  enabled: false,
  destination: 'langfuse',
  langfuse_region: 'eu',
  langfuse_url: null,
  public_key: null,
  secret_set: false,
  secret_hint: null,
  secret_moved: false,
  headers_moved: false,
  otlp_url: null,
  otlp_headers: [],
  capture_content: true,
  interval_minutes: 5,
  configured: false,
  last_pass: null,
}

export function stubApi(routes: Record<string, Handler>) {
  // The side navigation asks for the open count on every signed-in page.
  routes = {
    'GET /findings?status=open': { body: findingList() },
    'GET /settings/checks': { body: { enabled: true, hour: 2, watch_enabled: true } },
    'GET /settings/agent': { body: { permission_level: 'ask_first' } },
    'GET /github': { body: { token_saved: false, token_hint: null, repos: [] } },
    'GET /settings/web': { body: { enabled: false, searxng_url: null, trusted_sites: [] } },
    'GET /settings/tracing': { body: TRACE_OFF },
    'GET /options': { body: { path: '/data/settings.toml', version: 'v1', error: null, warnings: [], groups: [] } },
    'GET /prompts': { body: { items: [] } },
    'GET /access': { body: { tokens: [], uses: [], max_tokens: 10 } },
    // Agent run lists on the Findings and Finding detail pages.
    'GET /agent-runs?kind=check&limit=30': { body: { runs: [] } },
    'GET /agent-runs?finding_id=f1': { body: { runs: [] } },
    // The AI provider form looks up what the model supports (any query), and checks it after a test.
    'GET /settings/ai/thinking': { body: IDLE_CHECK },
    'POST /settings/ai/thinking': { body: IDLE_CHECK },
    ...routes,
  }
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const key = `${init?.method ?? 'GET'} ${input.replace(/^\/api/, '')}`
    // A route without its query answers any query, unless the exact one is stubbed.
    const handler = routes[key] ?? (key.includes('?') ? routes[key.split('?')[0]] : undefined)
    if (!handler) throw new Error(`Unmocked request: ${key}`)
    const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
    const reply = await (typeof handler === 'function' ? handler({ body }) : handler)
    if (reply.networkError) throw new TypeError('Failed to fetch')
    const status = reply.status ?? 200
    if (reply.stream) {
      const source = reply.stream
      const encoder = new TextEncoder()
      return new Response(
        new ReadableStream<Uint8Array>({
          start(controller) {
            if (typeof source === 'function') return source(controller)
            for (const chunk of source) controller.enqueue(encoder.encode(chunk))
            controller.close()
          },
        }),
        { status },
      )
    }
    return new Response(status === 204 ? null : JSON.stringify(reply.body ?? {}), { status })
  })
  vi.stubGlobal('fetch', fetchMock)

  /** Bodies sent to a route, in order. */
  function sent(key: string): unknown[] {
    return fetchMock.mock.calls
      .filter(([url, init]) => `${init?.method ?? 'GET'} ${url.replace(/^\/api/, '')}` === key)
      .map(([, init]) => (typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined))
  }
  return { fetchMock, sent }
}

/** Render the app at `path`. With `probe`, the current URL is shown in a `location` output. */
export function renderApp(path = '/', { probe = false } = {}) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <App />
      {probe && <LocationProbe />}
    </MemoryRouter>,
  )
}

/** The options of a design-system Select (a combobox), opening its list first if it is closed. */
export async function openOptions(field: HTMLElement): Promise<HTMLElement[]> {
  if (field.getAttribute('aria-expanded') !== 'true') await userEvent.click(field)
  const list = document.getElementById(field.getAttribute('aria-controls') ?? '')
  if (!list) throw new Error('The select did not open')
  return within(list).getAllByRole('option')
}

/** Choose an option of a design-system Select by its value or its label, as a person would. */
export async function pickOption(field: HTMLElement, choice: string): Promise<void> {
  const options = await openOptions(field)
  const option =
    options.find((o) => o.getAttribute('data-value') === choice) ?? options.find((o) => o.textContent === choice)
  if (!option) throw new Error(`No option ${choice}`)
  await userEvent.click(option)
}

/** The value a design-system Select holds. */
export const selectValue = (field: HTMLElement) => field.getAttribute('data-value')
