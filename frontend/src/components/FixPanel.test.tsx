import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'

import { api } from '../api'
import { AuthContext } from '../auth/auth-context'
import type { Auth } from '../auth/auth-context'
import { fixFixture } from '../test-fixtures'
import { stubApi } from '../test-utils'
import type { Fix, FixRequest } from '../types'
import { FixPanel } from './FixPanel'
import { ToastProvider } from './Toast'

const auth = { request: api } as unknown as Auth

function frame(children: ReactNode) {
  return (
    <AuthContext.Provider value={auth}>
      <ToastProvider>{children}</ToastProvider>
    </AuthContext.Provider>
  )
}

function show(fix: Fix | null, { findingOpen = true, onChange = vi.fn(), proposing = false } = {}) {
  render(
    frame(<FixPanel findingId="f1" findingOpen={findingOpen} fix={fix} onChange={onChange} proposing={proposing} />),
  )
  return onChange
}

const RESTART = {
  position: 1,
  at: '2026-11-26T15:01:02Z',
  tool: 'container_action',
  input: '{"action":"restart"}',
  output: 'Restarted.',
  ok: true,
}

describe('FixPanel', () => {
  it('asks a question naming the action and container, with the summary and why it asks', () => {
    stubApi({})
    show(fixFixture())
    expect(screen.getByRole('heading', { name: 'Fix' })).toBeVisible()
    expect(screen.getByText('Waiting for you')).toBeVisible()
    const card = screen.getByRole('group', { name: 'Apply this fix to web?' })
    expect(card).toHaveClass('vp-approval-pending')
    expect(within(card).getByText('web')).toHaveClass('vp-mono')
    expect(within(card).getByText('Restart web with a larger memory limit.')).toBeVisible()
    expect(within(card).getByText('Vegapunk asks before every fix.')).toBeVisible()
    expect(within(card).getByRole('button', { name: 'Apply fix to web' })).toHaveClass('vp-btn-primary')
    expect(within(card).getByRole('button', { name: 'Not now' })).toBeVisible()
    const details = screen.getByText('What the agent will be told').closest('details')
    expect(details).not.toHaveAttribute('open')
  })

  it.each([
    ['host', 'Run this fix on the host?'],
    ['repository', "Change web's repository?"],
  ] as const)('names a %s fix in its question', (kind, title) => {
    stubApi({})
    show(fixFixture({ kind, can_approve: false, cannot_approve: 'Repository fixes come in a later version.' }))
    expect(screen.getByRole('group', { name: title })).toBeVisible()
  })

  it('says what a host fix will do, and why it cannot run here', () => {
    stubApi({})
    const host = {
      kind: 'host' as const,
      target_id: null,
      target_name: 'Host',
      command_limit_seconds: 60,
      max_actions: 15,
      approval_reason:
        'Host fixes run commands on the host as the user Vegapunk runs as. They always ask, at every agent permission level.',
    }
    show(fixFixture(host))
    const apply = screen.getByRole('button', { name: /^Apply fix to / })
    expect(apply).toHaveAccessibleDescription(
      "The agent will run shell commands on the host as the user Vegapunk runs as (on Docker Desktop, in Docker's Linux VM), one at a time: at most 15, each stopped after 60 seconds. A command that needs root asks you again: you see every command, and confirm the list, before it runs. There is no rollback.",
    )
    expect(screen.getByText(/Host fixes run commands on the host as the user/)).toBeVisible()
  })

  it('holds a host fix the host cannot run, with the reason', () => {
    stubApi({})
    const reason = "Vegapunk isn't running as root. See docs/host-fixes.md."
    show(fixFixture({ kind: 'host', target_name: 'Host', can_approve: false, cannot_approve: reason }))
    const apply = screen.getByRole('button', { name: /^Apply fix to / })
    expect(apply).toBeDisabled()
    expect(apply).toHaveAccessibleDescription(reason)
  })

  it("lists a host fix's commands with their exit codes, a failed one as an error", () => {
    stubApi({})
    const step = (position: number, command: string, output: string, ok: boolean) => ({
      position,
      at: '2026-11-26T15:01:02Z',
      tool: 'host_command',
      input: JSON.stringify({ command }),
      output,
      ok,
    })
    show(
      fixFixture({
        kind: 'host',
        target_name: 'Host',
        status: 'failed',
        report: 'No command exited successfully.',
        steps: [step(1, 'df -h /', 'Exit code 0.\n/dev/sda1 91%', true), step(2, 'rm /x', 'Exit code 1.', false)],
      }),
    )
    expect(screen.getByText('The fix on the host failed.')).toBeVisible()
    expect(screen.getByText(/\$ df -h \/ → Exit code 0\./)).toBeVisible()
    expect(screen.getByText(/\$ rm \/x → Exit code 1\./)).toBeVisible()
  })

  it('applies and reloads', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/approve': { status: 202, body: { started: true } } })
    const onChange = show(fixFixture())
    const apply = screen.getByRole('button', { name: /^Apply fix to / })
    expect(apply).toHaveAccessibleDescription('The agent will carry this out now, using only this container.')
    await userEvent.click(apply)
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/approve')).toHaveLength(1)
  })

  it('shows why it cannot be applied', () => {
    stubApi({})
    show(fixFixture({ can_approve: false, cannot_approve: 'Another fix is running.' }))
    const apply = screen.getByRole('button', { name: /^Apply fix to / })
    expect(apply).toBeDisabled()
    expect(apply).toHaveAccessibleDescription('Another fix is running.')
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

  it('rejects with Not now, then Reject fix', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/reject': { status: 204 } })
    const onChange = show(fixFixture())
    await userEvent.click(screen.getByRole('button', { name: 'Not now' }))
    expect(sent('POST /fixes/7/reject')).toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Reject the fix for web' }))
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/reject')).toHaveLength(1)
  })

  it('shows a running fix as under way, with its steps in a log', () => {
    stubApi({})
    show(fixFixture({ status: 'running', steps: [RESTART] }))
    expect(screen.getByText('Running')).toBeVisible()
    const card = screen.getByRole('group', { name: 'Apply this fix to web?' })
    expect(within(card).getByRole('button', { name: 'Applying…' })).toBeDisabled()
    expect(within(card).getByRole('button', { name: 'Not now' })).toBeDisabled()
    const log = screen.getByRole('log', { name: 'Container actions on web · times in UTC' })
    expect(within(log).getByText('3:01:02 PM')).toBeVisible()
    expect(within(log).getByText('restart → Restarted.')).toBeVisible()
  })

  it('names its steps in words, never by tool name', () => {
    stubApi({})
    show(
      fixFixture({
        kind: 'host',
        target_id: null,
        target_name: 'Host',
        status: 'done',
        steps: [
          { ...RESTART, tool: 'host_command', input: '{"command":"df -h /"}', output: 'Exit code 0.' },
          {
            ...RESTART,
            position: 2,
            tool: 'root_command',
            input: '{"command":"systemctl restart docker"}',
            output: 'Exit code 0.',
          },
          { ...RESTART, position: 3, tool: 'verify', input: '', output: 'Verified: it stayed clear.' },
        ],
      }),
    )
    const log = screen.getByRole('log', { name: 'Commands, root commands and verification on the host · times in UTC' })
    expect(within(log).getByText('$ df -h / → Exit code 0.')).toBeVisible()
    expect(within(log).getByText('Verified: it stayed clear.')).toBeVisible()
  })

  it.each([
    ['docker_cleanup', '{"what":"dangling_images"}', 'Docker clean-up', 'unused images → Freed 1 GB.'],
    ['docker_cleanup', '{"what":"build_cache"}', 'Docker clean-up', 'build cache → Freed 1 GB.'],
    ['rollback', '{"container":"web.vegapunk-rollback-7"}', 'Rollback', 'roll back → Freed 1 GB.'],
    [
      'discard_rollback',
      '{"container":"web.vegapunk-rollback-7"}',
      'Discarded rollback',
      'discard the kept copy → Freed 1 GB.',
    ],
  ])('shows a %s step in words', (tool, input, title, text) => {
    stubApi({})
    show(fixFixture({ status: 'done', steps: [{ ...RESTART, tool, input, output: 'Freed 1 GB.' }] }))
    const log = screen.getByRole('log', { name: `${title} on web · times in UTC` })
    expect(within(log).getByText(text)).toBeVisible()
  })

  it('marks a failed step as an error line', () => {
    stubApi({})
    show(fixFixture({ status: 'running', steps: [{ ...RESTART, output: 'No such container.', ok: false }] }))
    const line = screen.getByText('restart → No such container.').closest('.vp-log-line')
    expect(line).toHaveClass('vp-log-error')
    expect(line).toHaveTextContent('ERROR')
  })

  it('asks before stopping a running fix, and stops on confirm', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/stop': { status: 204 } })
    const onChange = show(fixFixture({ status: 'running' }))
    expect(screen.queryByRole('button', { name: /^Apply fix to / })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Stop the fix on web?' })
    expect(dialog).toHaveTextContent('The agent stops. An action already sent to Docker may still finish.')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Stop the fix on web' }))
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/stop')).toHaveLength(1)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })

  it('sends nothing when stopping is cancelled', async () => {
    const { sent } = stubApi({})
    show(fixFixture({ status: 'approved' }))
    await userEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await userEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(sent('POST /fixes/7/stop')).toHaveLength(0)
  })

  it('names what was done as the result, with the report and the steps as the evidence', () => {
    stubApi({})
    show(fixFixture({ status: 'done', report: 'Restarted web; it is healthy.', steps: [RESTART] }))
    expect(screen.getByText('Done')).toBeVisible()
    const card = screen.getByRole('group', { name: 'Applied the fix to web.' })
    expect(card).toHaveClass('vp-approval-result')
    expect(within(card).getByText('Restarted web; it is healthy.')).toBeVisible()
    expect(within(card).getByRole('log')).toHaveTextContent('restart → Restarted.')
    expect(screen.getAllByRole('log')).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Stop' })).not.toBeInTheDocument()
  })

  it('shows a failed fix with the report and the steps', () => {
    stubApi({})
    show(fixFixture({ status: 'failed', report: 'No action was carried out. Docker refused.', steps: [] }))
    expect(screen.getByText('Failed')).toBeVisible()
    const card = screen.getByRole('group', { name: 'The fix on web failed.' })
    expect(within(card).getByText('No action was carried out. Docker refused.')).toBeVisible()
    expect(within(card).queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument()
  })

  it("names what the agent said when a fix wasn't applied, with its reason", () => {
    stubApi({})
    show(
      fixFixture({
        status: 'failed',
        report: 'The agent reports nothing was changed. The plan was unsafe.',
        agent_outcome: 'not_applied',
        agent_reason: 'The plan was unsafe.',
        steps: [RESTART],
      }),
    )
    expect(screen.getByText('Failed')).toBeVisible()
    const card = screen.getByRole('group', { name: 'Not applied: The plan was unsafe.' })
    expect(within(card).getByText('The agent reports nothing was changed. The plan was unsafe.')).toBeVisible()
  })

  it('says what the agent said of a fix that is done', () => {
    stubApi({})
    show(fixFixture({ status: 'done', agent_outcome: 'applied', agent_reason: 'It answers again.', steps: [RESTART] }))
    expect(screen.getByText('The agent says: Applied: It answers again.')).toBeVisible()
  })

  it('says a stopped fix was stopped by you', () => {
    stubApi({})
    show(fixFixture({ status: 'stopped', report: 'The agent was stopped.', steps: [RESTART] }))
    const card = screen.getByRole('group', { name: 'Stopped by you.' })
    expect(within(card).getByText('The agent was stopped.')).toBeVisible()
    expect(within(card).getByRole('log')).toHaveTextContent('restart → Restarted.')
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

  it('says the agent is working while the page waits, and offers the button when it stops', () => {
    stubApi({})
    const { rerender } = render(frame(<FixPanel findingId="f1" findingOpen fix={null} onChange={vi.fn()} proposing />))
    expect(screen.getByText('The agent is working on a fix.')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
    rerender(frame(<FixPanel findingId="f1" findingOpen fix={null} onChange={vi.fn()} proposing={false} />))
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
    await userEvent.click(screen.getByRole('button', { name: /^Apply fix to / }))
    expect(screen.getByRole('button', { name: 'Not now' })).toBeDisabled()
    release()
    await vi.waitFor(() => expect(screen.getByRole('button', { name: 'Not now' })).toBeEnabled())
    expect(sent('POST /fixes/7/reject')).toHaveLength(0)
  })

  it('shows a rejected fix as one line, and offers another while the finding is open', async () => {
    const { sent } = stubApi({ 'POST /findings/f1/fix': { status: 202, body: { started: true } } })
    const onChange = show(fixFixture({ status: 'rejected', can_approve: false }))
    expect(screen.getByText('Rejected')).toBeVisible()
    expect(screen.getByRole('group', { name: 'Not applied. Nothing ran.' })).toHaveClass('vp-approval-dismissed')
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

  it('holds Apply fix until an edited prompt is saved', async () => {
    stubApi({})
    show(fixFixture())
    const apply = screen.getByRole('button', { name: /^Apply fix to / })
    expect(apply).toBeEnabled()
    await userEvent.click(screen.getByText('What the agent will be told'))
    const box = screen.getByRole('textbox', { name: 'Prompt' })
    await userEvent.type(box, ' Gently.')
    expect(apply).toBeDisabled()
    expect(apply).toHaveAccessibleDescription('Save the prompt first, so the agent follows what you see.')
    await userEvent.type(box, '{Backspace}'.repeat(' Gently.'.length))
    expect(apply).toBeEnabled()
    expect(apply).toHaveAccessibleDescription('The agent will carry this out now, using only this container.')
  })

  it('offers nothing when there is no fix and the finding is closed', () => {
    stubApi({})
    show(null, { findingOpen: false })
    expect(screen.queryByRole('button', { name: 'Propose a fix' })).not.toBeInTheDocument()
  })

  it("shows the server's message on 409", async () => {
    stubApi({ 'POST /fixes/7/approve': { status: 409, body: { detail: 'Already decided.' } } })
    const onChange = show(fixFixture())
    await userEvent.click(screen.getByRole('button', { name: /^Apply fix to / }))
    expect(await screen.findByText('Already decided.')).toBeVisible()
    expect(onChange).toHaveBeenCalled()
  })

  it.each([
    ['done', 'Fix on web finished'],
    ['failed', 'Fix on web failed'],
  ] as const)('raises a toast when a running fix ends %s', async (status, title) => {
    stubApi({})
    const props = { findingId: 'f1', findingOpen: true, onChange: vi.fn() }
    const { rerender } = render(frame(<FixPanel {...props} fix={fixFixture({ status: 'running' })} />))
    expect(screen.queryByText(title)).not.toBeInTheDocument()
    rerender(frame(<FixPanel {...props} fix={fixFixture({ status, report: 'Over.', steps: [RESTART] })} />))
    const region = screen.getByRole('region', { name: 'Notifications' })
    expect(await within(region).findByText(title)).toBeVisible()
  })

  it('raises no toast for a fix that had already ended when the page opened', () => {
    stubApi({})
    show(fixFixture({ status: 'done', report: 'Over.', steps: [RESTART] }))
    expect(screen.queryByText('Fix on web finished')).not.toBeInTheDocument()
  })

  it('gives the reason line the API sends', () => {
    stubApi({})
    show(fixFixture({ approval_reason: 'Agent permission level is Auto-fix.' }))
    const card = screen.getByRole('group', { name: 'Apply this fix to web?' })
    expect(within(card).getByText('Agent permission level is Auto-fix.')).toBeVisible()
  })

  it('says an update may recreate the container and keeps a copy', () => {
    stubApi({})
    show(fixFixture({ prompt: 'Update web to the newest image.' }))
    expect(screen.getByRole('button', { name: /^Apply fix to / })).toHaveAccessibleDescription(
      'web may be recreated from the newest image of its tag, so it is down for a moment; a stopped copy is kept so you can roll back.',
    )
  })

  it('asks about Docker itself for a clean-up', () => {
    stubApi({})
    show(fixFixture({ kind: 'docker', target_name: 'Docker', target_id: null, prompt: 'Remove the build cache.' }))
    expect(screen.getByRole('group', { name: "Clean up Docker's disk space?" })).toBeVisible()
    expect(screen.getByRole('button', { name: /^Apply fix to / })).toHaveAccessibleDescription(
      'The agent will free Docker disk space now. Running containers, their images and volumes are not touched.',
    )
  })

  it.each([
    ['pending', 'Checking', "Vegapunk is watching the finding's signal for 10 minutes after it clears."],
    ['verified', 'Verified', "The finding's signal stayed clear for 10 minutes."],
    ['not_verified', 'Not verified', "The finding's signal came back."],
    ['not_applicable', 'Check it yourself', 'Vegapunk had nothing to watch for this fix, so check it yourself.'],
  ] as const)('shows a done fix as %s', (verification, label, text) => {
    stubApi({})
    show(fixFixture({ status: 'done', verification, verify_minutes: 10, approved_by: 'you' }))
    expect(screen.getByText(label)).toBeVisible()
    expect(screen.getByText(text)).toBeVisible()
    expect(screen.getByText('Approved by you')).toBeVisible()
  })

  it.each([
    [
      'pending',
      1,
      'Checking',
      'Waiting for the next daily checks (2 of 3). Each one looks for the problem and says whether the fix held.',
    ],
    ['verified', 0, 'Verified', 'A daily check saw that the problem is gone.'],
    ['not_verified', 0, 'Not verified', 'A daily check saw the problem again.'],
    [
      'not_seen',
      3,
      'Not seen',
      "Not seen: the problem didn't come up in 3 daily checks, so nothing shows whether the fix held. Check it yourself if it comes back.",
    ],
    ['not_applicable', 0, 'Check it yourself', 'The finding was closed before the daily checks judged this fix.'],
  ] as const)('shows a fix the daily checks judge as %s', (verification, checks, label, text) => {
    stubApi({})
    show(
      fixFixture({
        status: 'done',
        verification,
        verify_checks: checks,
        verify_max_checks: 3,
        verify_note: 'Verified by the daily check: transcodes in `jellyfin` finished without errors.',
      }),
    )
    expect(screen.getByText(label)).toBeVisible()
    expect(screen.getByText(text)).toBeVisible()
    const note = screen.getByText(/^Latest daily check:/)
    expect(note).toHaveTextContent('Verified by the daily check: transcodes in jellyfin finished without errors.')
    expect(within(note).getByText('jellyfin').tagName).toBe('CODE')
  })

  it('shows no daily-check note for a fix watched through its signal', () => {
    stubApi({})
    show(fixFixture({ status: 'done', verification: 'verified', verify_checks: null, verify_note: 'Verified: x' }))
    expect(screen.queryByText(/^Latest daily check:/)).toBeNull()
  })

  it('says when Auto-fix approved it', () => {
    stubApi({})
    show(fixFixture({ status: 'running', approved_by: 'auto-fix' }))
    expect(screen.getByText('Approved by Auto-fix')).toBeVisible()
  })

  it('rolls an update back after confirming', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/rollback': { body: { ok: true, message: 'Rolled back.' } } })
    const onChange = show(
      fixFixture({
        status: 'done',
        verification: 'not_verified',
        rollback_container: 'web.vegapunk-rollback-7',
        can_rollback: true,
        can_discard_rollback: true,
      }),
    )
    expect(screen.getByText("The finding's signal came back. You can roll the update back.")).toBeVisible()
    expect(screen.getByText('web.vegapunk-rollback-7')).toHaveClass('vp-mono')
    await userEvent.click(screen.getByRole('button', { name: 'Roll back' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Roll web back?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Roll back web' }))
    await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
    expect(sent('POST /fixes/7/rollback')).toHaveLength(1)
  })

  it('discards the kept copy after confirming, and says when it would go anyway', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/discard-rollback': { body: { ok: true, message: 'Discarded.' } } })
    show(
      fixFixture({
        status: 'done',
        verification: 'verified',
        rollback_container: 'web.vegapunk-rollback-7',
        can_rollback: true,
        can_discard_rollback: true,
        rollback_keep_hours: 24,
      }),
    )
    const discard = screen.getByRole('button', { name: 'Discard rollback' })
    expect(discard).toHaveAccessibleDescription('Removes the copy now. Otherwise it goes 24 hours after the fix.')
    await userEvent.click(discard)
    const dialog = screen.getByRole('alertdialog', { name: 'Remove the kept copy of web?' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Remove the kept copy of web' }))
    await vi.waitFor(() => expect(sent('POST /fixes/7/discard-rollback')).toHaveLength(1))
  })

  it('cannot roll back while the API says no', () => {
    stubApi({})
    show(
      fixFixture({
        status: 'done',
        rollback_container: 'web.vegapunk-rollback-7',
        can_rollback: false,
        can_discard_rollback: false,
      }),
    )
    expect(screen.getByRole('button', { name: 'Roll back' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Discard rollback' })).toBeDisabled()
  })

  it.each([
    ['failed', 'Same as an earlier fix that failed'],
    ['rolled_back', 'Same as an earlier fix that was rolled back'],
    ['not_verified', "Same as an earlier fix that wasn't verified"],
    ['rejected', 'Same as an earlier fix you rejected'],
  ] as const)('says when a proposed fix repeats one that %s, and still lets you apply it', (outcome, title) => {
    stubApi({})
    show(fixFixture({ repeats: { fix_id: 3, outcome, at: '2026-11-25T15:00:00Z' } }))
    const note = screen.getByRole('alert')
    expect(within(note).getByText(title)).toBeVisible()
    expect(within(note).getByText(/Nov 25/)).toBeVisible()
    expect(screen.getByRole('button', { name: 'Apply fix to web' })).toBeEnabled()
  })

  it('has no repeat note when the fix repeats nothing', () => {
    stubApi({})
    show(fixFixture({ repeats: null }))
    expect(screen.queryByText(/Same as an earlier fix/)).not.toBeInTheDocument()
  })

  it('asks in a dialog after Not now, with the optional Why? focused, and Enter sends it', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/reject': { status: 204 } })
    const onChange = show(fixFixture())
    const user = userEvent.setup()
    expect(screen.queryByLabelText('Why? (optional)')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Reject this fix for web?' })
    const field = within(dialog).getByLabelText('Why? (optional)')
    expect(field).toHaveFocus()
    expect(field).toHaveAccessibleDescription(/The agent reads it in later runs about this container/)
    await user.type(field, 'nightly backup job{Enter}')
    expect(sent('POST /fixes/7/reject')).toEqual([{ reason: 'nightly backup job' }])
    expect(onChange).toHaveBeenCalled()
  })

  it('starts Why? empty for the next fix, not with a reason typed for an earlier one', async () => {
    stubApi({})
    const panel = (fix: Fix) => frame(<FixPanel findingId="f1" findingOpen fix={fix} onChange={vi.fn()} />)
    const { rerender } = render(panel(fixFixture()))
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    await user.type(screen.getByLabelText('Why? (optional)'), 'typed for fix 7')
    rerender(panel(fixFixture({ id: 8 })))
    expect(screen.queryByLabelText('Why? (optional)')).not.toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    expect(screen.getByLabelText('Why? (optional)')).toHaveValue('')
  })

  it('sends no body when Why? is left empty', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/reject': { status: 204 } })
    show(fixFixture())
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    await user.click(screen.getByRole('button', { name: 'Reject the fix for web' }))
    expect(sent('POST /fixes/7/reject')).toEqual([undefined])
  })

  it('Cancel closes Why? and sends nothing', async () => {
    const { sent } = stubApi({ 'POST /fixes/7/reject': { status: 204 } })
    show(fixFixture())
    const user = userEvent.setup()
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(sent('POST /fixes/7/reject')).toHaveLength(0)
  })

  it('limits the reason to 200 characters', async () => {
    stubApi({})
    show(fixFixture())
    await userEvent.setup().click(screen.getByRole('button', { name: 'Not now' }))
    expect(screen.getByLabelText('Why? (optional)')).toHaveAttribute('maxlength', '200')
  })

  it('shows a saved reason on a rejected fix', () => {
    stubApi({})
    show(fixFixture({ status: 'rejected', can_approve: false, reject_reason: 'nightly backup job' }))
    expect(screen.getByText('Your reason: nightly backup job')).toBeVisible()
    expect(screen.queryByLabelText('Why? (optional)')).not.toBeInTheDocument()
  })

  describe('command requests', () => {
    const asked = (over: Partial<FixRequest> = {}): FixRequest => ({
      id: 3,
      command: 'systemctl restart nginx',
      decided_command: null,
      edited: false,
      reason: 'nginx is stuck',
      as_root: true,
      source: 'agent',
      state: 'pending',
      created_at: '2026-11-26T15:01:02Z',
      decided_at: null,
      timeout: null,
      step_position: null,
      folder: null,
      position: 1,
      total: 1,
      waits_for: null,
      after_failure: null,
      ...over,
    })
    // Numbered as the server numbers them: later pending ones wait for the first not decided.
    const hostFix = (requests: FixRequest[], over: Partial<Fix> = {}) => {
      const first = requests.findIndex((r) => r.state === 'pending' || r.state === 'running')
      const numbered = requests.map((r, i) => ({
        ...r,
        position: i + 1,
        total: requests.length,
        waits_for: r.state === 'pending' && first !== -1 && first < i ? first + 1 : null,
      }))
      return fixFixture({ kind: 'host', target_name: 'Host', status: 'waiting', requests: numbered, ...over })
    }
    const context = {
      'GET /hosts/local': { body: { name: 'Mac mini', hostname: 'docker-desktop' } },
      'GET /settings/agent': {
        body: {
          permission_level: 'ask_first',
          host_identity: { user: 'alice', uid: 1000, gid: 1000, home: '/home/alice' },
        },
      },
    }
    const FIX = { 'GET /fixes/7': { body: {} } }

    const rows = () => screen.getAllByRole('listitem', { name: /^Command \d+ of \d+$/ })
    const commands = () => screen.getByRole('region', { name: /commands? (needs? root|waits? for you)|^Running / })

    it('lists the commands first under the Fix heading, in one section, with number, command and reason', async () => {
      stubApi(context)
      show(hostFix([asked(), asked({ id: 4, command: 'docker restart web', reason: 'start it again' })]))
      expect(screen.getByText('Waiting for you: 2 commands')).toBeVisible()
      const section = screen.getByRole('region', { name: '2 commands need root' })
      expect(
        await within(section).findByText('On Mac mini. The fix paused here, and nothing runs until you choose.'),
      ).toBeVisible()
      const [first, second] = rows()
      expect(first).toHaveAccessibleName('Command 1 of 2')
      expect(within(first).getByText('1')).toHaveClass('vp-mono')
      expect(within(first).getByText('systemctl restart nginx')).toHaveClass('vp-mono')
      expect(within(first).getByText('nginx is stuck')).toBeVisible()
      expect(within(second).getByText('docker restart web')).toBeVisible()
      // No "as root" tag on the rows: the section says root.
      for (const row of rows()) expect(row).not.toHaveTextContent(/as root/i)
      // The list comes before the fix's summary.
      const summary = screen.getByText('Restart web with a larger memory limit.')
      expect(section.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    })

    it('says a command run as the user runs as them, and titles a mixed list "wait for you"', async () => {
      stubApi(context)
      show(hostFix([asked(), asked({ id: 4, command: 'df -h', as_root: false, source: 'decision' })]))
      const section = screen.getByRole('region', { name: '2 commands wait for you' })
      const user = within(section).getByRole('listitem', { name: 'Command 2 of 2' })
      expect(await within(user).findByText('alice')).toHaveClass('vp-mono')
      expect(user).toHaveTextContent('Runs as alice')
      expect(within(section).getByRole('listitem', { name: 'Command 1 of 2' })).not.toHaveTextContent('Runs as')
    })

    it.each([
      [true, '1 command needs root'],
      [false, '1 command waits for you'],
    ])('names one command in singular (root %s)', (as_root, title) => {
      stubApi(context)
      show(hostFix([asked({ as_root })]))
      expect(screen.getByRole('region', { name: title })).toBeVisible()
      expect(screen.getByText('Waiting for you: 1 command')).toBeVisible()
    })

    it('offers Edit and Skip on every pending row, named for its command', () => {
      stubApi(context)
      show(hostFix([asked(), asked({ id: 4, command: 'df -h' }), asked({ id: 5, command: 'ls' })]))
      rows().forEach((row, i) => {
        expect(
          within(row)
            .getAllByRole('button')
            .map((b) => b.textContent),
        ).toEqual(['Edit', 'Skip'])
        expect(within(row).getByRole('button', { name: `Edit command ${i + 1}` })).toBeEnabled()
        expect(within(row).getByRole('button', { name: `Skip command ${i + 1}` })).toBeEnabled()
      })
      expect(screen.queryByLabelText('Time limit')).not.toBeInTheDocument()
    })

    it('keeps decided rows in the list with how they ended, in place of buttons', () => {
      stubApi(context)
      const step = { position: 1, at: '2026-11-26T15:02:00Z', tool: 'root_command', input: '{}', ok: true }
      show(
        hostFix(
          [
            asked({ state: 'ran', step_position: 1, decided_command: 'systemctl restart nginx -q', edited: true }),
            asked({ id: 5, state: 'skipped', skipped_by: 'admin', decided_at: '2026-11-26T15:03:00Z' }),
            asked({ id: 6, state: 'skipped', skipped_by: 'auto', decided_at: '2026-11-26T15:03:00Z' }),
            asked({ id: 7, command: 'df -h' }),
          ],
          { steps: [{ ...step, output: 'Exit code 0.\nok' }] },
        ),
      )
      const [ran, mine, auto, next] = rows()
      expect(within(ran).getByText('Ran. Exit code 0. You edited the command.')).toBeVisible()
      expect(within(ran).getByText('systemctl restart nginx -q')).toHaveClass('vp-mono')
      expect(within(ran).queryByRole('button')).not.toBeInTheDocument()
      expect(within(mine).getByText('Skipped by you.')).toBeVisible()
      expect(within(auto).getByText('Skipped automatically.')).toBeVisible()
      expect(within(next).getByRole('button', { name: 'Edit command 4' })).toBeEnabled()
      expect(screen.getByRole('region', { name: '1 command needs root' })).toBeVisible()
      expect(screen.getByRole('button', { name: 'Run 1 command as root' })).toBeEnabled()
    })

    it.each([
      [{ position: 1, outcome: 'exit', exit_code: 2 } as const, 'Command 1 failed: exit code 2.'],
      [{ position: 1, outcome: 'refused', exit_code: null } as const, 'Command 1 was refused.'],
      [{ position: 1, outcome: 'stopped', exit_code: null } as const, 'Command 1 was stopped.'],
      [{ position: 1, outcome: 'interrupted', exit_code: null } as const, 'Command 1 was interrupted.'],
    ])('warns inside the row after a failed one (%o)', (failed, title) => {
      stubApi(context)
      show(hostFix([asked({ state: 'ran', step_position: 1 }), asked({ id: 4, after_failure: failed })]))
      const next = screen.getByRole('listitem', { name: 'Command 2 of 2' })
      const alert = within(next).getByRole('alert')
      expect(alert).toHaveTextContent(title)
      expect(alert).toHaveTextContent('Check its output before running this one.')
      expect(alert.compareDocumentPosition(within(next).getByText('systemctl restart nginx'))).toBe(
        Node.DOCUMENT_POSITION_FOLLOWING,
      )
      // The button runs the rest again.
      expect(screen.getByRole('button', { name: 'Run 1 command as root' })).toBeEnabled()
    })

    it('says in the footer how they run, and skips all after a confirmation', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/requests/skip-rest': { body: hostFix([]) } })
      const onChange = show(hostFix([asked(), asked({ id: 4 }), asked({ id: 5 })]))
      expect(within(commands()).getByText('Runs in order and stops at the first that fails.')).toBeVisible()
      await userEvent.click(screen.getByRole('button', { name: 'Skip all' }))
      const dialog = await screen.findByRole('alertdialog', { name: 'Skip the 3 commands still waiting?' })
      expect(dialog).toHaveTextContent('Nothing more runs on the host.')
      expect(sent('POST /fixes/7/requests/skip-rest')).toHaveLength(0)
      await userEvent.click(within(dialog).getByRole('button', { name: 'Skip 3 commands' }))
      await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
      expect(sent('POST /fixes/7/requests/skip-rest')).toHaveLength(1)
    })

    it('offers Skip all only with more than one command waiting', () => {
      stubApi(context)
      show(hostFix([asked({ state: 'ran' }), asked({ id: 4 })]))
      expect(screen.queryByRole('button', { name: 'Skip all' })).not.toBeInTheDocument()
    })

    it('says where a command starts', () => {
      stubApi(context)
      show(hostFix([asked({ as_root: false, folder: '/srv/web' })]))
      expect(screen.getByText('/srv/web')).toHaveClass('vp-mono')
    })

    it.each([
      [[true, false], 'Run 2 commands as root', 'danger', '10 minutes'],
      [[false, false], 'Run 2 commands', 'primary', '60 seconds'],
      [[true], 'Run 1 command as root', 'danger', '10 minutes'],
      [[false], 'Run 1 command', 'primary', '60 seconds'],
    ])('names the run button by count and who runs it (%o)', async (roots, label, variant, limit) => {
      stubApi(context)
      show(hostFix(roots.map((as_root, i) => asked({ id: 10 + i, command: `c${i}`, as_root }))))
      const button = within(commands()).getByRole('button', { name: label })
      expect(button).toHaveClass(`vp-btn-${variant}`)
      await userEvent.click(button)
      const dialog = await screen.findByRole('alertdialog')
      expect(dialog).toHaveTextContent(`Each may take up to ${limit}.`)
      expect(within(dialog).getByRole('button', { name: label })).toHaveClass(`vp-btn-${variant}`)
    })

    it('confirms every command as it will run, then runs them all', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/requests/run-all': { status: 202, body: hostFix([]) } })
      const onChange = show(hostFix([asked(), asked({ id: 4, command: 'df -h', as_root: false })]))
      await userEvent.click(screen.getByRole('button', { name: 'Run 2 commands as root' }))
      const dialog = await screen.findByRole('alertdialog', { name: 'Run 2 commands on Mac mini?' })
      const items = within(dialog).getAllByRole('listitem')
      expect(items.map((i) => i.textContent)).toEqual(['systemctl restart nginxas root', 'df -has alice'])
      expect(within(items[0]).getByText('systemctl restart nginx')).toHaveClass('vp-mono')
      expect(sent('POST /fixes/7/requests/run-all')).toHaveLength(0)
      await userEvent.click(within(dialog).getByRole('button', { name: 'Run 2 commands as root' }))
      await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
      // Nothing edited: the stored commands run, so nothing is sent for them.
      expect(sent('POST /fixes/7/requests/run-all')).toEqual([undefined])
    })

    it('sends only the edited commands, exactly as typed, and lists them so', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/requests/run-all': { status: 202, body: hostFix([]) } })
      show(hostFix([asked(), asked({ id: 4, command: 'df -h', as_root: false })]))
      const second = screen.getByRole('listitem', { name: 'Command 2 of 2' })
      await userEvent.click(within(second).getByRole('button', { name: 'Edit command 2' }))
      const field = within(second).getByLabelText('Command')
      expect(field).toHaveValue('df -h')
      expect(field).toHaveAccessibleDescription(/exactly what you type/)
      await userEvent.type(field, ' /')
      expect(within(second).getByText(/edited/)).toBeVisible()
      await userEvent.click(screen.getByRole('button', { name: 'Run 2 commands as root' }))
      const dialog = await screen.findByRole('alertdialog')
      expect(within(dialog).getByText('df -h /')).toBeVisible()
      await userEvent.click(within(dialog).getByRole('button', { name: 'Run 2 commands as root' }))
      await vi.waitFor(() => expect(sent('POST /fixes/7/requests/run-all')).toEqual([{ commands: { '4': 'df -h /' } }]))
    })

    it('goes back to the agent’s command with Undo edits', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/requests/run-all': { status: 202, body: hostFix([]) } })
      show(hostFix([asked({ id: 4, command: 'df -h', as_root: false })]))
      await userEvent.click(screen.getByRole('button', { name: 'Edit command 1' }))
      await userEvent.type(screen.getByLabelText('Command'), ' /')
      await userEvent.click(screen.getByRole('button', { name: 'Undo edits to command 1' }))
      expect(screen.queryByLabelText('Command')).not.toBeInTheDocument()
      expect(screen.queryByText(/edited/)).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Run 1 command' }))
      const dialog = await screen.findByRole('alertdialog')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Run 1 command' }))
      await vi.waitFor(() => expect(sent('POST /fixes/7/requests/run-all')).toEqual([undefined]))
    })

    it('sends nothing when Run all is cancelled', async () => {
      const { sent } = stubApi(context)
      show(hostFix([asked()]))
      await userEvent.click(screen.getByRole('button', { name: 'Run 1 command as root' }))
      const dialog = await screen.findByRole('alertdialog')
      await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
      expect(sent('POST /fixes/7/requests/run-all')).toHaveLength(0)
    })

    it('skips any pending row, not only the first', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/requests/5/skip': { body: hostFix([]) } })
      const onChange = show(hostFix([asked(), asked({ id: 5, command: 'ls' })]))
      await userEvent.click(screen.getByRole('button', { name: 'Skip command 2' }))
      await vi.waitFor(() => expect(onChange).toHaveBeenCalled())
      expect(sent('POST /fixes/7/requests/5/skip')).toHaveLength(1)
    })

    it('shows the server message on a 409 and reads the fix again', async () => {
      stubApi({
        ...context,
        'POST /fixes/7/requests/3/skip': { status: 409, body: { detail: 'Another action is still running.' } },
        ...FIX,
      })
      const onChange = show(hostFix([asked()]))
      await userEvent.click(screen.getByRole('button', { name: 'Skip command 1' }))
      expect(await screen.findByText('Another action is still running.')).toBeVisible()
      expect(onChange).toHaveBeenCalled()
    })

    it('shows decided requests as steps, approved by you, and skipped ones', () => {
      stubApi(context)
      const step = {
        position: 2,
        at: '2026-11-26T15:02:00Z',
        tool: 'root_command',
        input: JSON.stringify({ command: 'systemctl restart nginx' }),
        output: 'Exit code 0.',
        ok: true,
      }
      show(
        hostFix(
          [
            asked({ state: 'ran', step_position: 2, edited: true, decided_at: '2026-11-26T15:02:00Z' }),
            asked({
              id: 5,
              command: 'rm -rf /tmp/x',
              state: 'skipped',
              skipped_by: 'admin',
              decided_at: '2026-11-26T15:03:00Z',
            }),
            asked({
              id: 8,
              command: 'ls /nope',
              state: 'skipped',
              skipped_by: 'auto',
              decided_at: '2026-11-26T15:04:00Z',
            }),
            asked({ id: 6, command: 'df -h', as_root: false }),
          ],
          { steps: [step] },
        ),
      )
      expect(screen.getByText(/\$ systemctl restart nginx → Exit code 0\. \(approved by you\)/)).toBeVisible()
      expect(screen.getByText(/Skipped by you: \$ rm -rf \/tmp\/x/)).toBeVisible()
      expect(screen.getByText(/Skipped automatically: \$ ls \/nope/)).toBeVisible()
      expect(screen.getByText('Waiting for you: 1 command')).toBeVisible()
    })

    it('shows a batch at work: its title, the rows by state, Stop and a busy button, once each', async () => {
      stubApi(context)
      const step = { position: 1, at: '2026-11-26T15:02:00Z', tool: 'root_command', input: '{}', ok: true }
      show(
        hostFix(
          [
            asked({ state: 'ran', step_position: 1 }),
            asked({ id: 4, state: 'running' }),
            asked({ id: 5, command: 'df -h' }),
            asked({ id: 6, command: 'ls' }),
          ],
          { batch_running: true, steps: [{ ...step, output: 'Exit code 0.' }] },
        ),
      )
      expect(screen.getByText('Running 3 commands')).toBeVisible()
      const section = screen.getByRole('region', { name: 'Running 3 commands as root' })
      expect(await within(section).findByText('On Mac mini. You can leave this page; they keep running.')).toBeVisible()
      const [, running, next, later] = rows()
      expect(within(running).getByText('Running…')).toBeVisible()
      expect(within(next).getByText('Next')).toBeVisible()
      expect(within(later).getByText('Waiting')).toBeVisible()
      expect(within(section).queryByRole('button', { name: /^(Edit|Skip)/ })).not.toBeInTheDocument()
      expect(within(section).getByText('Stop ends the command at work. The rest stay waiting.')).toBeVisible()
      const busy = within(section).getByRole('button', { name: /Running 2 of 4…/ })
      expect(busy).toBeDisabled()
      expect(busy).toHaveClass('vp-btn-danger')
      expect(screen.getAllByRole('button', { name: 'Stop' })).toHaveLength(1)
      expect(within(section).getByRole('button', { name: 'Stop' })).toHaveClass('vp-btn-secondary')
      expect(screen.getAllByText(/Commands? .* on the host · times in UTC|on the host · times in UTC/)).toHaveLength(1)
    })

    it('between two commands of a batch, counts the next one', () => {
      stubApi(context)
      show(
        hostFix([asked({ state: 'ran', step_position: 1, as_root: false }), asked({ id: 4, as_root: false })], {
          batch_running: true,
        }),
      )
      const section = screen.getByRole('region', { name: 'Running 1 command' })
      expect(within(section).getByText('Next')).toBeVisible()
      const busy = within(section).getByRole('button', { name: /Running 2 of 2…/ })
      expect(busy).toHaveClass('vp-btn-primary')
      expect(busy).toBeDisabled()
      expect(screen.getAllByRole('button', { name: 'Stop' })).toHaveLength(1)
    })

    it('shows a single request run the same way while it runs', () => {
      stubApi(context)
      show(hostFix([asked({ state: 'running' })]))
      expect(screen.getByRole('region', { name: 'Running 1 command as root' })).toBeVisible()
      expect(screen.getAllByRole('button', { name: 'Stop' })).toHaveLength(1)
      expect(screen.queryByRole('button', { name: /^Run \d command/ })).not.toBeInTheDocument()
    })

    it('stops a batch from its footer, saying what stopping does', async () => {
      const { sent } = stubApi({ ...context, 'POST /fixes/7/stop': { status: 204 } })
      show(hostFix([asked({ state: 'running' }), asked({ id: 4, command: 'df -h' })], { batch_running: true }))
      await userEvent.click(within(commands()).getByRole('button', { name: 'Stop' }))
      const dialog = await screen.findByRole('alertdialog')
      expect(dialog).toHaveTextContent(
        'The command at work is stopped, and no further command runs. The rest stay waiting.',
      )
      expect(dialog).not.toHaveTextContent('The agent stops.')
      await userEvent.click(within(dialog).getByRole('button', { name: /^Stop the fix/ }))
      await vi.waitFor(() => expect(sent('POST /fixes/7/stop')).toHaveLength(1))
    })

    it('keeps Stop available while a batch the administrator started is running', async () => {
      const never = new Promise<never>(() => undefined)
      const { sent } = stubApi({
        ...context,
        'POST /fixes/7/requests/run-all': () => never,
        'POST /fixes/7/stop': { status: 204 },
      })
      const waitingFix = hostFix([asked({ id: 4, command: 'df -h', as_root: false })])
      const view = (fix: Fix) =>
        frame(<FixPanel findingId="f1" findingOpen={true} fix={fix} onChange={vi.fn()} proposing={false} />)
      const { rerender } = render(view(waitingFix))
      await userEvent.click(screen.getByRole('button', { name: 'Run 1 command' }))
      await userEvent.click(
        within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'Run 1 command' }),
      )
      rerender(
        view(hostFix([asked({ id: 4, command: 'df -h', as_root: false, state: 'running' })], { batch_running: true })),
      )
      const stop = screen.getByRole('button', { name: 'Stop' })
      expect(stop).toBeEnabled()
      await userEvent.click(stop)
      const confirm = within(await screen.findByRole('alertdialog')).getByRole('button', { name: /^Stop the fix/ })
      expect(confirm).toBeEnabled()
      await userEvent.click(confirm)
      await vi.waitFor(() => expect(sent('POST /fixes/7/stop')).toHaveLength(1))
    })
  })
})

describe('FixPanel: Markdown the agent wrote', () => {
  it('sets code and bold in the summary and the report, with no markers left', () => {
    stubApi({})
    show(fixFixture({ summary: 'Stop `jobs` until **its config** exists.' }))
    const card = screen.getByRole('group', { name: 'Apply this fix to web?' })
    expect(within(card).getByText('jobs').tagName).toBe('CODE')
    expect(within(card).getByText('its config').tagName).toBe('STRONG')
    expect(card).not.toHaveTextContent(/`|\*\*/)
  })

  it('renders an ended fix’s report the same way', () => {
    stubApi({})
    show(
      fixFixture({
        status: 'done',
        summary: 'Restart `web`.',
        report: 'Restarted `web`; it is healthy.',
        steps: [RESTART],
      }),
    )
    expect(screen.getAllByText('web', { selector: 'code' }).length).toBeGreaterThanOrEqual(2)
    expect(document.querySelector('.fix-panel')?.textContent).not.toContain('`')
  })
})
