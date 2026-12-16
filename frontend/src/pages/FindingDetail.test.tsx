import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, useNavigate } from 'react-router'

import App from '../App'

import { agentRun, findingDetail, fixFixture } from '../test-fixtures'
import { ADMIN, renderApp, stubApi } from '../test-utils'

type User = ReturnType<typeof userEvent.setup>

/** Mark as reviewed opens a dialog; its field is the optional Why?. */
async function openReview(user: User) {
  await user.click(await screen.findByRole('button', { name: 'Mark as reviewed' }))
  return screen.getByRole('alertdialog', { name: 'Mark this finding as reviewed?' })
}

async function review(user: User, why?: string) {
  const dialog = await openReview(user)
  if (why) await user.type(within(dialog).getByLabelText('Why? (optional)'), why)
  await user.click(within(dialog).getByRole('button', { name: 'Mark as reviewed' }))
}

function page(routes: Parameters<typeof stubApi>[0]) {
  return stubApi({
    'GET /setup/status': { body: { admin_created: true } },
    'GET /me': { body: ADMIN },
    ...routes,
  })
}

describe('Finding detail', () => {
  it('reads the finding again every 2 seconds while Run all is at work', async () => {
    const fix = fixFixture({ kind: 'host', target_name: 'Host', status: 'waiting', requests: [], batch_running: true })
    const { sent } = page({ 'GET /findings/f1': { body: findingDetail({ fix }) } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })
    await waitFor(() => expect(sent('GET /findings/f1').length).toBeGreaterThanOrEqual(2), { timeout: 3500 })
  })

  it('links the subject in the header to its page when it has one', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ subject_link: '/containers/web' }) } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })
    const line = screen.getByText(/· since 3:00 PM UTC · Found by investigation$/)
    expect(line).toHaveTextContent(/^on web · since/)
    expect(within(line).getByRole('link', { name: 'web' })).toHaveAttribute('href', '/containers/web')
  })

  it('links the host to the Host screen', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ subject: 'host', subject_link: '/hosts/local' }) } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })
    const line = screen.getByText(/· since 3:00 PM UTC · Found by investigation$/)
    expect(within(line).getByRole('link', { name: 'Host' })).toHaveAttribute('href', '/hosts/local')
  })

  it('shows plain text for a subject with no page', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ subject: 'old', subject_link: null }) } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })
    const line = screen.getByText(/^on old · since 3:00 PM UTC · Found by investigation$/)
    expect(within(line).queryByRole('link')).not.toBeInTheDocument()
  })

  it('shows placeholder text before the finding arrives', async () => {
    page({ 'GET /findings/f1': () => new Promise<never>(() => {}) })
    renderApp('/findings/f1')
    expect(await screen.findByText('Loading the finding')).toHaveClass('vp-sr-only')
    expect(document.querySelector('[aria-busy="true"] .vp-skel-text')).not.toBeNull()
  })

  it('shows the header, the three sections and the stored text', async () => {
    page({ 'GET /findings/f1': { body: findingDetail() } })
    renderApp('/findings/f1')
    expect(await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })).toBeVisible()
    expect(screen.getByText('Needs you')).toBeVisible()
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' })
    expect(within(crumbs).getByRole('link', { name: 'Findings' })).toHaveAttribute('href', '/findings')
    expect(within(crumbs).getByText('web')).toBeVisible()
    expect(screen.getByText(/^on web · since 3:00 PM UTC · Found by investigation$/)).toBeVisible()
    for (const name of ['Diagnosis', 'Evidence', 'Suggested fix']) {
      expect(screen.getByRole('heading', { level: 2, name })).toBeVisible()
    }
    expect(screen.getByText('The web container exits with code 137 every few minutes.')).toBeVisible()
    expect(screen.getByText('Raise the memory limit to 1 GiB.')).toBeVisible()
    expect(screen.getByText(/^Written by the agent, which can be wrong\./)).toBeVisible()
    expect(screen.getByText('Vegapunk changes nothing unless you approve a fix below.')).toBeVisible()
    expect(screen.getByText('docker logs web · times in UTC')).toBeVisible()
    expect(screen.getByText('fatal: out of memory')).toBeVisible()
    expect(screen.getByText('1:48:02 PM')).toBeVisible()
  })

  it('titles the evidence as docker logs when a log line follows a metric line', async () => {
    page({
      'GET /findings/f1': {
        body: findingDetail({
          evidence: [
            { source: 'metric', text: 'Memory at 98%', at: null },
            { source: 'log', text: 'fatal', at: null },
          ],
        }),
      },
    })
    renderApp('/findings/f1')
    expect(await screen.findByText('docker logs web · times in UTC')).toBeVisible()
  })

  it('survives malformed timestamps', async () => {
    page({
      'GET /findings/f1': {
        body: findingDetail({
          first_seen_at: 'garbage',
          status: 'resolved',
          resolved_at: 'also bad',
          evidence: [{ source: 'log', text: 'x', at: 'not a date' }],
        }),
      },
    })
    renderApp('/findings/f1')
    expect(await screen.findByText(/since garbage/)).toBeVisible()
    expect(screen.getByText('This stopped on its own at also bad.')).toBeVisible()
  })

  it('names a scheduled check', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ trigger: 'scheduled' }) } })
    renderApp('/findings/f1')
    expect(await screen.findByText(/Found by scheduled check$/)).toBeVisible()
  })

  it('shows evidence text literally', async () => {
    page({
      'GET /findings/f1': {
        body: findingDetail({ evidence: [{ source: 'log', text: '<b>x</b>', at: null }] }),
      },
    })
    renderApp('/findings/f1')
    expect(await screen.findByText('<b>x</b>')).toBeVisible()
  })

  it('copes with no evidence and no fix', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ evidence: [], suggested_fix: '' }) } })
    renderApp('/findings/f1')
    expect(await screen.findByText('No evidence lines were kept.')).toBeVisible()
    expect(screen.getByText("The agent didn't suggest a fix.")).toBeVisible()
  })

  it('passes an encoded id to the API', async () => {
    const { fetchMock } = page({ 'GET /findings/a%2Fb': { body: findingDetail({ id: 'a/b' }) } })
    renderApp('/findings/a%2Fb')
    expect(await screen.findByRole('link', { name: 'Ask agent' })).toBeVisible()
    expect(fetchMock.mock.calls.some(([url]) => url === '/api/findings/a%2Fb')).toBe(true)
    expect(screen.getByRole('link', { name: 'Ask agent' })).toHaveAttribute('href', '/agent?about=a%2Fb')
  })

  it('marks an open finding as reviewed, flips the badge and hides the button', async () => {
    const { sent } = page({
      'GET /findings/f1': { body: findingDetail() },
      'POST /findings/f1/review': { status: 204 },
    })
    renderApp('/findings/f1')
    const user = userEvent.setup()
    await review(user)
    expect(await screen.findByText('Reviewed')).toBeVisible()
    expect(screen.queryByText('Needs you')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Mark as reviewed' })).not.toBeInTheDocument()
    expect(sent('POST /findings/f1/review')).toHaveLength(1)
  })

  it('asks in a dialog with the optional Why?, focused, and Enter sends it', async () => {
    const { sent } = page({
      'GET /findings/f1': { body: findingDetail() },
      'POST /findings/f1/review': { status: 204 },
    })
    renderApp('/findings/f1')
    const user = userEvent.setup()
    await screen.findByRole('button', { name: 'Mark as reviewed' })
    expect(screen.queryByLabelText('Why? (optional)')).not.toBeInTheDocument()
    const dialog = await openReview(user)
    const field = within(dialog).getByLabelText('Why? (optional)')
    expect(field).toHaveFocus()
    expect(field).toHaveAttribute('maxlength', '200')
    expect(field).toHaveAccessibleDescription(/The agent reads it in later runs about this container/)
    await user.type(field, 'nightly backup job{Enter}')
    await screen.findByText('Reviewed')
    expect(sent('POST /findings/f1/review')).toEqual([{ reason: 'nightly backup job' }])
  })

  it('reads the finding again once reviewed, so the reason shows at once', async () => {
    let reviewed = false
    page({
      'GET /findings/f1': () => ({
        body: reviewed ? findingDetail({ status: 'reviewed', review_reason: 'nightly backup job' }) : findingDetail(),
      }),
      'POST /findings/f1/review': () => {
        reviewed = true
        return { status: 204 }
      },
    })
    renderApp('/findings/f1')
    await review(userEvent.setup(), 'nightly backup job')
    // Well before the next 30-second poll.
    expect(await screen.findByText('Your reason: nightly backup job', {}, { timeout: 2000 })).toBeVisible()
  })

  it('puts Ask agent in the header, and Mark as reviewed under the fix, before Agent runs', async () => {
    page({ 'GET /findings/f1': { body: findingDetail() } })
    renderApp('/findings/f1')
    const chat = await screen.findByRole('link', { name: 'Ask agent' })
    expect(chat.closest('.vp-pagehead')).not.toBeNull()
    const mark = screen.getByRole('button', { name: 'Mark as reviewed' })
    const fix = screen.getByRole('heading', { level: 2, name: 'Suggested fix' })
    const runs = screen.getByRole('heading', { level: 2, name: 'Agent runs' })
    expect(fix.compareDocumentPosition(mark) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(mark.compareDocumentPosition(runs) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('starts Why? empty on another finding, not with a reason typed for the last one', async () => {
    page({
      'GET /findings/f1': { body: findingDetail() },
      'GET /findings/f2': { body: findingDetail({ id: 'f2', title: 'Second finding' }) },
    })
    function GoToSecond() {
      const navigate = useNavigate()
      return <button onClick={() => navigate('/findings/f2')}>go to f2</button>
    }
    render(
      <MemoryRouter initialEntries={['/findings/f1']}>
        <App />
        <GoToSecond />
      </MemoryRouter>,
    )
    const user = userEvent.setup()
    const dialog = await openReview(user)
    await user.type(within(dialog).getByLabelText('Why? (optional)'), 'typed for f1')
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'go to f2' }))
    await screen.findByRole('heading', { name: 'Second finding' })
    const next = await openReview(user)
    expect(within(next).getByLabelText('Why? (optional)')).toHaveValue('')
  })

  it('sends no body when the reason is empty', async () => {
    const { sent } = page({
      'GET /findings/f1': { body: findingDetail() },
      'POST /findings/f1/review': { status: 204 },
    })
    renderApp('/findings/f1')
    await review(userEvent.setup())
    await screen.findByText('Reviewed')
    expect(sent('POST /findings/f1/review')).toEqual([undefined])
  })

  it('shows the saved reason of a reviewed finding, with no field', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ status: 'reviewed', review_reason: 'nightly backup job' }) } })
    renderApp('/findings/f1')
    expect(await screen.findByText('Your reason: nightly backup job')).toBeVisible()
    expect(screen.queryByLabelText('Why? (optional)')).not.toBeInTheDocument()
  })

  it('shows an alert and keeps the button when marking fails', async () => {
    page({
      'GET /findings/f1': { body: findingDetail() },
      'POST /findings/f1/review': { status: 500, body: { detail: 'Disk full.' } },
    })
    renderApp('/findings/f1')
    const user = userEvent.setup()
    await review(user)
    expect(await screen.findByRole('alert')).toHaveTextContent('Disk full.')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Mark as reviewed' })).toBeEnabled()
    expect(screen.getByText('Needs you')).toBeVisible()
  })

  it('offers no review for resolved or reviewed findings, and says when a resolved one stopped', async () => {
    page({
      'GET /findings/f1': {
        body: findingDetail({ status: 'resolved', resolved_at: '2026-11-26T16:30:00Z' }),
      },
    })
    renderApp('/findings/f1')
    expect(await screen.findByText('Resolved')).toBeVisible()
    expect(screen.getByText('This stopped on its own at 4:30 PM UTC.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Mark as reviewed' })).not.toBeInTheDocument()
  })

  it('shows the reviewed badge with no review button', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ status: 'reviewed' }) } })
    renderApp('/findings/f1')
    expect(await screen.findByText('Reviewed')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Mark as reviewed' })).not.toBeInTheDocument()
  })

  it.each([
    ['waiting', 'Agent: looking into it'],
    ['off', 'Agent: not run'],
    ['failed', "Agent: couldn't look"],
    ['none', 'Agent: found no cause'],
  ] as const)('says %s under the diagnosis', async (agent_state, label) => {
    page({ 'GET /findings/f1': { body: findingDetail({ agent_state }) } })
    renderApp('/findings/f1')
    expect(await screen.findByText(label)).toBeInTheDocument()
    expect(screen.queryByText(/^Written by the agent/)).not.toBeInTheDocument()
  })

  it('says nothing about the agent once it has a diagnosis', async () => {
    page({ 'GET /findings/f1': { body: findingDetail({ agent_state: 'done' }) } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { name: 'Diagnosis' })
    expect(screen.queryByText(/^Agent: /)).not.toBeInTheDocument()
  })

  it('has the Ask link with the right href', async () => {
    page({ 'GET /findings/f1': { body: findingDetail() } })
    renderApp('/findings/f1')
    const ask = await screen.findByRole('link', { name: 'Ask agent' })
    expect(ask).toHaveAttribute('href', '/agent?about=f1')
    expect(ask).toHaveClass('vp-btn', 'vp-btn-secondary')
  })

  it('offers to continue the conversation already started about it', async () => {
    const cid = 'c/d'
    page({ 'GET /findings/f1': { body: findingDetail({ conversation_id: cid }) } })
    renderApp('/findings/f1')
    const go = await screen.findByRole('link', { name: 'Ask agent' })
    expect(go).toHaveAttribute('href', '/agent?c=c%2Fd')
    expect(go).toHaveClass('vp-btn', 'vp-btn-secondary')
    expect(screen.getByRole('button', { name: 'Mark as reviewed' })).toBeVisible()
  })

  it('puts the breadcrumb, the Ask link and Mark as reviewed in that focus order', async () => {
    page({ 'GET /findings/f1': { body: findingDetail() } })
    renderApp('/findings/f1')
    await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })
    const ask = screen.getByRole('link', { name: 'Ask agent' })
    const mark = screen.getByRole('button', { name: 'Mark as reviewed' })
    expect(ask.compareDocumentPosition(mark) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const crumb = within(screen.getByRole('navigation', { name: 'Breadcrumb' })).getByRole('link', { name: 'Findings' })
    expect(crumb.compareDocumentPosition(ask) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('says the finding no longer exists on a 404, with a link back', async () => {
    page({ 'GET /findings/nope': { status: 404, body: { detail: 'No such finding.' } } })
    renderApp('/findings/nope')
    expect(await screen.findByText('This finding no longer exists')).toBeVisible()
    expect(screen.getByRole('link', { name: 'Back to findings' })).toHaveAttribute('href', '/findings')
  })

  it('offers a retry when loading fails', async () => {
    let calls = 0
    page({
      'GET /findings/f1': () =>
        ++calls === 1 ? { status: 500, body: { detail: 'Boom.' } } : { body: findingDetail() },
    })
    renderApp('/findings/f1')
    const user = userEvent.setup()
    expect(await screen.findByText("Couldn't load this finding")).toBeVisible()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { level: 1, name: 'web keeps restarting' })).toBeVisible()
  })

  it('offers Propose a fix again when no fix arrives within two minutes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      page({
        'GET /findings/f1': { body: findingDetail() },
        'POST /findings/f1/fix': { status: 202, body: { started: true } },
      })
      renderApp('/findings/f1')
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
      await user.click(await screen.findByRole('button', { name: 'Propose a fix' }))
      expect(await screen.findByText('The agent is working on a fix.')).toBeVisible()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(121_000)
      })
      expect(await screen.findByRole('button', { name: 'Propose a fix' })).toBeEnabled()
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps saying the agent is working below a rejected fix until the new one arrives', async () => {
    const old = fixFixture({ status: 'rejected', can_approve: false })
    let current = old
    page({
      'GET /findings/f1': () => ({ body: findingDetail({ fix: current }) }),
      'POST /findings/f1/fix': { status: 202, body: { started: true } },
    })
    renderApp('/findings/f1')
    await userEvent.click(await screen.findByRole('button', { name: 'Propose a fix' }))
    // the reload after the request still has the old fix: the page keeps waiting
    expect(await screen.findByText('The agent is working on a fix.')).toBeVisible()
    current = fixFixture({ id: 8 })
    await waitFor(() => expect(screen.getByText('Waiting for you')).toBeVisible(), { timeout: 4_000 })
    expect(screen.queryByText('The agent is working on a fix.')).not.toBeInTheDocument()
  })

  it('lists the agent runs for the finding under the fix, and says so when there are none', async () => {
    page({
      'GET /findings/f1': { body: findingDetail() },
      'GET /agent-runs?finding_id=f1': { body: { runs: [agentRun()] } },
    })
    renderApp('/findings/f1')
    const heading = await screen.findByRole('heading', { level: 2, name: 'Agent runs' })
    const section = heading.closest('section') as HTMLElement
    expect(await within(section).findByRole('button', { name: 'Investigation, Nov 26, 3:01 PM UTC' })).toBeVisible()
  })

  it('shows an empty note when no run was recorded', async () => {
    page({ 'GET /findings/f1': { body: findingDetail() } })
    renderApp('/findings/f1')
    expect(await screen.findByText('No agent runs recorded for this finding yet.')).toBeVisible()
  })
})

describe('Finding detail: Markdown the agent wrote', () => {
  it('sets inline code and bold in the title, diagnosis and suggested fix, with no markers left', async () => {
    page({
      'GET /findings/f1': {
        body: findingDetail({
          title: '`jobs` keeps restarting',
          diagnosis: 'It exits with **code 1**.\n\nThe file `/etc/jobs/config.yaml` is missing.',
          suggested_fix: 'Mount `config.yaml`.',
        }),
      },
    })
    renderApp('/findings/f1')
    const heading = await screen.findByRole('heading', { level: 1, name: 'jobs keeps restarting' })
    expect(within(heading).getByText('jobs').tagName).toBe('CODE')
    expect(screen.getByText('code 1').tagName).toBe('STRONG')
    expect(screen.getByText('/etc/jobs/config.yaml').tagName).toBe('CODE')
    expect(screen.getByText('config.yaml').tagName).toBe('CODE')
    expect(document.querySelector('.finding-article')?.textContent).not.toMatch(/`|\*\*/)
  })
})
