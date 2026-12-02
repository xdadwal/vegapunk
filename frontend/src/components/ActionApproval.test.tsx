import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { ActionApproval } from './ActionApproval'

const base = {
  title: 'Restart web?',
  actionLabel: 'Restart web',
  runningLabel: 'Restarting…',
  reason: 'Fixes always ask first.',
}

describe('ActionApproval', () => {
  it('asks with the title, body and reason, and names the action on the primary button', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    const onDismiss = vi.fn()
    const { container } = render(
      <ActionApproval {...base} onApprove={onApprove} onDismiss={onDismiss}>
        It is unavailable for about 10 seconds.
      </ActionApproval>,
    )
    expect(container.querySelector('.vp-approval-pending')).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'Restart web?' })).toHaveClass('vp-approval-title')
    expect(screen.getByText('It is unavailable for about 10 seconds.')).toHaveClass('vp-approval-body')
    expect(screen.getByText('Fixes always ask first.')).toHaveClass('vp-approval-reason')
    await user.click(screen.getByRole('button', { name: 'Restart web' }))
    await user.click(screen.getByRole('button', { name: 'Not now' }))
    expect(onApprove).toHaveBeenCalledOnce()
    expect(onDismiss).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Restart web' })).toHaveClass('vp-btn-primary')
  })

  it('uses the danger button when destructive', () => {
    render(<ActionApproval {...base} actionLabel="Stop web" destructive />)
    expect(screen.getByRole('button', { name: 'Stop web' })).toHaveClass('vp-btn-danger')
  })

  it('shows the running label on a busy button and disables Not now while running', () => {
    render(<ActionApproval {...base} state="running" />)
    const busy = screen.getByRole('button', { name: 'Restarting…' })
    expect(busy).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByRole('button', { name: 'Not now' })).toBeDisabled()
  })

  it('moves focus to the result when it finishes, with the evidence', () => {
    const { rerender, container } = render(<ActionApproval {...base} state="running" />)
    rerender(
      <ActionApproval
        {...base}
        state="done"
        result="Restarted web at 2:04 PM UTC"
        resultDetail="It has answered health checks since."
      />,
    )
    expect(container.firstChild).toHaveFocus()
    expect(screen.getByRole('status')).toHaveClass('vp-alert-success')
    expect(screen.getByText('Restarted web at 2:04 PM UTC')).toBeInTheDocument()
    expect(screen.getByText('It has answered health checks since.')).toBeInTheDocument()
  })

  it('says what went wrong and offers Try again when it fails', async () => {
    const user = userEvent.setup()
    const onApprove = vi.fn()
    const { rerender, container } = render(<ActionApproval {...base} onApprove={onApprove} />)
    rerender(
      <ActionApproval
        {...base}
        onApprove={onApprove}
        state="failed"
        error="The restart failed"
        errorDetail="Docker said: no such container."
      />,
    )
    expect(container.firstChild).toHaveFocus()
    expect(screen.getByRole('alert')).toHaveClass('vp-alert-danger')
    expect(screen.getByText('Docker said: no such container.')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(onApprove).toHaveBeenCalledOnce()
  })

  it('does not take focus when first shown finished', () => {
    const { container } = render(<ActionApproval {...base} state="done" result="Restarted web" />)
    expect(container.firstChild).not.toHaveFocus()
  })

  it('is one plain line when dismissed', () => {
    const { container } = render(<ActionApproval {...base} state="dismissed" />)
    expect(screen.getByText('Not now. The finding stays open.')).toHaveClass('vp-approval-line')
    expect(container.querySelector('button')).toBeNull()
  })

  it('shows text as plain text', () => {
    const { container } = render(<ActionApproval {...base}>{'<script>alert(1)</script>'}</ActionApproval>)
    expect(screen.getByText('<script>alert(1)</script>')).toBeInTheDocument()
    expect(container.querySelector('script')).toBeNull()
  })
})
