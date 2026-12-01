import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { api } from '../api'
import { AuthContext } from '../auth/auth-context'
import type { Auth } from '../auth/auth-context'
import { fixFixture } from '../test-fixtures'
import { stubApi } from '../test-utils'
import type { Fix } from '../types'
import { FixPanel } from './FixPanel'

const auth = { request: api } as unknown as Auth

function show(fix: Fix | null, { findingOpen = true, onChange = vi.fn(), proposing = false } = {}) {
  render(
    <AuthContext.Provider value={auth}>
      <FixPanel findingId="f1" findingOpen={findingOpen} fix={fix} onChange={onChange} proposing={proposing} />
    </AuthContext.Provider>,
  )
  return onChange
}

describe('FixPanel', () => {
  it('shows the summary and keeps the prompt collapsed', () => {
    stubApi({})
    show(fixFixture())
    expect(screen.getByRole('heading', { name: 'Fix' })).toBeVisible()
    expect(screen.getByText('Container: web')).toBeVisible()
    expect(screen.getByText('Waiting for you')).toBeVisible()
    expect(screen.getByText('Restart web with a larger memory limit.')).toBeVisible()
    const details = screen.getByText('What the agent will be told').closest('details')
    expect(details).not.toHaveAttribute('open')
  })

  it('approves and reloads', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/approve': { status: 202, body: { started: true } } })
    const onChange = show(fixFixture())
    expect(screen.getByText('The agent will carry this out now, using only this container.')).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/approve')).toHaveLength(1)
  })

  it('shows why it cannot be approved', () => {
    stubApi({})
    show(fixFixture({ can_approve: false, cannot_approve: 'Another fix is running.' }))
    const approve = screen.getByRole('button', { name: 'Approve' })
    expect(approve).toBeDisabled()
    expect(approve).toHaveAccessibleDescription('Another fix is running.')
    expect(screen.getByText('Another fix is running.')).toBeVisible()
  })

  it('edits the prompt and marks it edited', async () => {
    const edited = fixFixture({ prompt: 'Do it gently.', prompt_edited: true })
    const { sent } = stubApi({ 'PUT /fixes/7': { body: edited } })
    const onChange = show(fixFixture())
    await userEvent.click(screen.getByText('What the agent will be told'))
    const save = screen.getByRole('button', { name: 'Save prompt' })
    expect(save).toBeDisabled()
    const box = screen.getByRole('textbox', { name: 'Prompt' })
    expect(box).toHaveAccessibleDescription(
      'The agent follows this when you approve. Edit it if it should do something different.',
    )
    await userEvent.clear(box)
    await userEvent.type(box, 'Do it gently.')
    await userEvent.click(save)
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('PUT /fixes/7')).toEqual([{ prompt: 'Do it gently.' }])
  })

  it('says when the prompt was edited', () => {
    stubApi({})
    show(fixFixture({ prompt_edited: true }))
    expect(screen.getByText('Edited by you')).toBeVisible()
  })

  it('rejects', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/reject': { status: 204 } })
    const onChange = show(fixFixture())
    await userEvent.click(screen.getByRole('button', { name: 'Reject' }))
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/reject')).toHaveLength(1)
  })

  it('shows steps and Stop while running', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/stop': { status: 204 } })
    const onChange = show(
      fixFixture({
        status: 'running',
        steps: [
          { position: 1, at: '2026-11-26T15:01:02Z', tool: 'restart_container', input: 'web', output: 'ok', ok: true },
        ],
      }),
    )
    expect(screen.getByText('Running')).toBeVisible()
    expect(screen.getByText('restart_container')).toBeVisible()
    expect(screen.getByText('3:01:02 PM')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument()
    const stop = screen.getByRole('button', { name: 'Stop' })
    expect(stop).toHaveAccessibleDescription('Stops the agent. An action already sent to Docker may still finish.')
    await userEvent.click(stop)
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/stop')).toHaveLength(1)
  })

  it('shows the report and steps when done', () => {
    stubApi({})
    show(
      fixFixture({
        status: 'done',
        report: 'Restarted web; it is healthy.',
        steps: [
          {
            position: 1,
            at: '2026-11-26T15:01:02Z',
            tool: 'restart_container',
            input: 'web',
            output: 'boom',
            ok: false,
          },
        ],
      }),
    )
    expect(screen.getByText('Done')).toBeVisible()
    expect(screen.getByText('Restarted web; it is healthy.')).toBeVisible()
    expect(screen.getByText('boom')).toBeVisible()
    expect(screen.getByText('Failed')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument()
  })

  it('offers Propose a fix when there is none and the finding is open', async () => {
    const { sent } = stubApi({ 'POST /findings/f1/fix': { status: 202, body: { started: true } } })
    const onChange = show(null)
    const propose = screen.getByRole('button', { name: 'Propose a fix' })
    expect(propose).toHaveAccessibleDescription('Asks the agent for a fix you can review before anything runs.')
    await userEvent.click(propose)
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /findings/f1/fix')).toHaveLength(1)
  })

  it('hides Propose a fix while the agent is off', () => {
    stubApi({})
    const { rerender } = render(
      <AuthContext.Provider value={auth}>
        <FixPanel findingId="f1" findingOpen fix={null} onChange={vi.fn()} agentState="off" />
      </AuthContext.Provider>,
    )
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Fix' })).not.toBeInTheDocument()
    rerender(
      <AuthContext.Provider value={auth}>
        <FixPanel
          findingId="f1"
          findingOpen
          fix={fixFixture({ status: 'rejected' })}
          onChange={vi.fn()}
          agentState="off"
        />
      </AuthContext.Provider>,
    )
    expect(screen.getByText('Rejected')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it('says the agent is working while the page waits, and offers the button when it stops', () => {
    stubApi({})
    const { rerender } = render(
      <AuthContext.Provider value={auth}>
        <FixPanel findingId="f1" findingOpen fix={null} onChange={vi.fn()} proposing />
      </AuthContext.Provider>,
    )
    expect(screen.getByText('The agent is working on a fix.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
    rerender(
      <AuthContext.Provider value={auth}>
        <FixPanel findingId="f1" findingOpen fix={null} onChange={vi.fn()} proposing={false} />
      </AuthContext.Provider>,
    )
    expect(screen.getByRole('button', { name: 'Propose a fix' })).toBeEnabled()
  })

  it('disables the other buttons while a request is in flight', async () => {
    let release: () => void = () => {}
    const gate = new Promise<void>((resolve) => (release = resolve))
    const { sent } = stubApi({
      'POST /fixes/7/approve': async () => {
        await gate
        return { status: 202, body: { started: true } }
      },
      'POST /fixes/7/reject': { status: 204 },
    })
    show(fixFixture())
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(screen.getByRole('button', { name: 'Reject' })).toBeDisabled()
    release()
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Reject' })).toBeEnabled())
    expect(sent('POST /fixes/7/reject')).toHaveLength(0)
  })

  it('offers another fix below a rejected one while the finding is open', async () => {
    const { sent } = stubApi({ 'POST /findings/f1/fix': { status: 202, body: { started: true } } })
    const onChange = show(fixFixture({ status: 'rejected', can_approve: false }))
    expect(screen.getByText('Rejected')).toBeVisible()
    expect(screen.getByText('Restart web with a larger memory limit.')).toBeVisible()
    const propose = screen.getByRole('button', { name: 'Propose a fix' })
    expect(propose).toHaveAccessibleDescription('Asks the agent for a fix you can review before anything runs.')
    await userEvent.click(propose)
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /findings/f1/fix')).toHaveLength(1)
  })

  it.each(['done', 'failed', 'stopped'] as const)('offers another fix after a %s one', (status) => {
    stubApi({})
    show(fixFixture({ status, can_approve: false }))
    expect(screen.getByRole('button', { name: 'Propose a fix' })).toBeEnabled()
  })

  it('says the agent is working below an old fix while the page waits', () => {
    stubApi({})
    show(fixFixture({ status: 'rejected', can_approve: false }), { proposing: true })
    expect(screen.getByText('The agent is working on a fix.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it.each(['proposed', 'approved', 'running'] as const)('offers no other fix while one is %s', (status) => {
    stubApi({})
    show(fixFixture({ status }))
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it('offers no other fix once the finding is closed', () => {
    stubApi({})
    show(fixFixture({ status: 'rejected', can_approve: false }), { findingOpen: false })
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it('holds Approve until an edited prompt is saved', async () => {
    stubApi({})
    show(fixFixture())
    const approve = screen.getByRole('button', { name: 'Approve' })
    expect(approve).toBeEnabled()
    await userEvent.click(screen.getByText('What the agent will be told'))
    const box = screen.getByRole('textbox', { name: 'Prompt' })
    await userEvent.type(box, ' Gently.')
    expect(approve).toBeDisabled()
    expect(approve).toHaveAccessibleDescription('Save the prompt first, so the agent follows what you see.')
    await userEvent.type(box, '{Backspace}'.repeat(' Gently.'.length))
    expect(approve).toBeEnabled()
    expect(approve).toHaveAccessibleDescription('The agent will carry this out now, using only this container.')
  })

  it('offers nothing when there is no fix and the finding is closed', () => {
    stubApi({})
    show(null, { findingOpen: false })
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it("shows the server's message on 409", async () => {
    stubApi({ 'POST /fixes/7/approve': { status: 409, body: { detail: 'Already decided.' } } })
    const onChange = show(fixFixture())
    await userEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(await screen.findByText('Already decided.')).toBeVisible()
    expect(onChange).toHaveBeenCalled()
  })
})
