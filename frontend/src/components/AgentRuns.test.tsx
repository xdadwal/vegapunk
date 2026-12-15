import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { api } from '../api'
import { AuthContext } from '../auth/auth-context'
import type { Auth } from '../auth/auth-context'
import { agentRun } from '../test-fixtures'
import { stubApi } from '../test-utils'
import { AgentRunList } from './AgentRuns'

const auth = { request: api } as unknown as Auth

function show(routes: Parameters<typeof stubApi>[0], query = 'finding_id=1') {
  const stub = stubApi(routes)
  render(
    <AuthContext.Provider value={auth}>
      <AgentRunList query={query} label="agent runs" emptyTitle="No agent runs recorded for this finding yet." />
    </AuthContext.Provider>,
  )
  return stub
}

const EVENTS = [
  { position: 0, at: '2026-11-26T15:01:02Z', kind: 'request', name: null, text: 'Investigate web' },
  { position: 1, at: '2026-11-26T15:01:03Z', kind: 'tool_call', name: 'container_logs', text: '{"name":"web"}' },
  {
    position: 2,
    at: '2026-11-26T15:01:04Z',
    kind: 'tool_result',
    name: 'container_logs',
    text: 'fatal: out of memory',
  },
  { position: 3, at: '2026-11-26T15:01:05Z', kind: 'error', name: null, text: 'provider timed out' },
  { position: 4, at: '2026-11-26T15:01:06Z', kind: 'notes', name: 'omitted', text: '… 12 more events not kept' },
]

