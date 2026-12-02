import { act, fireEvent, render, screen } from '@testing-library/react'
import { useEffect } from 'react'

import { Toast, ToastProvider } from './Toast'
import { useToast } from './toast-context'
import type { ToastApi } from './toast-context'

const handle: { api?: ToastApi } = {}
function Grab() {
  const toast = useToast()
  useEffect(() => {
    handle.api = toast
  })
  return (
    <button type="button" autoFocus>
      Page button
    </button>
  )
}

function setup(props: { max?: number; position?: 'bottom' | 'top' } = {}) {
  return render(
    <ToastProvider {...props}>
      <Grab />
    </ToastProvider>,
  )
}

const polite = () => document.querySelector('[aria-live="polite"]')
const urgent = () => document.querySelector('[aria-live="assertive"]')
const stack = () => screen.queryByRole('region', { name: 'Notifications' })

beforeEach(() => vi.useFakeTimers())
afterEach(() => vi.useRealTimers())

describe('Toast', () => {
  it('shows a toast in a labelled region without taking focus, and announces it politely', () => {
    setup()
    const page = screen.getByRole('button', { name: 'Page button' })
    page.focus()
    act(() => void handle.api!.show({ tone: 'success', title: 'Restarted web', description: 'It answers again.' }))
    expect(stack()).toHaveClass('vp-toasts')
    expect(screen.getAllByText('Restarted web')[0].closest('.vp-toast')).toHaveClass('vp-toast-success')
    expect(page).toHaveFocus()
    expect(polite()).toHaveTextContent('Restarted web. It answers again.')
    expect(urgent()).toBeEmptyDOMElement()
  })

  it('announces danger at once, interrupting', () => {
    setup()
    act(() => void handle.api!.show({ tone: 'danger', title: 'The fix on web failed' }))
    expect(urgent()).toHaveTextContent('The fix on web failed')
  })

  it('closes info and success after 5 seconds; warning and danger stay', () => {
    setup()
    act(() => {
      handle.api!.show({ tone: 'info', title: 'Check started' })
      handle.api!.show({ tone: 'warning', title: 'Disk at 91%' })
    })
    act(() => void vi.advanceTimersByTime(4999))
    expect(stack()).toHaveTextContent('Check started')
    act(() => void vi.advanceTimersByTime(1))
    expect(stack()).not.toHaveTextContent('Check started')
    act(() => void vi.advanceTimersByTime(60_000))
    expect(stack()).toHaveTextContent('Disk at 91%')
  })

  it('pauses the countdown while the pointer is over the stack, and goes on from where it was', () => {
    setup()
    act(() => void handle.api!.show({ title: 'Check started' }))
    act(() => void vi.advanceTimersByTime(3000))
    fireEvent.mouseEnter(stack()!)
    act(() => void vi.advanceTimersByTime(10_000))
    expect(stack()).toHaveTextContent('Check started')
    fireEvent.mouseLeave(stack()!)
    act(() => void vi.advanceTimersByTime(1999))
    expect(stack()).toHaveTextContent('Check started')
    act(() => void vi.advanceTimersByTime(1))
    expect(stack()).toBeNull()
  })

  it('pauses while focus is in the stack', () => {
    setup()
    act(() => void handle.api!.show({ title: 'Check started' }))
    fireEvent.focus(screen.getByRole('button', { name: 'Dismiss notification' }))
    act(() => void vi.advanceTimersByTime(10_000))
    expect(stack()).toHaveTextContent('Check started')
  })

  it('shows at most three, dropping the oldest', () => {
    setup()
    act(() => {
      for (const n of [1, 2, 3, 4]) handle.api!.show({ tone: 'warning', title: `Toast ${n}` })
    })
    expect(stack()).not.toHaveTextContent('Toast 1')
    expect(stack()!.querySelectorAll('.vp-toast')).toHaveLength(3)
  })

  it('replaces a toast shown again with the same id', () => {
    setup()
    act(() => void handle.api!.show({ id: 'run', tone: 'warning', title: 'Running 1 of 3' }))
    act(() => void handle.api!.show({ id: 'run', tone: 'warning', title: 'Ran 3' }))
    expect(stack()!.querySelectorAll('.vp-toast')).toHaveLength(1)
    expect(stack()).toHaveTextContent('Ran 3')
  })

  it('moves a replaced toast to the newest place', () => {
    setup()
    act(() => {
      handle.api!.show({ id: 'a', tone: 'warning', title: 'A' })
      handle.api!.show({ id: 'b', tone: 'warning', title: 'B' })
      handle.api!.show({ id: 'a', tone: 'warning', title: 'A again' })
    })
    const titles = Array.from(stack()!.querySelectorAll('.vp-toast-title')).map((t) => t.textContent)
    expect(titles).toEqual(['B', 'A again'])
  })

  it('closes on dismiss(id) quietly, and on Dismiss calling onDismiss', () => {
    setup()
    const onDismiss = vi.fn()
    let id = ''
    act(() => {
      id = handle.api!.show({ tone: 'danger', title: 'One', onDismiss })
      handle.api!.show({ tone: 'danger', title: 'Two' })
    })
    act(() => handle.api!.dismiss(id))
    expect(onDismiss).not.toHaveBeenCalled()
    expect(stack()).not.toHaveTextContent('One')
    act(() => void handle.api!.show({ tone: 'danger', title: 'Two', id: 'two', onDismiss }))
    fireEvent.click(screen.getAllByRole('button', { name: 'Dismiss notification' })[1])
    expect(onDismiss).toHaveBeenCalledOnce()
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss notification' }))
    expect(stack()).toBeNull()
  })

  it('runs its one action (a secondary button) and closes', () => {
    setup()
    const onClick = vi.fn()
    act(() => void handle.api!.show({ tone: 'danger', title: 'Fix failed', action: { label: 'View', onClick } }))
    expect(screen.getByRole('button', { name: 'View' })).toHaveClass('vp-btn-secondary', 'vp-btn-sm')
    fireEvent.click(screen.getByRole('button', { name: 'View' }))
    expect(onClick).toHaveBeenCalledOnce()
    expect(stack()).toBeNull()
  })

  it('can sit at the top', () => {
    setup({ position: 'top' })
    act(() => void handle.api!.show({ title: 'Hi' }))
    expect(stack()).toHaveClass('vp-toasts-top')
  })

  it('draws a lone toast without a close button when nothing dismisses it', () => {
    render(<Toast title="Saved" />)
    expect(screen.getByText('Saved')).toHaveClass('vp-toast-title')
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('needs a provider', () => {
    const quiet = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => render(<Grab />)).toThrow('useToast needs a ToastProvider above it')
    quiet.mockRestore()
  })
})
