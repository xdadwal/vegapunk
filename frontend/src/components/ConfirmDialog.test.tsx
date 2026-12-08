import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'

import { ConfirmDialog } from './ConfirmDialog'

function Harness({ confirmText, onConfirm = () => {} }: { confirmText?: string; onConfirm?: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Stop…
      </button>
      <ConfirmDialog
        open={open}
        title="Stop web?"
        confirmLabel="Stop web"
        confirmText={confirmText}
        onConfirm={onConfirm}
        onCancel={() => setOpen(false)}
      >
        It will be unavailable until it is started again.
      </ConfirmDialog>
    </>
  )
}

describe('ConfirmDialog', () => {
  it('renders nothing while closed', () => {
    render(
      <ConfirmDialog open={false} title="Stop web?" confirmLabel="Stop web" onConfirm={() => {}} onCancel={() => {}} />,
    )
    expect(screen.queryByRole('alertdialog')).toBeNull()
  })

  it('is a labelled modal that starts on Cancel and returns focus when Escape cancels', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    const opener = screen.getByRole('button', { name: 'Stop…' })
    await user.click(opener)
    const dialog = screen.getByRole('alertdialog', { name: 'Stop web?' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(dialog).toHaveAccessibleDescription('It will be unavailable until it is started again.')
    expect(dialog).toHaveClass('vp-dialog')
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Stop web' })).toHaveClass('vp-btn-danger')
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('alertdialog')).toBeNull()
    expect(opener).toHaveFocus()
  })

  it('cancels on Escape even when focus has left the dialog', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Stop…' }))
    ;(document.activeElement as HTMLElement).blur()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('alertdialog')).toBeNull()
  })

  it('cancels on a click outside but not on a click inside', async () => {
    const user = userEvent.setup()
    const { container } = render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Stop…' }))
    await user.click(screen.getByRole('heading', { name: 'Stop web?' }))
    expect(screen.getByRole('alertdialog')).toBeInTheDocument()
    await user.click(container.querySelector('.vp-overlay')!)
    expect(screen.queryByRole('alertdialog')).toBeNull()
  })

  it('keeps Tab inside the dialog', async () => {
    const user = userEvent.setup()
    render(<Harness />)
    await user.click(screen.getByRole('button', { name: 'Stop…' }))
    await user.tab()
    expect(screen.getByRole('button', { name: 'Stop web' })).toHaveFocus()
    await user.tab()
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
    await user.tab({ shift: true })
    expect(screen.getByRole('button', { name: 'Stop web' })).toHaveFocus()
  })

  it('asks for the exact text before confirming, starting on that field', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    render(<Harness confirmText="nas-01" onConfirm={onConfirm} />)
    await user.click(screen.getByRole('button', { name: 'Stop…' }))
    const field = screen.getByLabelText('Type nas-01 to confirm')
    expect(field).toHaveFocus()
    const confirm = screen.getByRole('button', { name: 'Stop web' })
    expect(confirm).toBeDisabled()
    await user.type(field, 'nas-0')
    expect(confirm).toBeDisabled()
    await user.type(field, '1')
    expect(confirm).toBeEnabled()
    await user.click(confirm)
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('shows the confirm button busy and uses primary for safe actions', () => {
    render(
      <ConfirmDialog
        open
        busy
        tone="primary"
        title="Restart web?"
        confirmLabel="Restarting…"
        onConfirm={() => {}}
        onCancel={() => {}}
      />,
    )
    const confirm = screen.getByRole('button', { name: 'Restarting…' })
    expect(confirm).toBeDisabled()
    expect(confirm).toHaveClass('vp-btn-primary')
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveClass('vp-btn-ghost')
  })

  it('takes an optional reason: focused first, Enter confirms, and it reports what is typed', async () => {
    const onConfirm = vi.fn()
    const onChange = vi.fn()
    render(
      <ConfirmDialog
        open
        tone="primary"
        title="Reject this fix for web?"
        confirmLabel="Reject the fix for web"
        reason={{ label: 'Why? (optional)', hint: 'The agent reads it.', value: '', maxLength: 200, onChange }}
        onConfirm={onConfirm}
        onCancel={() => {}}
      />,
    )
    const field = screen.getByLabelText('Why? (optional)')
    expect(field).toHaveFocus()
    expect(field).toHaveAccessibleDescription('The agent reads it.')
    expect(field).toHaveAttribute('maxlength', '200')
    const user = userEvent.setup()
    await user.type(field, 'x')
    expect(onChange).toHaveBeenCalledWith('x')
    await user.keyboard('{Enter}')
    expect(onConfirm).toHaveBeenCalledOnce()
  })
})