describe('AgentRunList', () => {
  it('keeps reading while told to, so a run recorded a moment later appears without a reload', async () => {
    let reads = 0
    stubApi({
      'GET /agent-runs?kind=check&limit=30': () => ({
        body: { runs: ++reads < 2 ? [] : [agentRun({ id: 9, kind: 'check', on_demand: true, outcome: null })] },
      }),
    })
    render(
      <AuthContext.Provider value={auth}>
        <AgentRunList query="kind=check&limit=30" label="system checks" emptyTitle="None yet." pollWhile />
      </AuthContext.Provider>,
    )
    expect(await screen.findByText('None yet.')).toBeVisible()
    // The next read, about two seconds on, finds the check that has just been recorded.
    expect(await screen.findByText('On-demand check', {}, { timeout: 4000 })).toBeVisible()
  })

  it('keeps polling after a failed read and says it could not refresh', async () => {
    let reads = 0
    stubApi({
      'GET /agent-runs?kind=check&limit=30': () => {
        reads += 1
        if (reads === 2) return { status: 500, body: { detail: 'down' } }
        return { body: { runs: reads < 2 ? [] : [agentRun({ id: 9, kind: 'check', on_demand: true, outcome: null })] } }
      },
    })
    render(
      <AuthContext.Provider value={auth}>
        <AgentRunList query="kind=check&limit=30" label="system checks" emptyTitle="None yet." pollWhile />
      </AuthContext.Provider>,
    )
    expect(await screen.findByText('None yet.')).toBeVisible()
    expect(await screen.findByText(/Couldn't refresh system checks/, {}, { timeout: 4000 })).toBeVisible()
    expect(await screen.findByText('On-demand check', {}, { timeout: 6000 })).toBeVisible()
    expect(screen.queryByText(/Couldn't refresh/)).toBeNull()
  }, 15000)

  it('opens a run that is still going and shows its steps as they come, until it ends', async () => {
    let step = 0
    const events = [
      { position: 0, at: '2026-11-26T15:01:02Z', kind: 'request', name: null, text: 'Check the host' },
      {
        position: 1,
        at: '2026-11-26T15:01:03Z',
        kind: 'tool_call',
        name: 'list_containers',
        text: '{}',
        label: 'Read the status of the containers',
        subject: 'Host',
        short: 'container list',
      },
    ]
    const live = () => (step >= 2 ? { outcome: 'done', ended_at: '2026-11-26T15:01:09Z' } : { outcome: null })
    show(
      {
        'GET /agent-runs?kind=check': () => ({ body: { runs: [agentRun({ id: 4, kind: 'check', ...live() })] } }),
        'GET /agent-runs/4': () => {
          step += 1
          return { body: { ...agentRun({ id: 4, kind: 'check', ...live() }), events: events.slice(0, step) } }
        },
      },
      'kind=check',
    )
    // While it runs it says so, and its steps are open to be watched as they come.
    expect(await screen.findByText('Working… its findings show here when it ends.')).toBeVisible()
    expect(screen.getByText('Running')).toBeVisible()
    const steps = await screen.findByRole('list', { name: 'Steps' }, { timeout: 4000 })
    expect(steps).toHaveTextContent('Host1 stepcontainer list')
    expect(await screen.findByText('Done', {}, { timeout: 5000 })).toBeVisible()
  }, 15_000)

  it('stops reading again a run left open long past any time limit', async () => {
    const { fetchMock } = show(
      {
        'GET /agent-runs?kind=check': {
          body: { runs: [agentRun({ id: 5, kind: 'check', outcome: null, started_at: '2026-11-26T13:00:00Z' })] },
        },
      },
      'kind=check',
    )
    const head = await screen.findByRole('button', { name: /^Daily check/ })
    expect(head).toHaveAttribute('aria-expanded', 'false')
    await new Promise((resolve) => setTimeout(resolve, 2500))
    expect(fetchMock.mock.calls.filter(([url]) => String(url).startsWith('/api/agent-runs'))).toHaveLength(1)
  })

  it('shows ten runs a page', async () => {
    show({
      'GET /agent-runs?finding_id=1': {
        body: { runs: Array.from({ length: 13 }, (_, i) => agentRun({ id: i + 1 })) },
      },
    })
    const list = await screen.findByRole('list', { name: 'agent runs' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(10)
    await userEvent.click(screen.getByRole('button', { name: 'Next' }))
    expect(within(screen.getByRole('list', { name: 'agent runs' })).getAllByRole('listitem')).toHaveLength(3)
  })

  it("shows what a run asked of the model's thinking, and its thinking tokens", async () => {
    show({
      'GET /agent-runs?finding_id=1': {
        body: {
          runs: [
            agentRun({
              id: 2,
              kind: 'fix',
              thinking: 'on',
              effort: 'high',
              output_tokens: 2310,
              reasoning_tokens: 1880,
            }),
            agentRun({ id: 1, kind: 'proposal' }),
          ],
        },
      },
    })
    const list = await screen.findByRole('list', { name: 'agent runs' })
    const [fix, proposal] = within(list).getAllByRole('listitem')
    expect(within(fix).getByText('Thinking on · Effort high')).toHaveClass('run-thinking')
    expect(within(fix).getByText('12,345 in · 2,310 out (1,880 thinking)')).toBeVisible()
    expect(within(proposal).queryByText(/Thinking/)).not.toBeInTheDocument()
  })

  it('shows a skeleton first, then one row per run with kind, time, outcome, tool calls and tokens', async () => {
    show({
      'GET /agent-runs?finding_id=1': {
        body: {
          runs: [
            agentRun({ id: 2, kind: 'fix', outcome: 'failed', tool_calls: 1, cost: 0.0123, currency: 'INR' }),
            agentRun({ id: 1, kind: 'proposal', outcome: 'timeout' }),
          ],
        },
      },
    })
    expect(screen.getByText('Loading agent runs')).toBeInTheDocument()
    const list = await screen.findByRole('list', { name: 'agent runs' })
    const [fix, proposal] = within(list).getAllByRole('listitem')
    expect(within(fix).getByText('Fix')).toBeVisible()
    expect(within(fix).getByText('Nov 26, 3:01 PM UTC')).toBeVisible()
    expect(within(fix).getByText('Failed')).toBeVisible()
    expect(within(fix).getByText('1 tool call')).toBeVisible()
    expect(within(fix).getByText('12,345 in · 678 out')).toHaveClass('run-tokens')
    expect(within(fix).getByText('₹0.0123')).toBeVisible()
    expect(within(proposal).getByText('Fix proposal')).toBeVisible()
    expect(within(proposal).getByText('Timed out')).toBeVisible()
    expect(within(proposal).getByText('2 tool calls')).toBeVisible()
    expect(within(proposal).queryByText(/\$/)).not.toBeInTheDocument()
  })

  it('says so when there are no runs', async () => {
    show({ 'GET /agent-runs?finding_id=1': { body: { runs: [] } } })
    expect(await screen.findByText('No agent runs recorded for this finding yet.')).toBeVisible()
  })

  it('expands a run to its events in a log, and collapses it again', async () => {
    const { fetchMock } = show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun({ error: null })] } },
      'GET /agent-runs/7': { body: { ...agentRun(), events: EVENTS } },
    })
    const head = await screen.findByRole('button', { name: 'Investigation, Nov 26, 3:01 PM UTC' })
    expect(head).toHaveAttribute('aria-expanded', 'false')
    expect(fetchMock.mock.calls.some(([u]) => u === '/api/agent-runs/7')).toBe(false)
    await userEvent.click(head)
    expect(head).toHaveAttribute('aria-expanded', 'true')
    // The raw log is folded under the summary: open it.
    await userEvent.click(await screen.findByText('Raw log'))
    const log = await screen.findByRole('log', { name: 'Investigation · times in UTC' })
    expect(within(log).getByText('→ container_logs({"name":"web"})')).toBeVisible()
    expect(within(log).getByText('← container_logs: fatal: out of memory')).toBeVisible()
    expect(within(log).getByText('Investigate web')).toBeVisible()
    expect(within(log).getByText('provider timed out').closest('.vp-log-line')).toHaveClass('vp-log-error')
    expect(within(log).getByText('… 12 more events not kept').closest('.vp-log-line')).toHaveClass('vp-log-info')
    await userEvent.click(head)
    expect(screen.queryByRole('log')).not.toBeInTheDocument()
  })

  it("puts what a check found and the agent's notes first, with its steps and raw log folded", async () => {
    show(
      {
        'GET /agent-runs?kind=check': { body: { runs: [agentRun({ id: 3, kind: 'check' })] } },
        'GET /agent-runs/3': {
          body: {
            ...agentRun({ id: 3, kind: 'check' }),
            events: [
              { position: 0, at: '2026-11-26T15:01:02Z', kind: 'request', name: null, text: 'Run the check.' },
              {
                position: 1,
                at: '2026-11-26T15:01:03Z',
                kind: 'tool_call',
                name: 'container_details',
                text: '{"name":"web"}',
                label: 'Read the details of `web`',
                subject: 'web',
                short: 'details',
              },
              { position: 2, at: '2026-11-26T15:01:04Z', kind: 'tool_result', name: 'container_details', text: '{}' },
              {
                position: 3,
                at: '2026-11-26T15:01:05Z',
                kind: 'notes',
                name: null,
                text: '**Host** is fine.\n\n- `web` restarted twice',
              },
              {
                position: 4,
                at: '2026-11-26T15:01:06Z',
                kind: 'answer',
                name: null,
                text: '{"findings":[{"subject":"web","title":"Web keeps restarting"}]}',
              },
            ],
          },
        },
      },
      'kind=check',
    )
    await userEvent.click(await screen.findByRole('button', { name: /^Daily check/ }))
    const result = (await screen.findByRole('heading', { name: 'Result' })).closest('section') as HTMLElement
    expect(result).toHaveTextContent('Reported 1 finding:')
    expect(result).toHaveTextContent('web: Web keeps restarting')
    const notes = screen.getByRole('heading', { name: "Agent's notes" }).closest('section') as HTMLElement
    expect(within(notes).getByText('Host').tagName).toBe('STRONG')
    expect(within(notes).getByText('web').tagName).toBe('CODE')
    // Steps and the raw log are folded until asked for.
    expect(screen.queryByRole('list', { name: 'Steps' })).not.toBeInTheDocument()
    expect(screen.queryByRole('log')).not.toBeInTheDocument()
    await userEvent.click(screen.getByText('Steps · 1'))
    const steps = screen.getByRole('list', { name: 'Steps' })
    expect(within(steps).getByText('web')).toHaveClass('vp-mono')
    expect(steps).toHaveTextContent('web1 stepdetails')
    // A subject opens to each of its calls in full.
    const group = within(steps).getByRole('button', { name: 'web, 1 step' })
    expect(group).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(group)
    expect(group).toHaveAttribute('aria-expanded', 'true')
    const timeline = within(steps).getByRole('list', { name: 'Steps for web, times in UTC' })
    expect(timeline).toHaveTextContent('Read the details of web')
    expect(within(timeline).getByText('3:01:03 PM')).toHaveAttribute('datetime', '2026-11-26T15:01:03Z')
    expect(
      within(steps)
        .getAllByText('web')
        .map((e) => e.tagName),
    ).toEqual(['SPAN', 'CODE'])
  })

  it('groups steps by what they read, subjects in first-read order, the rest last, repeats once', async () => {
    const call = (position: number, subject: string | null, short: string) => ({
      position,
      at: '2026-11-26T15:01:02Z',
      kind: 'tool_call',
      name: 'x',
      text: '{}',
      subject,
      short,
    })
    show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun()] } },
      'GET /agent-runs/7': {
        body: {
          ...agentRun(),
          events: [
            call(0, 'Host', 'overview'),
            call(1, null, 'earlier output'),
            call(2, 'web', 'details'),
            call(3, 'Host', '24 h metrics'),
            call(4, 'web', '200 log lines'),
            call(5, 'web', 'details'),
          ],
        },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: /Investigation/ }))
    await userEvent.click(await screen.findByText('Steps · 6'))
    const rows = within(screen.getByRole('list', { name: 'Steps' })).getAllByRole('listitem')
    expect(rows.map((r) => r.textContent)).toEqual([
      'Host2 stepsoverview · 24 h metrics',
      'web3 stepsdetails · 200 log lines',
      'Other1 stepearlier output',
    ])
    expect(within(rows[0]).getByText('Host')).not.toHaveClass('vp-mono')
    expect(within(rows[1]).getByText('web')).toHaveClass('vp-mono')
  })

  it.each([
    ['{"findings":[]}', 'No problems found.'],
    ['{"fix":{"kind":"container","summary":"Restart `web`.","prompt":"p"}}', 'Proposed a fix: Restart web.'],
    ['{"fix":null}', 'No fix proposed.'],
    ['Restarted web; it answers again.', 'Restarted web; it answers again.'],
    ['{"outcome":"not_applied","reason":"The plan was unsafe."}', 'Not applied: The plan was unsafe.'],
  ])('says in words what the answer %s was', async (answer, words) => {
    show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun()] } },
      'GET /agent-runs/7': {
        body: {
          ...agentRun(),
          events: [{ position: 0, at: '2026-11-26T15:01:02Z', kind: 'answer', name: null, text: answer }],
        },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: /Investigation/ }))
    const result = (await screen.findByRole('heading', { name: 'Result' })).closest('section') as HTMLElement
    expect(result).toHaveTextContent(words)
  })

  it("shows a fix's report and then what its agent said it achieved", async () => {
    show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun()] } },
      'GET /agent-runs/7': {
        body: {
          ...agentRun(),
          events: [
            { position: 0, at: '2026-11-26T15:01:02Z', kind: 'answer', name: null, text: 'I restarted web.' },
            {
              position: 1,
              at: '2026-11-26T15:01:03Z',
              kind: 'answer',
              name: null,
              text: '{"outcome":"partly","reason":"Only one of two."}',
            },
          ],
        },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: /Investigation/ }))
    const result = (await screen.findByRole('heading', { name: 'Result' })).closest('section') as HTMLElement
    expect(result).toHaveTextContent('I restarted web.Partly applied: Only one of two.')
  })

  it('opens with the keyboard', async () => {
    show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun()] } },
      'GET /agent-runs/7': { body: { ...agentRun(), events: EVENTS } },
    })
    const head = await screen.findByRole('button', { name: /Investigation/ })
    head.focus()
    await userEvent.keyboard('{Enter}')
    expect(await screen.findByText('Raw log')).toBeVisible()
  })

  it('shows the run error and daily check findings reported, with a dash when unknown', async () => {
    show(
      {
        'GET /agent-runs?kind=check': {
          body: {
            runs: [
              agentRun({ id: 3, kind: 'check', findings_raised: 2, outcome: 'done' }),
              agentRun({ id: 4, kind: 'check', findings_raised: null, outcome: null, finished_at: null }),
            ],
          },
        },
      },
      'kind=check',
    )
    const [done, running] = await screen.findAllByRole('listitem')
    expect(within(done).getByText('Findings reported')).toBeVisible()
    expect(done).toHaveTextContent('Findings reported 2')
    expect(running).toHaveTextContent('Findings reported —')
    expect(within(running).getByText('Running')).toBeVisible()
  })

  it('offers to try again when the list cannot load', async () => {
    let calls = 0
    show({
      'GET /agent-runs?finding_id=1': () => (++calls === 1 ? { status: 500, body: {} } : { body: { runs: [] } }),
    })
    await userEvent.click(await screen.findByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No agent runs recorded for this finding yet.')).toBeVisible()
  })
})

describe('AgentRuns: Markdown the agent wrote', () => {
  it('sets the code in a reported finding title in mono', async () => {
    show({
      'GET /agent-runs?finding_id=1': { body: { runs: [agentRun({ id: 9, kind: 'investigation' })] } },
      'GET /agent-runs/9': {
        body: {
          ...agentRun({ id: 9, kind: 'investigation' }),
          events: [
            {
              position: 0,
              at: '2026-11-26T15:01:06Z',
              kind: 'answer',
              name: null,
              text: '{"findings":[{"subject":"jobs","title":"`jobs` keeps restarting"}]}',
            },
          ],
        },
      },
    })
    await userEvent.click(await screen.findByRole('button', { name: /^Investigation/ }))
    const result = (await screen.findByRole('heading', { name: 'Result' })).closest('section') as HTMLElement
    expect(within(result).getByText('jobs', { selector: 'code' })).toBeVisible()
    expect(result).not.toHaveTextContent('`')
  })
})
